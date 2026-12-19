# Desenvolvimento

## Rodar sem o console

Em qualquer máquina com Python ≥ 3.7. Fora do Linux, o backend `auto` vira a fonte sintética, que simula um layout de DS e desenha um cursor onde a entrada simulada indicar.

```bash
cd server
python3 -m screenbridge --capture synthetic --input simulated --port 8090 -v
```

Abra `http://localhost:8090/` ou rode o app do PC (`client/desktop/screenbridge_desktop.py`), que encontra o servidor pela descoberta UDP. Para JPEG: `libturbojpeg` (Homebrew: `jpeg-turbo`; Debian: `libturbojpeg0`) ou `pip install pillow`. Em Linux aarch64, a cópia em `server/vendor/` já basta.

Menu do console no computador (precisa de SDL2 — Homebrew `sdl2`):

```bash
cd server
python3 -m screenbridge.console_ui --window                          # setas, Enter, Esc
python3 -m screenbridge.console_ui --demo --theme safira:light \
        --screen main --select 4 --screenshot /tmp/menu.png          # renderiza um PNG (Pillow)
```

## Testes

```bash
python3 -m unittest discover -s tests -v
```

| Arquivo | Cobre |
|---|---|
| `test_units.py` | ABI do kernel (structs DRM/uinput e ioctls conferidos com os headers UAPI), protocolo, WebSocket (RFC 6455), encoder, escala, rotação, analógico, validação de entrada (incluindo o Mouse absoluto movendo também o mouse relativo), economia de energia do Wi‑Fi com um `iw` falso, configuração |
| `test_server_e2e.py` | servidor real em TCP: página, `/api/info`, *path traversal*, stream com ack, clamp de configurações, toque, soltura ao desconectar, token, ociosidade |
| `test_console.py` | `settings_store` (comentários preservados, perfis, stylus, `[ui]`, validação, `.bak`), detecção de cada sistema, `ctl` offline, servidor ocupado que demora a responder (continua LIGADO e Ligar não abre outro), capa do Ports (PNG por tema, gamelist criado/editado/intocado/restaurado), menu do console (navegação, liga/desliga, perfis, stylus, Detectar stylus, Conexão, tema, desenho de todas as telas), detecção da stylus (analógico + botão, gatilho recusado, escolha automática), paletas (contraste) e logo |
| `test_menu_speed.py` | telas do menu que guardam pedaços pintados (Como jogar, Chamar mais gente, Entrar numa partida, Convites recebidos, marcar amigos, Tema): cada toque sai igual, byte a byte, à tela pintada do zero, em vários temas; com o menu parado, os cartões do próximo toque já ficam prontos; fundo e logo de cada tema iguais ao cálculo ponto a ponto |
| `test_net.py` | conexão por cabo: classificação das interfaces (sysfs falso), DHCP byte a byte (sem rota/DNS, NAK, pool), suporte a gadget (UDC, `dr_mode`, módulos), comandos do g_ether/configfs, gerenciador (cabo direto após 8 s, retirada do cabo, endereço do roteador intocado, modo USB com tempo limite e link-local), rede do console (iwd e NetworkManager: perfil AP com senha protegida, falha do adaptador revertida, volta à rede de casa, tempo limite de 5 min, QR `WIFI:`) |
| `linux_hotspot_check.py` | Linux com NetworkManager (contêiner serve, sem rádio): a linha `nmcli connection add` da rede do console é aceita e guarda modo AP, WPA2 e 10.66.0.1/24; a falha do `up` sem rádio é relatada e a conexão é apagada |
| `linux_net_check.py` | Linux + root: cabo de rede direto com par veth, DHCP do console respondido a um `udhcpc` real, ping/HTTP pelo cabo, retirada do cabo |
| `linux_uinput_check.py` | Linux + root: touchscreen/mouse uinput lidos de volta pelo evdev, stylus escrita no próprio controle simulado (sem segundo controle, botões físicos continuam chegando a quem já tinha o controle aberto), leitura do controle pelo menu (D‑pad, A/B, Select, analógico, auto‑repetição), Detectar stylus (direto e pelo clone do merge) e escolha automática |

Linux aarch64 (o mesmo do RK3326) em Docker num Mac Apple Silicon:

```bash
# suíte em Python 3.7 (ArkOS) e 3.12, sem instalar nada: usa a libturbojpeg do vendor
for v in 3.7 3.12; do docker run --rm --platform linux/arm64 -v "$PWD":/sb:ro python:$v-slim \
  sh -c "cp -r /sb /w && cd /w && python3 -m unittest discover -s tests"; done
# biblioteca WebRTC do console contra outro WebRTC (aiortc)
docker run --rm --platform linux/arm64 -v "$PWD":/src python:3.12-slim \
  sh -c "pip install -q aiortc && python3 /src/tests/linux_webrtc_check.py"
# recompilar a biblioteca WebRTC (libdatachannel) para o console
tools/build_libdatachannel.sh
# uinput com kernel real
docker run --rm --privileged --platform linux/arm64 -v "$PWD":/sb:ro python:3.12-slim \
  sh -c "cd /sb && python3 tests/linux_uinput_check.py"
# cabo de rede direto com rede real (veth + udhcpc)
docker run --rm --privileged --platform linux/arm64 -v "$PWD":/sb:ro python:3.12-slim \
  sh -c "apt-get update -qq && apt-get install -y -qq iproute2 busybox iputils-ping >/dev/null && cd /sb && python3 tests/linux_net_check.py"
```

A CI (`.github/workflows/release.yml`) roda a suíte em contêineres Python 3.7 e 3.12 antes de gerar os pacotes.

## Ferramentas

| Comando | Gera |
|---|---|
| `python3 tools/build_release.py` | `dist/ScreenBridge-<versão>-console.zip` e `-pc.zip` |
| `python tools/build_exe.py` (ou `tools\build_windows.bat`) | `dist/ScreenBridge/ScreenBridge.exe` e `dist/ScreenBridge-<ver>-windows.zip` (PyInstaller em pasta, sem UPX, com dados de versão; rodar no Windows) |
| `python3 tools/make_screenshots.py [--themes]` | imagens do guia em `docs/img/` (Chrome headless; precisa de `pip install websocket-client pillow`). Mascara nome do computador e IPs. |
| `python3 tools/build_guide_pdf.py` | `GUIA.pdf` a partir do `GUIA.md` (pandoc + Chrome) |
| `python3 tools/make_font.py` | `console_ui/font_data.py` (fonte do menu, com acentos compostos) |

Depois de mudar a interface: `make_screenshots.py --themes` → `build_guide_pdf.py`.

## Testar no R36S

```bash
python3 scripts/deploy_from_pc.py IP-DO-CONSOLE        # --user ark no ArkOS/dArkOS
ssh root@IP-DO-CONSOLE
cd /storage/screenbridge/server                        # /opt/screenbridge/server no ArkOS/dArkOS
python3 -m screenbridge --diagnose
python3 -m screenbridge.ctl stop && python3 -m screenbridge -v    # primeiro plano, com log
python3 ../tests/linux_uinput_check.py
```

Checklist de validação no hardware (abra issues/PRs com os resultados):

1. `--diagnose` com o frontend, com RetroArch e com DraStic abertos → backend, formato, modifier, tempo de captura e de codificação.
2. Menu do console (Ports › ScreenBridge) em cada sistema: abre, lê o controle, gira certo, volta ao frontend.
3. Latência e FPS no HUD com 1 e 2 quadros em trânsito, Wi‑Fi 2,4/5 GHz.
4. FPS do jogo com e sem transmissão (RetroArch: *Show FPS*).
5. Modos de controle × emuladores (preencha a matriz em `ARCHITECTURE.md`), em especial Stylus (DS) com DraStic.

## Convenções

- Servidor: só biblioteca padrão do Python ≥ 3.7. Dependências nativas só via `ctypes` e opcionais.
- Nada de processamento por pixel em Python no caminho quente (o menu desenha linhas inteiras; o logo é calculado uma vez e guardado em cache).
- Cliente web: JS sem framework nem build.
- Tudo que toca o sistema do console deve ser reversível e registrado para o `uninstall.sh`.
- Commits pequenos, um assunto por commit.

## Adicionar…

- **Backend de captura**: subclasse de `capture.base.CaptureSource` (`open`/`grab`/`close`/`describe`), registrada em `capture/__init__.py::_build`.
- **Backend de entrada**: implemente os métodos de `SimulatedBackend` e escolha em `input/manager.py::InputManager._create`.
- **Sistema operacional**: subclasse de `platforms.Platform` (pastas, usuário, unit_dir) e regra em `platforms.detect()`, com teste em `test_console.py`.
- **Tema**: cor nas tabelas de `client/web/style.css` (escuro e claro), em `console_ui/theme.py::_TINTS` e em `settings_store.THEMES`.
