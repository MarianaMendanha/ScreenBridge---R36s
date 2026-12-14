# Instalação

> Passo a passo ilustrado para iniciantes: [GUIA.md](../GUIA.md) / [GUIA.pdf](../GUIA.pdf). Este documento é a referência técnica.

## Requisitos

| Lado | Requisito |
|---|---|
| Console | RK3326 (R36S e similares) com Arch‑R, ROCKNIX, AmberELEC, dArkOS ou ArkOS — ver [COMPATIBILITY.md](COMPATIBILITY.md). Python ≥ 3.7 (já vem em todos). Rede: adaptador Wi‑Fi USB (o R36S não tem Wi‑Fi) ou USB‑Ethernet. |
| PC | Windows: `ScreenBridge-<versão>-windows.zip` (sem dependências) **ou** Python ≥ 3.9 para o pacote `-pc.zip`. macOS/Linux: Python 3. Qualquer navegador moderno também serve. |
| iPad | Safari na mesma rede. |

O encoder JPEG para aarch64 (libjpeg‑turbo 2.0.2, glibc ≥ 2.17) **vem junto** em `server/vendor/linux-aarch64/`, então nenhum pacote precisa ser instalado no console. Se a biblioteca do sistema existir, ela tem preferência.

## Pacotes de download

Gerados por `python3 tools/build_release.py` (e pela CI em cada tag `v*`):

| Arquivo | Conteúdo |
|---|---|
| `ScreenBridge-<versão>-console.zip` | `ScreenBridge.sh` + pasta `ScreenBridge/` — copiar para a pasta `ports` |
| `ScreenBridge-<versão>-pc.zip` | `ScreenBridge.bat`, `screenbridge-desktop.sh`, `screenbridge_desktop.py`, `web/` |
| `ScreenBridge-<versão>-windows.zip` | app do PC para Windows: extraia a pasta e abra `ScreenBridge.exe` (PyInstaller, gerado na CI ou com `tools/build_windows.bat`) |

## Opção A — Cartão SD (plug and play)

1. Extraia `ScreenBridge-…-console.zip` dentro da pasta `ports` da partição de jogos do cartão.
2. No console: **Ports › ScreenBridge** (ArkOS/dArkOS também em **Tools**).

Na primeira execução, `ScreenBridge.sh`:

1. se não for root, reexecuta com `sudo -E` (ArkOS/dArkOS rodam scripts de menu como `ark`);
2. vê que existe a pasta `ScreenBridge/` ao lado com uma `VERSION` diferente da instalada e roda `install.sh --yes --no-service --menu` (log em `/tmp/screenbridge-install.log`);
3. se a instalação deu certo, apaga a pasta do pacote (o frontend listaria os `.sh` dela como jogos);
4. abre o menu no console (`python3 -m screenbridge.console_ui --start`), que já liga a transmissão. Se o menu não puder abrir a tela, cai para `ctl start` (só a transmissão).

Atualizar = copiar o novo pacote para `ports` e abrir de novo. O seu `screenbridge.conf` é mantido.

## Opção B — Pela rede, a partir do PC (SSH)

Ative o SSH no console ([COMPATIBILITY.md](COMPATIBILITY.md) tem o caminho e o login de cada sistema) e, na pasta do projeto:

```bash
python3 scripts/deploy_from_pc.py 192.168.1.50                 # Arch-R, ROCKNIX, AmberELEC (root)
python3 scripts/deploy_from_pc.py 192.168.1.50 --user ark      # ArkOS, dArkOS
python3 scripts/deploy_from_pc.py 192.168.1.50 --service       # e liga junto com o console
```

No Windows: `scripts\deploy.bat 192.168.1.50`. Usa o cliente OpenSSH do Windows 10/11 (*Configurações › Aplicativos › Recursos opcionais › Cliente OpenSSH*). Envia um `tar` para `/tmp/screenbridge-upload` e roda `install.sh --yes --deps --menu`.

## Opção C — Manual (no console)

```bash
bash scripts/install.sh              # pergunta cada passo
bash scripts/install.sh --yes        # aceita os padrões
```

| Opção | Efeito |
|---|---|
| `--yes` | aceita os padrões sem perguntar |
| `--deps` / `--no-deps` | instalar (ou não) libjpeg‑turbo pelo `pacman`/`apt` se **nenhum** encoder funcionar |
| `--menu` / `--no-menu` | criar (ou não) as entradas em Ports/Tools (`--ports` é sinônimo) |
| `--service` / `--no-service` | iniciar (ou não) junto com o console (systemd) |
| `--prefix DIR` | outra pasta de instalação |

## O que o instalador faz (e não faz)

- Detecta o sistema (`python3 -m screenbridge.platforms`) e copia para a pasta dele: `/storage/screenbridge` (Arch‑R, ROCKNIX, AmberELEC — partição de dados, sobrevive a atualizações) ou `/opt/screenbridge` (ArkOS, dArkOS).
- Preserva `config/screenbridge.conf`; na primeira vez cria a partir de `screenbridge.conf.default`.
- Testa o encoder JPEG; só oferece instalar pacote se nenhum funcionar.
- Carrega `uinput` se faltar (não persistente).
- Cria `ScreenBridge.sh` em cada pasta `ports` existente (e em Tools no ArkOS/dArkOS). A cópia é atômica, então funciona mesmo se o script estiver rodando. Nunca sobrescreve um arquivo com o mesmo nome que não seja do ScreenBridge. Tudo o que cria fica listado em `.installed-files`.
- Autostart (opcional): unit systemd em `/etc/systemd/system` ou, nos sistemas com raiz somente leitura (ROCKNIX/AmberELEC), em `/storage/.config/system.d`.
- **Não** altera nenhum arquivo existente do sistema. `scripts/uninstall.sh` remove o que foi criado.

## Verificar

```bash
cd /storage/screenbridge/server        # ou /opt/screenbridge/server
python3 -m screenbridge --diagnose     # captura, encoder, uinput, emuladores, rede → READY / NOT READY
python3 -m screenbridge.ctl status
```

Rode o diagnóstico **com um jogo aberto** (via SSH): ele salva `/tmp/screenbridge_drm_turbojpeg.jpg`. Copie para o PC e confira se mostra o jogo. O menu do console também tem **Diagnóstico**.

## PC e iPad

- **Windows (app)**: extraia `ScreenBridge-<versão>-windows.zip` e abra `ScreenBridge.exe` de dentro da pasta `ScreenBridge-Windows` (não tire ele de lá: a pasta `_internal` precisa estar junto). Se o Windows mostrar "O Windows protegeu o computador", clique em **Mais informações › Executar assim mesmo**: o aviso aparece para qualquer programa sem certificado de assinatura pago, não é vírus. Procura o console na rede (UDP 47800) e abre uma janela do Chrome (ou do Edge, se não tiver Chrome) em modo app. Permita no firewall (rede privada).
- **Atualizar o app do Windows** (a partir da 0.2.16): quando sai uma versão nova, o app avisa ao abrir e mostra em ⚙ › Console o botão **Atualizar o app do PC**. Ele baixa o novo pacote, confere o SHA‑256 (do `latest.json` da release), fecha, troca os arquivos **na mesma pasta** (atalhos continuam valendo e não sobram cópias de versões antigas) e abre de novo. Uma cópia da versão anterior fica em `%LOCALAPPDATA%\ScreenBridge\previous`; se a cópia falhar, os arquivos antigos voltam. O pacote `-pc.zip` (Python) só avisa e aponta a página da versão.
- **Windows/macOS/Linux (Python)**: `ScreenBridge.bat` ou `screenbridge-desktop.sh` do pacote `-pc.zip`, ou `python3 client/desktop/screenbridge_desktop.py`.
- **Qualquer navegador**: `http://IP-DO-CONSOLE:8090/`.
- **iPad**: escaneie o QR do console, abra no Safari e use *Compartilhar › Adicionar à Tela de Início*. O ícone abre em tela cheia, como um app.

## Gerar o executável do PC

```bash
pip install pyinstaller
python tools/build_exe.py           # dist/ScreenBridge/ (pasta) e dist/ScreenBridge-<ver>-windows.zip no Windows
```

Ou `tools\build_windows.bat`. O workflow `.github/workflows/release.yml` roda os testes, gera os zips e o `.exe` (com teste de fumaça) e anexa tudo ao release da tag.

## Remover

```bash
bash /storage/screenbridge/scripts/uninstall.sh     # ou /opt/screenbridge/...
```

Para o servidor, desliga o autostart e apaga as entradas de menu listadas em `.installed-files`. Antes de apagar a pasta de instalação (que inclui as suas configurações), ele pergunta. Pacotes instalados pelo `pacman`/`apt` são mantidos.
