# Instalação

## Requisitos

**R36S**: Arch-R (testado o design para 3.x; ArkOS/ROCKNIX no roadmap), Python 3.8+ (incluído no Arch-R), `libjpeg-turbo` (o instalador oferece instalar via `pacman` se faltar), rede Wi-Fi/USB-Ethernet.

**PC Windows**: Python 3.9+ ([python.org](https://www.python.org/downloads/) — marque *Add python.exe to PATH*) e Microsoft Edge (já vem no Windows). Nenhum pacote `pip`.

**iPad**: Safari, mesma rede do console.

## 1. Habilitar SSH no R36S

archr-launcher › **Settings › Network › SSH**. Login padrão do Arch-R: `root` / `archr` — troque em *Settings › Network › Root password*.

Descubra o IP em *Settings › Network* (ou use `archr.local`).

## 2a. Instalar a partir do PC (recomendado)

Na pasta do projeto, no PowerShell/Prompt:

```bash
python scripts/deploy_from_pc.py 192.168.1.50
```

ou dê dois cliques em `scripts\deploy.bat` e digite o IP. A senha é pedida duas vezes (envio e instalação). Para iniciar junto com o console, acrescente `--service`.

O script usa o cliente OpenSSH do Windows 10/11. Se faltar: *Configurações › Aplicativos › Recursos opcionais › Cliente OpenSSH*.

## 2b. Instalar manualmente

Copie a pasta para o console (Samba, cartão SD ou `scp`) e, via SSH:

```bash
sh /caminho/ScreenBridge/scripts/install.sh
```

Opções: `--yes` (aceita os padrões), `--deps`/`--no-deps`, `--ports`/`--no-ports`, `--service`/`--no-service`, `--prefix DIR`.

## O que o instalador faz (e não faz)

- Copia para `/storage/screenbridge` (partição de dados; sobrevive a atualizações do sistema). Preserva seu `config/screenbridge.conf`.
- Se não houver encoder JPEG, **pergunta** antes de rodar `pacman -S --needed libjpeg-turbo`.
- Carrega o módulo `uinput` se necessário (não persistente).
- Cria `/storage/roms/ports/ScreenBridge.sh` (liga/desliga pelo menu Ports) — pergunta antes.
- Opcionalmente cria `/etc/systemd/system/screenbridge.service` — pergunta antes, padrão **não**.
- **Não** altera nenhum arquivo existente do sistema. `scripts/uninstall.sh` remove tudo o que foi criado.

## 3. Verificar

```bash
sh /storage/screenbridge/scripts/diagnostics.sh
```

Procure `READY: capture=drm encoder=turbojpeg`. O diagnóstico salva amostras em `/tmp/screenbridge_drm_turbojpeg.jpg` — copie para o PC e confira se mostra o jogo (rode com um jogo aberto, via SSH).

## 4. PC e iPad

- **Windows**: dois cliques em `client\desktop\ScreenBridge.bat`. O console é encontrado automaticamente; se não for (redes com isolamento de clientes), abra ⚙ e digite o IP.
- **iPad**: Safari › `http://IP-DO-R36S:8090/`. Para tela cheia: Compartilhar › *Adicionar à Tela de Início* e abra pelo ícone.

## Atualizar / remover

Atualizar: rode o deploy de novo. Remover: `sh /storage/screenbridge/scripts/uninstall.sh`.
