# Arquitetura

## Visão geral

```mermaid
flowchart LR
  subgraph R36S["Console RK3326 · Arch-R / ROCKNIX / AmberELEC / dArkOS / ArkOS (servidor)"]
    G[Jogo / emulador] -->|page flip| K[DRM/KMS plane]
    K -->|GETPLANE + GETFB2 + PRIME mmap| C[capture/drm.py]
    C --> P[FramePump thread]
    P -->|libturbojpeg NEON| E[JPEG]
    E --> H[asyncio hub<br/>app.py]
    H <-->|WebSocket| N((rede))
    H --> I[input/manager.py]
    I -->|uinput| VT[Touchscreen virtual]
    I -->|uinput| VM[Mouse abs/rel virtual]
    I -->|escreve eventos no controle| PAD[Gamepad físico<br/>stylus: analógico + botão]
    VT & VM & PAD --> G
  end
    M[Menu no console<br/>console_ui] -->|ctl / API| H
    M -->|SDL2 KMSDRM| K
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
  app.py            servidor HTTP+WebSocket, hub de clientes, FramePump, API /api/*, CLI
  config.py         configuração INI (stdlib)
  settings_store.py edição do screenbridge.conf preservando comentários; perfis, stylus, temas
  platforms.py      conhecimento por sistema: pastas, menus, usuário, autostart, iniciar/parar
  ctl.py            controle (status/start/stop/preset/stylus/theme/autostart/set) — usado pelo menu e pela CLI
  diagnose.py       sondagem de captura/encoder/entrada (--diagnose)
  capture/          drm.py (KMS scanout) · fbdev.py · synthetic.py (testes)
  streaming/        websocket.py (RFC 6455) · encoder.py · protocol.py · delta.py (só as faixas que mudaram) · rtc.py (WebRTC via libdatachannel)
  input/            uinput.py · devices.py · merge.py · stick.py · simulated.py · manager.py
  system/           metrics.py · priority.py · discovery.py · wifi.py (economia de energia do Wi‑Fi desligada só enquanto alguém assiste)
  net/              conexão por cabo: links.py (sysfs) · dhcp.py (servidor DHCP mínimo) · gadget.py (modo USB) · manager.py
  cover.py          capa do Ports no tema escolhido (PNG sem dependências + edição cuidadosa do gamelist.xml)
  console_ui/       menu no console: display.py (SDL2/ctypes) · gamepad.py (evdev) · render.py · theme.py · qr.py · font_data.py
server/screenbridge/vendor/linux-aarch64/   libturbojpeg.so.0 (libjpeg-turbo 2.0.2, glibc ≥ 2.17)
                    libdatachannel.so.0.24 (no pacote do console; glibc ≥ 2.25)
client/web/         index.html, app.js, gl.js (ampliação WebGL2), shaders/, style.css, logo.svg, manifest.json, sw.js, icons/ (iPad e PC, PWA)
client/desktop/     screenbridge_desktop.py + ScreenBridge.bat / screenbridge-desktop.sh
scripts/            ScreenBridge.sh (entrada de menu) · install/uninstall/start/stop/diagnostics/deploy
config/             screenbridge.conf.default (o screenbridge.conf do usuário nunca vem no pacote)
tools/              build_release · build_exe · build_guide_pdf · make_screenshots · make_font
tests/              unittest + checagem uinput para Linux
.github/workflows/  release.yml (testes, zips, app do Windows)
```

Diferença em relação à estrutura sugerida: em vez de `server/capture` etc. soltos, o servidor é um pacote Python (`server/screenbridge/…`) — roda com `python3 -m screenbridge` sem instalar nada. Os clientes de PC e iPad compartilham **a mesma interface web**; o app do PC é um lançador que descobre o console e abre essa interface numa janela do Edge/Chrome sem barra de endereço.

## Ampliação, envio parcial e WebRTC (0.2.5)

**Ampliação no aparelho (client/web/gl.js).** O console manda sempre o mesmo JPEG; o PC/iPad melhora a imagem na própria placa de vídeo com WebGL2, então nada disso custa CPU do console. Passos: envio do quadro → *Limpar a compressão* (suaviza só as bordas dos blocos 8×8 do JPEG quando a diferença é pequena) → modo → recorte/rotação → canvas da tela.
- **Pixel art (xBR‑lv2, Hyllian, MIT):** precisa dos pixels originais do jogo. `detectGrid` procura a cada 1,5 s um aumento inteiro feito pelo emulador (2×, 3×, 4×…) e desfaz esse aumento antes do xBR. Amostragem NEAREST.
- **3D (FSR 1 EASU + RCAS, AMD, MIT, porte do libretro).**
- **IA para desenho (Anime4K v4 Restore_CNN_M + Upscale_CNN_x2_M, MIT):** os shaders do mpv são lidos e montados em passes WebGL2; precisam de texturas de meia precisão (EXT_color_buffer_float). Se o tempo médio passar de 28 ms, o app troca sozinho para FSR e avisa.

**Envio só do que mudou (streaming/delta.py).** A tela é dividida em faixas de 16 linhas comparadas byte a byte com o quadro anterior. As faixas que mudaram são codificadas como JPEGs separados ("patches"). Se mais de 70% mudou, vai o quadro inteiro. O servidor guarda o patch mais recente de cada faixa, então consegue montar a mensagem para qualquer ponto de partida (`base`): o que o aparelho já mostra. Mensagem tipo 2: `<I base><H n>` + n × `<H y><H h><I len>` + JPEGs; `base = 0xFFFFFFFF` quer dizer "tudo". O navegador compõe num OffscreenCanvas, aplica na ordem de chegada e pede `refresh` se receber um patch para uma base que não tem.

**WebRTC (streaming/rtc.py, opção do aparelho, desligada de início).** libdatachannel 0.24.9 (MPL‑2.0, só canais de dados, OpenSSL e C++ embutidos) via `ctypes`. O servidor oferece um canal `frames` sem ordem e sem reenvio (`maxRetransmits 0`); a sinalização (oferta/resposta/candidatos), os acks e os comandos continuam no WebSocket. Como quadros podem se perder, os patches passam a ser relativos ao último quadro **confirmado** pelo aparelho, e quadros sem confirmação são dados como perdidos depois de 150–500 ms (conforme a latência medida). Se o canal não abrir em 8 s, fechar ou o quadro não couber nele, tudo segue pelo WebSocket. A biblioteca é compilada por `tools/build_libdatachannel.sh` (Debian 10 arm64) e verificada contra o aiortc por `tests/linux_webrtc_check.py`.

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
- **Convidados da Sala online** (WebSocket pelo Tailscale Funnel, 80–300 ms de ida e volta): cada um tem a própria janela (`streaming/window.py`, no estilo do TCP Vegas, de 1 a 8 quadros), ajustada pelo tempo até cada ack. Ela abre enquanto os acks não mostram fila e fecha quando uma fila começa a se formar. O `tailscaled` fica no loopback do console e aceita todos os bytes na hora, então o limite de 512 KB nunca dispara e só os acks seguram a fila. Com 2 quadros fixos, um convidado a 80 ms recebia 11 fps; com a janela recebe o que o link comporta (`tools/remote_link_bench.py`). Nada é codificado de novo: um convidado lento só recebe menos dos mesmos quadros. As páginas da dona continuam com `max_inflight`.
- **Jogador da Sala não usa a Cloudflare.** A Cloudflare (`live.py`) repassa cada quadro à página por um canal confiável, e nada volta da página para o console. Quando o link do convidado comporta menos que a transmissão, os quadros esperam numa fila lá e a imagem fica segundos atrás do controle. Por isso quem está num controle (P2–P4) recebe a imagem pelo WebSocket, com acks; só quem assiste usa a Cloudflare.
- **Sem demanda, sem captura**: o `FramePump` só captura quando algum cliente pode receber; após `idle_release_s` sem espectadores, os mapeamentos DRM são liberados.
- Watchdog: ack perdido por >1 s libera o cliente.
- **Conexões mortas** (cabo USB puxado, Wi‑Fi caiu, iPad dormiu): o TCP sozinho só percebe depois de muitos minutos, e até lá o console seguia capturando e enviando para elas. Agora `App.reap` (a cada 1 s) derruba o cliente que: não responde há `client_timeout_s` (20 s; recebe um ping do protocolo WebSocket depois de 5 s calado, que o navegador responde sozinho, mesmo em aba oculta); está transmitindo e não confirma nenhum quadro há `ack_timeout_s` (10 s); ou chegou num endereço que o console não tem mais (`/proc/net/fib_trie`, ex.: o IP antigo do cabo USB). Também: a mesma página que reconecta (id `sid` no `hello`) derruba o link antigo dela; no máximo `max_clients` (4) conexões de PC/iPad, sai a mais calada; som não se acumula para quem não lê; sockets com keepalive e `TCP_USER_TIMEOUT` (20 s). A ponte do app do PC fecha as conexões para o endereço antigo quando o console muda de IP e usa keepalive.
- Economia de energia do Wi‑Fi desligada enquanto há espectador (`system/wifi.py`): com ela ligada o chip cochila entre beacons e segura pacotes por dezenas a centenas de ms. O estado anterior é restaurado quando ninguém assiste e ao fechar; nada fica gravado.

### 4. Latência medida

```
e2e_ms  = relógio do servidor no ack − t_capture do quadro   (captura → exibido → ack voltou)
latência estimada ≈ e2e_ms − RTT/2
```

O RTT vem de `ping`/`pong` a cada segundo. Não inclui o atraso de varredura do monitor/iPad nem o do próprio painel do console. Medido em loopback no Mac de desenvolvimento: ~2–5 ms com a fonte sintética (o número real no R36S + Wi-Fi precisa ser medido).

### 5. Entrada remota (adicional, nunca substitui os controles)

Desde a 0.2.5 o player só envia `touch` (tocar/clicar = toque no mesmo ponto). Os outros modos continuam no servidor, para clientes antigos e para a linha de comando, mas saíram da interface.

| Modo (cliente) | Dispositivo no console | Quem consegue ler |
|---|---|---|
| `touch` | `ScreenBridge Touchscreen` (uinput, ST + MT slot 0, `INPUT_PROP_DIRECT`, faixa 0–639 × 0–479) | udev classifica como touchscreen; RetroArch (driver udev) e apps SDL2 com suporte a toque |
| `absmouse` | `ScreenBridge Pointer` (ABS_X/Y + botões) **e** `ScreenBridge Mouse` (REL) | o ponteiro absoluto para quem lê posição; o relativo é levado ao mesmo ponto (empurrado ao canto quando a posição é desconhecida ou num clique, depois movido em pixels inteiros) para apps que só leem mouse relativo. O evento absoluto vai por último, então quem lê os dois termina no ponto certo |
| `mouse` | `ScreenBridge Mouse` (REL_X/Y) | qualquer app que leia mouse |
| `stick` | **o próprio gamepad físico** (eventos do analógico e do botão escritos no nó evdev dele, sem grab) | emuladores que movem a stylus pelo analógico (DraStic): analógico e botão **detectados** ou automáticos |

Coordenadas são normalizadas (0–1) em relação ao framebuffer capturado; o cliente desfaz a rotação da visualização antes de enviar. Toques/botões pendentes de um cliente são soltos quando ele desconecta.

#### Gamepad merge (cursor da stylus por analógico)

O DraStic move o cursor com o analógico do **jogador 1**. Um segundo gamepad virtual seria o jogador 2 e seria ignorado. Por isso:

```
gamepad físico ────────────────────────────────────────► emulador (lê normalmente)
mouse/toque remoto ──► ScreenBridge ──write(/dev/input/eventN)──┘  (eixos do stick + botão da stylus)
```

- Eventos físicos são repassados imediatamente (sem fila). Enquanto o remoto se move, os eixos configurados vêm do remoto; parando por 60 ms, voltam ao valor físico.
- Velocidade do mouse/dedo → deflexão do analógico (`input/stick.py`), com salto da zona morta. Não há posição absoluta: o emulador integra velocidade.
- **Sem grab e sem clone.** Até a 0.2.1 o físico era "grabado" e um clone virtual com o mesmo nome era criado. Só que o jogo abre o primeiro controle com aquele nome, que é o físico, e um dispositivo grabado não entrega nada a mais ninguém: nenhum botão funcionava nos jogos. Escrever no nó evdev do controle (`input_inject_event` no kernel) entrega os eventos a todos os leitores, como se fossem do hardware. Os controles físicos funcionam sempre, mesmo se o ScreenBridge travar, e não importa se o jogo abriu antes ou depois.
- O kernel só aceita códigos que o controle tem: se o botão escolhido não existir nele, o toque é ignorado (aparece um aviso no log).

### 6. Um código, vários sistemas

Arch‑R, ROCKNIX, AmberELEC, dArkOS e ArkOS diferem só em pastas, usuário dos scripts de menu e onde ficam as units do systemd. `platforms.py` detecta o sistema (os-release, plymouth, marcadores) e expõe essas diferenças. O instalador, o launcher do menu e o `ctl` usam essa detecção. Tabela completa em [COMPATIBILITY.md](COMPATIBILITY.md).

Sem systemd ativo para o serviço, `start_server` tenta uma unit transitória (`systemd-run --unit=screenbridge-live`) e, por último, um processo em nova sessão com pid em `/tmp/screenbridge.pid`.

### 7. Configuração: arquivo único, três interfaces

`screenbridge.conf` (INI comentado) é a fonte da verdade. O **menu do console**, a **CLI `ctl`** e a seção **No console** da página editam o mesmo arquivo:

- `settings_store.update_text` altera só a linha da chave e preserva comentários e layout. `write_raw` valida o INI e guarda `.bak`.
- Com o servidor no ar, as mudanças passam por `POST /api/config`. `[stream]` e `[ui]` valem ao vivo (são transmitidas aos clientes como `settings` / `ui`). `[server]`, `[capture]`, `[input]` e `[system]` reiniciam o servidor com `os.execv` (mesmo PID, ≈0,4 s + inicialização). Os clientes recebem `restarting` e reconectam sozinhos.
- Perfis (`PRESETS`), modos de stylus (`STYLUS`) e temas (`THEMES`) são atalhos para conjuntos de chaves.

#### Detectar stylus (`input/learn.py`)

Ler a configuração do emulador seria frágil: o formato do `drastic.cfg` não é documentado e muda entre versões. Por isso o mapeamento vem do próprio controle:

- **Automático** (`stick_axes = auto`, `stylus_button = auto`): o merge escolhe o primeiro gamepad com um analógico centrado. Usa o analógico direito (`ABS_RX/RY`, senão `ABS_Z/RZ`, senão o esquerdo) e `BTN_TR2`, senão `BTN_THUMBR`.
- **Detectar** (`StylusLearner`, uma máquina de estados pura, testada por unidade):
  - `stick`: o eixo que passa de 70% do curso define o par de eixos, e o passo termina quando o par volta a menos de 30%;
  - `button`: o primeiro `EV_KEY` com valor 1 define o botão;
  - gatilhos analógicos (eixo em repouso numa ponta) são recusados com uma mensagem.
- A detecção não faz grab nem escreve nada: lê o controle físico diretamente. O jogo continua recebendo tudo.
- Onde roda:
  - `LearnSession` (thread, 30 s) é usada pelo servidor (`POST/GET /api/stylus/learn`): ao terminar, ele salva com `learned_changes` e reinicia após 1,5 s;
  - pelo menu do console, no próprio processo;
  - por `ctl stylus detect`.

### 8. Conexão: Wi‑Fi padrão, rede do console e cabo opcional (`net/`)

O transporte não muda: é sempre HTTP/WebSocket sobre IP. O que muda é o caminho do IP. Por isso não existe protocolo USB próprio, que exigiria driver no PC e não roda no Safari (sem WebUSB/Web Serial).

- `links.py` classifica as interfaces pelo caminho real no sysfs: `wireless/` ou `DEVTYPE=wlan` → Wi‑Fi; `/gadget` → cabo USB; `/usb…` com `type` 1 → USB‑Ethernet. Também lista adaptadores USB de rede conhecidos que ficaram sem driver, para explicar o selo INDISPONÍVEL. O IPv4 é lido por `SIOCGIFADDR`.
- `dhcp.py`: DISCOVER/OFFER/REQUEST/ACK/NAK/RELEASE num socket preso à interface (`SO_BINDTODEVICE`), respondendo por broadcast. Não envia rota padrão nem DNS, então o PC/iPad continua usando o Wi‑Fi/4G para a internet. Os "clientes" só contam depois do ACK.
- `gadget.py`: `support()` só lê (`/sys/class/udc`, `dr_mode` do `usb@ff300000` no device tree, módulos `g_ether` ou `libcomposite`+`usb_f_ecm`). `UsbGadget` liga e desliga por `modprobe g_ether` ou pelo configfs (c.1 RNDIS com `os_desc` para o Windows, c.2 CDC‑ECM para macOS/Linux/iPad).
- `hotspot.py` (**Rede do console**): quando o roteador isola os aparelhos do Wi‑Fi, nenhum endereço ou túnel local passa, porque é o roteador que descarta os pacotes entre clientes. A saída é tirar o roteador do caminho: o adaptador Wi‑Fi do console vira ponto de acesso. `support()` só lê (`pidof iwd`, `iwctl adapter <phy> show` › SupportedModes, ou `nmcli -f WIFI-PROPERTIES.AP`). Com iwd (Arch‑R) grava `/var/lib/iwd/ap/<ssid>.ap` (canal 6, `DisableHT`, `[IPv4] Address=10.66.0.1`, como o `wifictl` do Arch‑R faz para o netplay), põe o dispositivo em `Mode ap` e chama `start-profile`; o iwd dá os endereços. Com NetworkManager (ArkOS) cria a conexão `ScreenBridge-Rede` (AP, `autoconnect no`, IPv4 manual) e usa o `dhcp.py`. Ao desligar, volta o dispositivo para estação, apaga o perfil/conexão e reconecta em segundo plano (`wifictl connect`, `iwctl station … connect` ou `nmcli connection up`). Nome e senha são gerados na primeira vez (`[network] hotspot_name/password`) e mostrados como QR `WIFI:` que a câmera do iPhone/iPad reconhece.
- `manager.py`: estado das opções (active/chosen/ready/possible/unavailable, com o motivo), cabo direto depois de 8 s sem endereço, tempo limite de 60 s do modo USB e de 5 min sem ninguém na rede do console (lista ARP + leases), e `close()` desfaz tudo o que foi adicionado. A thread só trabalha fora do modo Wi‑Fi.
- O `hello` diz a cada cliente por qual tipo de link ele chegou (endereço local do socket → interface).

Testes: sysfs falso, DHCP byte a byte e o gerenciador com relógio falso (`tests/test_net.py`). Em kernel real, um par veth faz o papel do cabo e um `udhcpc` de verdade faz o papel do PC (`tests/linux_net_check.py`).

### 9. Menu no console sem dependências

`console_ui` desenha em um buffer BGRA próprio (fonte bitmap embutida com acentos compostos, QR code próprio, logo antisserrilhado por supersampling 4×4 e guardado em cache). Exibe por SDL2 via `ctypes` (KMSDRM, a mesma biblioteca que os ports usam) e lê o controle direto do evdev. Assim não depende de pygame nem de toolkit. Gira sozinho em painéis retrato. O frontend libera a tela ao abrir o port. O menu abre, liga a transmissão e pode ser fechado: o servidor continua em segundo plano.

### 10. Interface web

Uma página só para PC, iPad e o app do PC: JS sem framework nem build.

- **Visual**: superfícies "liquid glass" (`backdrop-filter`), 10 temas (5 cores × escuro/claro) por variáveis CSS em `data-theme`/`data-accent`, logo SVG que acompanha o tema, papel de parede com manchas de cor animadas (respeita `prefers-reduced-motion`).
- **Tela inicial**: sem imagem, mostra o papel de parede com o logo e um dock discreto. Com *Manter a última imagem* ligado, o último quadro fica com um aviso por cima.
- **Tema**: a página segue `[ui]` do console até a pessoa escolher um tema no aparelho (fica em `localStorage`).
- **Tela cheia**: Fullscreen API (sem travar a orientação), modo imersivo como alternativa, PWA (`manifest.json`, `display: fullscreen`) para o iPad e "instalar app".
- A cada conexão, a sequência de quadros é zerada, porque um servidor reiniciado numera de novo a partir de 0.

## Limitações conhecidas

- **Captura DRM não validada no hardware.** Structs e números de ioctl foram conferidos com os headers UAPI por testes automáticos, mas não houve RK3326 no ambiente. Pode falhar se: o framebuffer usar modifier tiled/AFBC (rejeitado com mensagem clara); o jogo usar *overlay* plane separado do primário (capturamos apenas o maior plane ativo, sem composição); o kernel negar handles (rodar como root).
- **Rotação do painel**: alguns R36S/clones têm painel nativo em retrato. Use `rotation` no servidor ou a rotação no cliente.
- **Vista da imagem** (cliente): encaixe, zoom, deslocamento e rotação por orientação da janela (`portrait`/`landscape`). O canvas é posicionado em absoluto no palco e o toque é mapeado pelo retângulo real do canvas, então zoom e deslocamento não exigem nada no servidor. Ao girar sem quadro novo (pausado), o canvas atual é girado no lugar.
- **Gestos**: `html`/`body` fixos com `touch-action: none` e `overscroll-behavior: none`. `touchmove` é cancelado fora da lista de configurações. No navegador, uma entrada extra no histórico absorve o "voltar".
- **Interação depende do emulador**: o ScreenBridge entrega eventos de entrada padrão do Linux; se o emulador não ler touchscreen/mouse, o toque não chega. Matriz atual (tudo **a validar**):
  - DraStic (padrão para NDS nos R36S): stylus via analógico + botão (direito + R2 ou R3, conforme o sistema) → modo `stick` (gamepad merge, ligado pelo item **Stylus (DS)** do menu). Suporte do DraStic a mouse/touch via SDL: desconhecido.
  - RetroArch + melonDS / DeSmuME: núcleos aceitam ponteiro/mouse; requer `input_driver = udev` e opção do núcleo de ponteiro/mouse/touch.
  - Nintendo 3DS: o RK3326 é fraco para isso; fica no roadmap.
- **Menu do console não validado no hardware**: SDL2 KMSDRM e leitura do controle foram testados em macOS (janela) e com evdev real em contêiner, não num R36S.
- **iPad**: o Safari exige que a página seja aberta pela rede local (http). Tela cheia real via "Adicionar à Tela de Início".
- **Segurança**: sem token, qualquer um na mesma rede pode ver a tela e enviar toques. Configure `token` em redes compartilhadas.
- **Áudio**: fora do escopo (o som continua saindo do console).
- **Cabo**: nenhum dos modos com cabo foi testado no R36S. O cabo de rede depende de o sistema ter o driver do adaptador (r8152, asix/ax88179). O modo USB depende do `dr_mode` da porta OTG, de o kernel ter gadget e de a placa ligar os fios de dados dessa porta (há relatos de clones em que funciona e de modelos em que não). No Windows, o `g_ether` pode pedir para escolher o driver RNDIS à mão.
