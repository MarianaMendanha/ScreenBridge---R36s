# Arquitetura

## Visão geral

```mermaid
flowchart LR
  subgraph R36S["R36S · Arch-R (servidor)"]
    G[Jogo / emulador] -->|page flip| K[DRM/KMS plane]
    K -->|GETPLANE + GETFB2 + PRIME mmap| C[capture/drm.py]
    C --> P[FramePump thread]
    P -->|libturbojpeg NEON| E[JPEG]
    E --> H[asyncio hub<br/>app.py]
    H <-->|WebSocket| N((rede))
    H --> I[input/manager.py]
    I -->|uinput| VT[Touchscreen virtual]
    I -->|uinput| VM[Mouse abs/rel virtual]
    I -->|grab + clone| GM[Gamepad merge<br/>stick + R3]
    PAD[Gamepad físico] --> GM
    VT & VM & GM --> G
  end
  subgraph Clientes
    W[Web client<br/>client/web] 
    D[App PC<br/>client/desktop] -->|abre janela com| W
  end
  N <--> W
```

### Estrutura do repositório

```
server/screenbridge/
  app.py            servidor HTTP+WebSocket, hub de clientes, FramePump, CLI
  config.py         configuração INI (stdlib)
  diagnose.py       sondagem de captura/encoder/entrada (--diagnose)
  capture/          drm.py (KMS scanout) · fbdev.py · synthetic.py (testes)
  streaming/        websocket.py (RFC 6455) · encoder.py · protocol.py
  input/            uinput.py · devices.py · merge.py · stick.py · simulated.py · manager.py
  system/           metrics.py · priority.py · discovery.py
client/web/         index.html, app.js, style.css (iPad e PC)
client/desktop/     screenbridge_desktop.py + ScreenBridge.bat (Windows)
scripts/            install/start/stop/diagnostics/uninstall/deploy
config/             screenbridge.conf
tests/              unittest + checagem uinput para Linux
```

Diferença em relação à estrutura sugerida: em vez de `server/capture` etc. soltos, o servidor é um pacote Python (`server/screenbridge/…`) — roda com `python3 -m screenbridge` sem instalar nada. Os clientes de PC e iPad compartilham **a mesma interface web**; o app do PC é um lançador que descobre o console e abre essa interface numa janela do Edge/Chrome sem barra de endereço.

## Decisões técnicas

### 1. Captura: DRM/KMS scanout (não fbdev, não GPU readback)

No RK3326 com driver `rockchip-drm` (Arch-R usa kernel mainline), jogos e o frontend renderizam via GBM/EGL direto em *planes* do KMS. O `/dev/fb0` costuma ser só a emulação de fbdev do console de texto — mostra tela preta ou desatualizada durante o jogo.

O `capture/drm.py` faz o mesmo que o `kmsgrab` do FFmpeg, sem FFmpeg:

1. `DRM_IOCTL_MODE_GETPLANE` em cada plane → qual framebuffer está sendo exibido agora (barato: alguns ioctls).
2. `GETFB2` (ou `GETFB`) → handle GEM, formato (`XR24`…), pitch, modifier. Requer root/`CAP_SYS_ADMIN` (Arch-R roda como root).
3. `PRIME_HANDLE_TO_FD` + `mmap` somente leitura do dma-buf (fallback: `MAP_DUMB` no fd do DRM).
4. Os mapeamentos ficam em cache por `fb_id` (double/triple buffering = 2–3 buffers mapeados uma vez).
5. Por quadro: `DMA_BUF_IOCTL_SYNC` + **uma cópia** de 1,2 MB (640×480×4). Sem conversão de cor no servidor.

Não interfere com o jogo: não é cliente "master" do DRM, não muda modo, não força composição.

**Alternativas descartadas**: `glReadPixels` (exigiria injetar no processo do jogo); FFmpeg `kmsgrab` (mesmo mecanismo, mas precisa de `hwdownload` e FFmpeg instalado — muito mais pesado).

### 2. Codificação: JPEG por quadro (MJPEG sobre WebSocket), não H.264

| Opção | Por que não / por que sim |
|---|---|
| H.264 por hardware | O VPU do RK3326 decodifica H.264; **não há encoder H.264 utilizável no kernel mainline** (o driver `hantro` expõe só decodificadores e, no máximo, JPEG). Não presumimos aceleração. |
| H.264 por software (x264 ultrafast) | Ocuparia 1–2 dos 4 núcleos Cortex-A35 a 640×480@30 — compete com o DraStic/RetroArch. Viola a prioridade nº 2. |
| WebRTC | Exige pilha pesada (DTLS/SRTP/ICE) + H.264/VP8 por software. |
| **JPEG (libjpeg-turbo, NEON)** | ✅ Poucos ms por quadro em um núcleo; aceita o buffer XRGB direto (sem conversão); cada quadro é independente → **zero buffer de decodificação** no navegador e recuperação instantânea após perda de Wi-Fi; decodificação nativa e acelerada no iPad/PC. Custo: mais banda (~10–40 KB/quadro ≈ 2–10 Mbit/s), irrelevante numa LAN. |

O encoder é chamado via `ctypes` em `libturbojpeg` (pacote `libjpeg-turbo` do Arch). `ctypes` solta o GIL durante a chamada, então codificar não bloqueia a rede. Fallback: Pillow.

Otimizações:
- **Quadros iguais não são codificados** (CRC32 do buffer; menus e telas paradas custam quase nada).
- **Escala 50% sem dependências** (`half_nearest`: fatia de 32 bits a cada 2 pixels + pitch dobrado).
- **Buffer de saída pré-alocado** (`TJFLAG_NOREALLOC`) e DCT rápida.
- **Servidor com `nice 10`** e afinidade de CPU opcional → o jogo sempre tem prioridade. Se o console estiver no limite, o *stream* perde FPS, o jogo não.

### 3. Transporte e controle de fluxo

- HTTP + WebSocket implementados com `asyncio` (stdlib, ~200 linhas), `TCP_NODELAY`.
- Mensagem binária = cabeçalho de 28 bytes + JPEG (ver `streaming/protocol.py`).
- **Controle de fluxo por ack**: no máximo `max_inflight` quadros não confirmados por cliente (1 = latência mínima, 2 = padrão para Wi-Fi). Cliente atrasado recebe o **quadro mais novo**, nunca uma fila. Se o socket acumular >512 KB, descartamos.
- **Sem demanda, sem captura**: o `FramePump` só captura quando algum cliente pode receber; após `idle_release_s` sem espectadores, os mapeamentos DRM são liberados.
- Watchdog: ack perdido por >1 s libera o cliente.

### 4. Latência medida

```
e2e_ms  = relógio do servidor no ack − t_capture do quadro   (captura → exibido → ack voltou)
latência estimada ≈ e2e_ms − RTT/2
```

O RTT vem de `ping`/`pong` a cada segundo. Não inclui o atraso de varredura do monitor/iPad nem o do próprio painel do console. Medido em loopback no Mac de desenvolvimento: ~2–5 ms com a fonte sintética (o número real no R36S + Wi-Fi precisa ser medido).

### 5. Entrada remota (adicional, nunca substitui os controles)

| Modo (cliente) | Dispositivo no console | Quem consegue ler |
|---|---|---|
| `touch` | `ScreenBridge Touchscreen` (uinput, ST + MT slot 0, `INPUT_PROP_DIRECT`, faixa 0–639 × 0–479) | udev classifica como touchscreen; RetroArch (driver udev) e apps SDL2 com suporte a toque |
| `absmouse` | `ScreenBridge Pointer` (ABS_X/Y + botões) | udev o classifica como mouse absoluto; RetroArch/SDL como mouse |
| `mouse` | `ScreenBridge Mouse` (REL_X/Y) | qualquer app que leia mouse |
| `stick` | **clone do gamepad físico** (gamepad merge, experimental) | emuladores que movem a stylus pelo analógico — DraStic no Arch-R usa **analógico direito + R3** |

Coordenadas são normalizadas (0–1) em relação ao framebuffer capturado; o cliente desfaz a rotação da visualização antes de enviar. Toques/botões pendentes de um cliente são soltos quando ele desconecta.

#### Gamepad merge (cursor da stylus por analógico)

O DraStic move o cursor com o analógico do **jogador 1**. Um segundo gamepad virtual seria o jogador 2 e seria ignorado. Por isso:

```
gamepad físico ──EVIOCGRAB──► ScreenBridge ──► clone (mesmo nome/VID/PID/eixos) ──► emulador
mouse/toque remoto ───────────────┘   (eixos do stick + botão R3 injetados)
```

- Eventos físicos são repassados imediatamente (sem fila). Enquanto o remoto se move, os eixos configurados vêm do remoto; parando por 60 ms, voltam ao valor físico.
- Velocidade do mouse/dedo → deflexão do analógico (`input/stick.py`), com salto da zona morta. Não há posição absoluta: o emulador integra velocidade.
- **Precisa estar ativo antes de abrir o jogo**: o grab silencia o dispositivo físico para quem já o tinha aberto. Por isso é opcional e desligado por padrão.

## Limitações conhecidas

- **Captura DRM não validada no hardware.** Structs e números de ioctl foram conferidos com os headers UAPI por testes automáticos, mas não houve RK3326 no ambiente. Pode falhar se: o framebuffer usar modifier tiled/AFBC (rejeitado com mensagem clara); o jogo usar *overlay* plane separado do primário (capturamos apenas o maior plane ativo, sem composição); o kernel negar handles (rodar como root).
- **Rotação do painel**: alguns R36S/clones têm painel nativo em retrato. Use `rotation` no servidor ou a rotação no cliente.
- **Interação depende do emulador**: o ScreenBridge entrega eventos de entrada padrão do Linux; se o emulador não ler touchscreen/mouse, o toque não chega. Matriz atual (tudo **a validar**):
  - DraStic (padrão para NDS no Arch-R): stylus via analógico direito + R3 → modo `stick` (gamepad merge). Suporte do DraStic a mouse/touch via SDL no Arch-R: desconhecido.
  - RetroArch + melonDS / DeSmuME: núcleos aceitam ponteiro/mouse; requer `input_driver = udev` e opção do núcleo de ponteiro/mouse/touch.
  - Nintendo 3DS: não há emulador 3DS documentado no Arch-R e o RK3326 é fraco para isso; fica no roadmap.
- **iPad**: o Safari exige que a página seja aberta pela rede local (http). Tela cheia real via "Adicionar à Tela de Início".
- **Segurança**: sem token, qualquer um na mesma rede pode ver a tela e enviar toques. Configure `token` em redes compartilhadas.
- **Áudio**: fora do escopo (o som continua saindo do console).
