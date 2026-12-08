# Compatibilidade

Um único código para todos os sistemas. Só mudam as pastas, o usuário dos scripts de menu e onde fica o autostart. Tudo isso está em `server/screenbridge/platforms.py`. Para ver o que foi detectado: `python3 -m screenbridge.platforms`.

| Sistema | Detectado por | Pasta de instalação | Menu | Scripts de menu rodam como | Autostart (systemd) | SSH (login padrão) |
|---|---|---|---|---|---|---|
| **Arch‑R** | `/etc/os-release` contém "Arch R"/"archr", ou existe `archr-launcher` | `/storage/screenbridge` | `/storage/roms/ports` | root | `/etc/systemd/system` | Settings › Network › SSH (`root`/`archr`) |
| **ROCKNIX** | os-release "rocknix" | `/storage/screenbridge` | `/storage/roms/ports` | root | `/storage/.config/system.d` (raiz somente leitura) | Configurações de rede (`root`/`rocknix`) |
| **AmberELEC** | os-release "amberelec" | `/storage/screenbridge` | `/storage/roms/ports` (Tools é recriado no boot) | root | `/storage/.config/system.d` | Configurações de rede (`root`/`amberelec`) |
| **dArkOS** | `text.plymouth` contém "dArkOS" | `/opt/screenbridge` | `/roms/ports`, `/roms2/ports`, `/opt/system/Tools` | `ark` (sudo sem senha) | `/etc/systemd/system` | Options › Enable Remote Services (`ark`/`ark`) |
| **ArkOS** | `text.plymouth` "ArkOS", ou `/opt/system` + `/home/ark` | `/opt/screenbridge` | idem dArkOS | `ark` | `/etc/systemd/system` | Options › Enable Remote Services (`ark`/`ark`) |
| Outro Linux | — | `/storage/screenbridge` se existir `/storage/roms/ports`, senão `/opt/screenbridge` | `ports` encontrado | root | `/etc/systemd/system` | — |

O Arch‑R é construído com o sistema de build do ROCKNIX, por isso é testado antes.

## Requisitos comuns

- Kernel com DRM/KMS (todos os sistemas para RK3326 atuais). Captura por `/dev/fb0` como alternativa.
- Python ≥ 3.7, só biblioteca padrão. O ArkOS (Ubuntu 19.10) tem Python 3.7, e a suíte de testes roda em 3.7.
- JPEG: `libturbojpeg` do sistema, ou a cópia que vem em `server/vendor/linux-aarch64/` (glibc ≥ 2.17), ou Pillow.
- `uinput` para toque, mouse e stylus. Sem ele, só a visualização funciona.
- Cabo de rede (opcional): driver do adaptador USB‑Ethernet no kernel (Realtek `r8152`, ASIX `asix`/`ax88179_178a`) e `ip` (iproute2 ou busybox). A tela Conexão avisa quando o adaptador não tem driver.
- Cabo USB (experimental, opcional): UDC em `/sys/class/udc`, porta OTG que não esteja como `dr_mode = host` e `g_ether` ou `libcomposite` + `usb_f_ecm`. A tela Conexão mostra INDISPONÍVEL com o motivo quando falta algo.
- Menu do console: SDL2 (`libSDL2-2.0.so.0`, que todos esses sistemas têm por causa dos ports). Sem SDL2, o launcher liga só a transmissão.

## O que foi verificado

| Item | Como |
|---|---|
| Detecção de cada sistema | testes unitários (`tests/test_console.py`) simulando os arquivos de cada um |
| Instalação a partir do pacote em `ports` | contêiner Linux aarch64 fingindo ser Arch‑R: instala, apaga a pasta do pacote, liga, segunda execução |
| Python 3.7 e 3.12, aarch64 | suíte completa em contêineres `python:3.7-slim` e `python:3.12-slim` |
| uinput, gamepad merge, leitura do controle pelo menu | kernel Linux real (contêiner privilegiado) |
| Cabo de rede direto (endereço, DHCP, ping/HTTP, retirada do cabo) | kernel Linux real com par veth e `udhcpc` (contêiner privilegiado) |
| Opções de conexão, cabo USB (comandos, configfs, tempo limite) | testes unitários com sysfs falso |

**Ainda não validado em hardware**: captura DRM durante os jogos, o menu em KMSDRM no console, o instalador em cada um dos sistemas reais e os modos com cabo (adaptador USB‑Ethernet e cabo USB). Veja o [ROADMAP](ROADMAP.md).
