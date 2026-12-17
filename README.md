<p align="center"><img src="client/web/logo.svg" width="96" alt="ScreenBridge"></p>

# ScreenBridge

**Espelhe a tela do seu console portátil RK3326 (R36S e similares) no PC ou iPad, com baixa latência, e toque nos jogos de DS pela tela grande.**

O console continua rodando o jogo, e os controles físicos continuam funcionando. O ScreenBridge captura a imagem que já está sendo exibida, envia pela rede local e aceita toques e cliques como uma entrada *adicional*.

> **Primeira vez?** Siga o **[guia passo a passo com imagens](GUIA.md)** (também em [PDF](GUIA.pdf)).

<p align="center"><img src="docs/img/temas.png" alt="Os 10 temas da interface" width="900"></p>

```
 Console (Arch-R, ROCKNIX, AmberELEC, dArkOS, ArkOS)      PC (Windows/macOS/Linux) · iPad
┌──────────────────────────────────┐   Wi-Fi/USB   ┌───────────────────────────────┐
│ jogo ─► tela (DRM/KMS)           │               │ navegador · app ScreenBridge  │
│          │ captura scanout       │  JPEG por     │   ┌───────────────────────┐   │
│          ▼                       │  WebSocket ──►│   │   imagem do jogo      │   │
│ ScreenBridge (Python, nice 10)   │               │   └───────────────────────┘   │
│          ▲                       │ ◄── toques,   │     mouse / toque             │
│ uinput: touch, mouse, stylus     │     cliques   │                               │
│ menu no console (Ports)          │               │                               │
└──────────────────────────────────┘               └───────────────────────────────┘
```

## Destaques

- **Plug and play**: copie para a pasta `ports` do cartão SD e abra *Ports › ScreenBridge*. Ele se instala sozinho, liga a transmissão e mostra um **QR code** para o iPad. O app do PC encontra o console sozinho.
- **Um código para vários sistemas**: Arch‑R, ROCKNIX, AmberELEC, dArkOS e ArkOS ([compatibilidade](docs/COMPATIBILITY.md)).
- **Leve**: Python puro (sem pip), JPEG via libjpeg‑turbo NEON (cópia aarch64 inclusa), `nice 10`. Não captura nada quando ninguém está assistindo.
- **Baixa latência**: captura direta do framebuffer exibido (DRM/KMS), sem filas, controle de fluxo por ack. Sempre o quadro mais novo.
- **Interação**: tocar no iPad ou clicar no PC vira toque na tela do console.
- **Wi‑Fi, rede do console ou cabo**: Wi‑Fi por padrão; se o roteador não deixa o iPad chegar no console, o console cria a **própria rede Wi‑Fi** e mostra um QR code para entrar nela; com um adaptador USB‑Ethernet, cabo de rede no roteador ou direto no PC/iPad (o console dá o endereço sozinho); cabo USB direto como opção experimental. A tela **Conexão** mostra o que funciona no seu console e por quê.
- **Fácil e configurável**: menu no próprio console (perfis, conexão, tema, autostart, atualização, diagnóstico), seção *No console* na página e, para quem quer mexer, `screenbridge.conf` comentado, CLI `ctl` e API HTTP.
- **Bonito**: visual "liquid glass", 10 temas (Grafite, Rubi, Ametista, Safira, Esmeralda × escuro/claro) sincronizados entre console e página, tela cheia e app no iPad (PWA).

## Instalação

### No console

**Opção fácil (cartão SD):** extraia `ScreenBridge-<versão>-console.zip` dentro da pasta `ports` da partição de jogos e abra **Ports › ScreenBridge**.

**Pela rede (SSH ativo):**

```bash
python3 scripts/deploy_from_pc.py 192.168.1.50              # Arch-R / ROCKNIX / AmberELEC
python3 scripts/deploy_from_pc.py 192.168.1.50 --user ark   # ArkOS / dArkOS
```

**Manual, no console:** `bash scripts/install.sh` (`--yes`, `--service`, `--no-menu`…).

### No PC / iPad

| Aparelho | Como |
|---|---|
| Qualquer um | navegador em `http://IP-DO-CONSOLE:8090/` |
| Windows | `ScreenBridge-<versão>-windows.zip`: extraia e abra `ScreenBridge.exe` (sem instalar nada) ou `ScreenBridge.bat` do `-pc.zip` (Python 3) |
| macOS / Linux | `screenbridge-desktop.sh` do `-pc.zip`, ou `python3 client/desktop/screenbridge_desktop.py` |
| iPad | escaneie o QR do console → Safari → *Compartilhar › Adicionar à Tela de Início* |

Detalhes: [docs/INSTALLATION.md](docs/INSTALLATION.md).

## Configuração rápida

```bash
cd /storage/screenbridge/server        # /opt/screenbridge/server no ArkOS/dArkOS
python3 -m screenbridge.ctl status
python3 -m screenbridge.ctl preset economia       # equilibrado | latencia | economia | qualidade
python3 -m screenbridge.ctl theme safira light    # tema do menu e padrão da página
python3 -m screenbridge.ctl set stream.fps 25     # qualquer chave do screenbridge.conf
python3 -m screenbridge --diagnose
```

Tudo isso também está no menu do console e em ⚙ › *No console* na página. Referência completa: [docs/USAGE.md](docs/USAGE.md).

## Gerar os pacotes

```bash
python3 tools/build_release.py        # dist/*-console.zip e *-pc.zip
python tools/build_exe.py             # dist/ScreenBridge/ScreenBridge.exe + dist/ScreenBridge-<ver>-windows.zip (rodar no Windows; ou pela CI em cada tag v*)
python3 tools/make_screenshots.py --themes && python3 tools/build_guide_pdf.py   # imagens + GUIA.pdf
```

## Estado do projeto (v0.2)

| Recurso | Implementado | Testado aqui | No console real |
|---|---|---|---|
| Servidor HTTP/WebSocket, ack, métricas, API de configuração | ✅ | ✅ testes automáticos + navegador | pendente |
| JPEG (libturbojpeg via ctypes, cópia aarch64 / Pillow) | ✅ | ✅ macOS e Linux aarch64 (Python 3.7 e 3.12) | medir no Cortex‑A35 |
| Captura DRM/KMS (scanout, PRIME/dma‑buf) | ✅ | ⚠️ só ABI (structs/ioctls), sem GPU no ambiente | **pendente — crítico** |
| Captura /dev/fb0 (alternativa) | ✅ | ⚠️ idem | pendente |
| Interface web: temas, tela inicial, tela cheia, PWA, toque, ajustar imagem (pinça/girar) | ✅ | ✅ Chrome (PC e emulação de iPad) com fonte sintética | testar no Safari do iPad |
| Ampliação na placa de vídeo do aparelho (xBR, FSR, Anime4K, limpar compressão) | ✅ | ✅ Chromium no Mac, quadros de teste, 2–7 ms | testar no Safari do iPad |
| Envio só das faixas que mudaram | ✅ | ✅ testes de reconstrução + navegador (13% da tela, 3,4 KB/quadro na captura de teste) | medir com jogos e no Cortex‑A35 |
| WebRTC (opção nas configurações, desligada de início) | ✅ | ✅ Chromium ↔ servidor no Mac; biblioteca aarch64 ↔ aiortc em Linux aarch64 | testar no Wi‑Fi com iPad e PC |
| App do PC (descoberta automática + janela) | ✅ | ✅ macOS, incluindo o binário PyInstaller | testar o `.exe` no Windows |
| Touchscreen / mouse virtuais (uinput) | ✅ | ✅ kernel Linux aarch64 real (contêiner) | testar com RetroArch/DraStic |
| Menu no console (SDL2, controle por evdev, temas) | ✅ | ✅ janela no macOS, evdev real em contêiner, telas renderizadas | testar em KMSDRM |
| Rede do console (o console cria a própria rede Wi‑Fi: iwd no Arch‑R, NetworkManager no ArkOS) | ✅ | ✅ comandos e arquivos por testes com sysfs falso; QR codes lidos de volta | **testar no R36S com o adaptador Wi‑Fi** |
| Conexão por cabo (USB‑Ethernet direto/roteador, cabo USB experimental) | ✅ | ✅ cabo direto com veth + DHCP real em kernel Linux; demais por testes com sysfs falso | **testar com adaptador e cabo** |
| Instalação multi‑sistema e pacote para `ports` | ✅ | ✅ detecção (testes) e fluxo completo em contêiner "Arch‑R" | testar em cada sistema |

Nada marcado como pendente deve ser considerado funcionando. Limitações em [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md#limitações-conhecidas).

## Documentação

- [Guia para iniciantes (com imagens)](GUIA.md) · [PDF](GUIA.pdf)
- [Instalação](docs/INSTALLATION.md) · [Uso e configuração](docs/USAGE.md) · [Compatibilidade](docs/COMPATIBILITY.md)
- [Arquitetura e decisões técnicas](docs/ARCHITECTURE.md) · [Desenvolvimento e testes](docs/DEVELOPMENT.md)
- [Solução de problemas](docs/TROUBLESHOOTING.md) · [Roadmap](docs/ROADMAP.md)

## Licença

MIT — veja [LICENSE](LICENSE). Inclui libjpeg‑turbo (licenças BSD/IJG/zlib, em `server/screenbridge/vendor/`). O pacote do console inclui também a libdatachannel (MPL‑2.0, com libjuice, usrsctp, plog, nlohmann/json e OpenSSL; licenças em `server/screenbridge/vendor/linux-aarch64/LICENSE-libdatachannel.txt`). Os shaders de ampliação em `client/web/shaders/` são xBR‑lv2 (Hyllian), FSR 1 (AMD, porte do libretro) e Anime4K (bloc97), todos MIT, com a atribuição em cada arquivo. A contagem de jogadores em `server/screenbridge/data/players.tsv.gz` vem da [libretro-database](https://github.com/libretro/libretro-database) (CC BY‑SA 4.0, © equipe libretro e colaboradores) e continua sob essa licença.
