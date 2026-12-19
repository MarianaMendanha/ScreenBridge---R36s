# Uso

> Versão ilustrada, passo a passo: [GUIA.md](../GUIA.md).

## No console

### Menu (Ports › ScreenBridge)

| Item | Ação |
|---|---|
| Transmissão | liga/desliga o servidor |
| Jogos multiplayer | os jogos dos cartões que aceitam 2 ou mais jogadores, com capa, título, sistema e um selo (2P, 4P, ou 2P · outro console). **A** abre as opções do jogo: **Jogar agora**, quantos jogadores, tirar da lista, mostrar todos os jogos, procurar de novo. Veja [Jogos multiplayer](#jogos-multiplayer) |
| Qualidade | **A** abre a lista: Equilibrado, Fluido (60 fps), Latência mínima, Economia, Qualidade máx., cada um com o que muda. **A** usa, **B** volta |
| Conexão | Wi‑Fi (padrão), Rede do console, Cabo de rede, Cabo USB (experimental), com selo EM USO/ESCOLHIDO/PRONTO/POSSÍVEL/INDISPONÍVEL e o motivo. **A** ativa. Veja [Conexão por cabo](#conexão-por-cabo) |
| Iniciar com o console | autostart (systemd) |
| PIN de acesso | mostra o PIN (4 números) quando está ligado. **A** abre: ligar/desligar e **Trocar o PIN** (esquece os aparelhos e fecha quem estiver vendo). Veja [PIN](#pin-para-ver-o-console) |
| Aparelhos | quem está conectado agora (aparelho, IP, desde quando, vendo a tela ou esperando o PIN), quem já entrou com o PIN (última vez) e as tentativas com PIN errado (quando, IP, pausa). Em vermelho no menu quando houve PIN errado. Cima/baixo escolhe um aparelho conectado e **A** desconecta ele (a página não reconecta sozinha). **A** em "Apagar tentativas" limpa os PINs errados |
| Tema | **A** abre os 5 temas de uma vez, cada um com o cartão Escuro e o Claro nas cores dele. Cima/baixo escolhe a cor, esquerda/direita o claro ou escuro, **A** usa, **B** volta. A capa do ScreenBridge no Ports segue o tema |
| Atualização | mostra se há versão nova no GitHub; **A** baixa (SHA-256 conferido), instala mantendo a configuração e reabre o menu. Também `python3 -m screenbridge.ctl update [check]` |
| QR code e endereço | QR em tela cheia para o iPad |
| Diagnóstico | encoder, uinput, servidor/captura, sistema, endereço |
| Sair | fecha o menu; **a transmissão continua** |

Controles: D‑pad ou analógico esquerdo, **A** ou Enter = confirmar, **B** = voltar, **SELECT** = sair do port. Toda mudança é gravada no `screenbridge.conf`. Perfil e tema valem na hora. Opções de entrada reiniciam o servidor (≈2 s).

Abrir o menu já liga a transmissão (`--start`). Se o servidor estiver ocupado transmitindo e demorar a responder, o menu continua mostrando LIGADO (ele também confere se a porta está aberta e se o serviço está ativo) e **Ligar** não abre um segundo servidor.

**Capa no Ports:** ao abrir o menu, ao trocar o tema (no menu, pelo PC/iPad ou por `ctl theme`) e na instalação, o ScreenBridge grava `ports/images/ScreenBridge-image.png` nas cores do tema e aponta a entrada `./ScreenBridge.sh` do `ports/gamelist.xml` para ela. O gamelist só é alterado se for um XML válido, por inserção de texto (o resto do arquivo fica igual) e com cópia em `gamelist.xml.screenbridge-backup` na primeira vez. Uma imagem escolhida pelo usuário nunca é trocada. `python3 -m screenbridge.cover` refaz, `python3 -m screenbridge.cover remove` desfaz (o `uninstall.sh` chama). O frontend lê o gamelist ao iniciar: a capa aparece depois de reiniciá-lo. Para usar só a linha de comando: `python3 -m screenbridge.console_ui --help`.

### Jogos multiplayer

A lista se monta sozinha a partir dos cartões (`/storage/roms` e o segundo cartão): ROMs de cada sistema e os Ports. Cada vez que a tela abre, o ScreenBridge confere se entrou ou saiu algum jogo (pela data das pastas e dos `gamelist.xml`) e só lê os cartões de novo quando mudou; **Procurar jogos de novo** força a leitura. Só são lidas as pastas dos sistemas do catálogo do ArchR (`systems.cfg`) e os Ports; `LOST+FOUND` (arquivos recuperados por um reparo do cartão), `themes`, backups e afins ficam de fora. Um número de coleção na frente do nome (`021 Contra`, `0003 Mortal Kombat 3`) não atrapalha.

Quantos jogadores, nesta ordem:

1. **você**: o que foi escolhido em **Jogadores** (automático, 1, 2, 3, 4), guardado em `config/games.json` (mantido nas atualizações). Também é lá que fica o **Tirar da lista**;
2. **do scraper**: o `<players>` do `gamelist.xml` do sistema (ou do `gameinfo.xml` de um port do PortMaster);
3. **base libretro**: o número de jogadores da [libretro-database](https://github.com/libretro/libretro-database) (`metadat/maxusers`, licença CC BY-SA 4.0), que vai junto em `server/screenbridge/data/players.tsv.gz`, pelo nome do arquivo (região e marcações entre parênteses não contam). Cobre NES, SNES, N64, Mega Drive, Master System, Game Boy/Color/Advance, PC Engine, Atari e outros. Para gerar de novo: `python3 tools/build_players_db.py <pasta da libretro-database>`;
4. **lista do ScreenBridge**: `server/screenbridge/data/multiplayer_extra.json`, para o que a base não cobre (Ports, PlayStation, arcade).

Os filtros (Esq/Dir) separam 2 jogadores, 3 ou mais e **Outro console**: Game Boy, GBA, Game Gear, Neo Geo Pocket, Lynx, WonderSwan, DS e PSP, em que o segundo jogador é outro console (cabo ou wireless) e não um segundo controle. O selo do jogo diz, por exemplo, `2P · outro console`.

**Jogar agora** abre o jogo do mesmo jeito que o launcher do ArchR: `runemu.sh <rom> -P<sistema> --controllers=…` com os controles na ordem do SDL, então os jogadores escolhidos na página (⚙ › Controles › Jogadores) entram como P2 a P4. Escolha os jogadores **antes** de abrir o jogo. O núcleo é o padrão do sistema (o que foi trocado só para um jogo no launcher não vale aqui). Ao sair do jogo, o menu volta para a lista.

As capas são as mesmas do launcher (`gamelist.xml`, `media/images`, `media/covers`, `media/boxart`, `media/thumbnails`, `images`). Ficam reduzidas em `~/.cache/screenbridge/covers/`; a lista dos cartões em `~/.cache/screenbridge/games.json`. `python3 -m screenbridge.library` mostra no terminal o que a tela mostraria (`--all` para todos os jogos).

### Linha de comando (SSH)

```bash
cd /storage/screenbridge/server          # ou /opt/screenbridge/server
python3 -m screenbridge.ctl status       # JSON: ligado, clientes, endereço, perfil, tema, autostart
python3 -m screenbridge.ctl start | stop | restart
python3 -m screenbridge.ctl preset equilibrado|fluido|latencia|economia|qualidade
python3 -m screenbridge.ctl theme grafite|rubi|ametista|safira|esmeralda [dark|light]
python3 -m screenbridge.ctl autostart on|off
python3 -m screenbridge.ctl connection             # opções de conexão e o estado de cada uma (JSON)
python3 -m screenbridge.ctl connection wifi|ethernet|usb
python3 -m screenbridge.ctl set stream.fps 25      # qualquer chave: seção.chave valor
python3 -m screenbridge.ctl config                 # caminho do screenbridge.conf
```

Com o servidor ligado, `ctl` aplica as mudanças por `POST /api/config` (o servidor valida, grava e reinicia se preciso). Desligado, edita o arquivo direto. `scripts/start.sh` e `scripts/stop.sh` são atalhos para `ctl` (`start.sh -f` roda em primeiro plano com log).

Ligado e sem ninguém assistindo, o servidor fica dormindo: não captura nem codifica nada.

### Conexão por cabo

| Modo | O que o console faz | Fica salvo |
|---|---|---|
| `wifi` (padrão) | nada: o servidor responde em todas as interfaces, então um adaptador USB‑Ethernet ligado a um roteador também funciona | sim (`[network] mode`) |
| `ethernet` | igual ao `wifi` com roteador. Num **cabo direto** (link ativo e nenhum endereço em 8 s), o console assume `10.44.0.1/24` no adaptador e responde DHCP ali (`10.44.0.10`–`50`, sem rota padrão e sem DNS, para o PC/iPad manter a internet). Tirou o cabo: endereço e DHCP saem | sim |
| `usb` (experimental) | o console vira placa de rede USB (`g_ether`, ou configfs com RNDIS + CDC‑ECM), com `10.55.0.1/24` + DHCP e `169.254.55.1/16` para quem só usa link-local. Desliga sozinho se nenhum PC/iPad conectar em 60 s | **nunca**: ao reiniciar, volta ao Wi‑Fi |

Nada disso altera arquivos do sistema. São só endereços, módulos e configfs em tempo de execução, desfeitos ao sair. `ctl connection usb` precisa do servidor ligado. Pela página, só dá para trocar entre `wifi` e `ethernet`, porque o modo USB derruba o adaptador Wi‑Fi da porta OTG.

## No PC e no iPad

### Tela inicial e tela cheia

Sem imagem na tela (procurando, conectando, pausado), aparece o **papel de parede do tema** com o logo grande, o estado da conexão, um botão principal (Iniciar / Parar / Reconectar / Escolher console), o botão de configurações e, discretas, as bolinhas de cor do tema.

Com imagem, a barra flutuante mostra estado, console, **FPS**, **latência**, modo de controle, pausar, ⚙, **Ajustar imagem** e tela cheia.

- **Tela cheia**: botão de tela cheia ou **F** (F11). Usa a Fullscreen API e não trava a orientação: em pé ou deitado, você escolhe. Sem ela (iPhone, alguns iPads), entra no modo imersivo da página. Os controles aparecem no canto ao mexer o mouse ou tocar.
- **Como app**: no iPad, *Adicionar à Tela de Início*; no PC, o app ScreenBridge ou "Instalar app" do Chrome/Edge (PWA). Abre direto em tela cheia.
- **Gestos da página bloqueados**: arrastar não rola, pinça e dois toques não dão zoom (só a lista de configurações rola). No navegador, o gesto de voltar (borda do iPad, botão Voltar) não sai da página: fecha o painel aberto e continua no jogo.
- Atalhos: **F** tela cheia · **S** configurações · **Esc** sai da tela cheia / solta o mouse.

### Ajustar imagem

O botão de recorte na barra (em tela cheia, no canto) abre um painel sobre a imagem. Enquanto ele está aberto, nenhum toque vai para o console.

- **Arrastar** move · **pinça** ou **roda do mouse** muda o tamanho (30–400%) · **dois toques** centralizam em 100%.
- **Inteira** (proporção, com bordas) · **Preencher** (sem distorcer, corta) · **Esticar** (tela toda) · **Pixel** (escala inteira). Escolher um encaixe volta o tamanho a 100%.
- **↺ ↻** giram 90°. "Auto" segue a rotação do painel informada pelo console.
- **Redefinir** volta a Inteira, Auto, 100%, centralizado.

O ajuste é salvo neste aparelho, **um para a tela em pé e outro para deitada** (`sb.view.portrait` e `sb.view.landscape` no `localStorage`). Girar o iPad troca de ajuste na hora. O toque continua certo com qualquer tamanho, posição ou rotação.

### Configurações (⚙)

O painel tem quatro abas, para não virar uma rolagem longa: **Tela** (Aparência e Imagem), **Controles** (Botões do console e Jogadores), **Console** (escolher o console no app do PC e No console) e **Desempenho**. A última aba aberta fica salva no navegador; uma aba sem nada para mostrar some (por exemplo, Console numa página que não tem menu do console).

| Seção | Opção | Efeito |
|---|---|---|
| Console | lista / IP / Procurar | só no app do PC: escolher o console |
| Aparência | Escuro · Claro · Automático | modo de cor (Automático segue o sistema) |
| | Grafite · Rubi · Ametista · Safira · Esmeralda | cor do tema |
| | Manter a última imagem… | ao pausar/desconectar, mantém a imagem (com um aviso) em vez do papel de parede |
| Imagem | Ajustar imagem | abre o painel de ajuste (abaixo) |
| | Entrar em tela cheia ao iniciar | |
| | Qualidade, FPS, Resolução, Prioridade | do **servidor** (vale para todos os clientes) |
| | Ampliação: Nítida (padrão: amplia por pixels inteiros e realça um pouco as cores), Suave, Pixels quadrados, Pixel art (xBR), 3D (FSR) ou IA para desenho (Anime4K, experimental). Os três últimos rodam na placa de vídeo deste aparelho (WebGL2); com eles aparece *Limpar a compressão* | só neste aparelho |
| | Cor: Normal (4:2:0) ou Cheia (4:4:4, quadros ~40% maiores) · Enviar só o que mudou na tela | do **servidor** |
| | Imagens por WebRTC (desligado de início): ligado, as imagens vão por WebRTC quando o aparelho consegue e o painel mostra o canal em uso; desligado, tudo vai pelo WebSocket | só neste aparelho |
| Botões do console | botões na tela, teclado, controle, modo controle | ver *Botões do console* |
| Jogadores | jogador de cada fonte, teste de atraso | ver *Multiplayer local* |
| No console | Perfil, Conexão, Tema do console, Autostart, Reiniciar, Configuração avançada | grava no `screenbridge.conf` do console |
| Desempenho | métricas e HUD | |

Preferências de aparência, imagem e controle ficam no navegador (`localStorage`). **Tema:** enquanto você não escolhe um neste aparelho, a página segue o tema do console (`[ui]`), inclusive ao vivo. Escolhendo um, ele vale só aqui. *Usar o tema escolhido no console* volta a seguir o console.

**Configuração avançada** mostra o arquivo inteiro. *Salvar e reiniciar* valida o INI, guarda `screenbridge.conf.bak` e reinicia o servidor.

## Controle

Tocar no iPad ou clicar/arrastar no PC vira toque na tela do console (touchscreen virtual, ST + MT), no mesmo ponto da imagem. Desde a 0.2.5 é o único modo do player: os modos mouse e stylus pelo analógico saíram por não funcionarem bem nos jogos. O servidor ainda aceita os eventos antigos (`absmouse`, `mouse`, `stick`) para clientes antigos.

Os controles físicos continuam funcionando o tempo todo.

### Botões do console

Desde a 0.2.6 o PC/iPad também aperta os botões do console. O servidor escreve os eventos no próprio controle do console (o mesmo nó evdev que os jogos leem, sem grab), como o stylus. Por isso funciona no menu e em todos os jogos, e os botões físicos continuam valendo.

- Na tela: fora da imagem. Deitado, dos lados (formato R36H); em pé, embaixo (formato R36S). Mostrar: Automático (toque), Sempre, Nunca.
- Tipo de controle na tela (⚙ › Controles): **Botões** (padrão, como no console) ou **Por áreas** (`client/web/pad-areas.js`), no mesmo espaço fora da imagem. Por áreas: o analógico aparece onde o polegar esquerdo toca e some ao soltar (envia o analógico esquerdo ou, se escolhido, o direcional); à direita, A, B, X e Y são quatro áreas grandes em volta de um centro (A direita, B embaixo, X em cima, Y esquerda), cada dedo segura um botão e deslizar troca de botão. L1 L2 · R2 R1 ficam em faixas em cima, Select/FN/Start pequenos embaixo. **Ajustar áreas** mostra a divisão: arrastar o centro e as quatro linhas (a ordem não muda), tocar acende a área que seria apertada (nada vai para o console), **Voltar ao padrão** desfaz. Fica salvo no navegador (`sb.pad.areas.portrait` / `.landscape`), separado para em pé e deitado.
- Teclado: padrão do RetroArch (setas, X=A, Z=B, S=X, A=Y, Q/W=L1/R1, 1/2=L2/R2, Enter=Start, Shift dir.=Select, Backspace=FN). Cada tecla pode ser trocada; fica salvo no navegador.
- Controle ligado no PC/iPad (Gamepad API, mapeamento padrão): botões pela posição, analógicos esquerdo e direito.
- Mensagem: `{"t":"input","kind":"pad","button":"a","action":"down|up"}` e `{"t":"input","kind":"pad","stick":"left|right","x":-1..1,"y":-1..1}`. Botões: `a b x y l1 r1 l2 r2 select start fn l3 r3 up down left right`. Tudo é solto quando o cliente desconecta.
- `[input] buttons = true` (padrão). Com `false` o modo `pad` não aparece.
- **Modo controle** (tela inicial ou ⚙ › Controles › Botões do console): a transmissão para (o console não captura nada), mas a conexão continua e os botões do controle e do teclado seguem para o console. O controle é lido por um timer de 8 ms, não por quadro de animação, para continuar funcionando com a janela atrás de outras. O app do PC abre o Chrome/Edge com `--disable-backgrounding-occluded-windows`, porque o Chrome para de ler controles em página escondida. Minimizada, a janela para de ler o controle.
- L3/R3 do controle (cliques dos analógicos) também são enviados.

### Multiplayer local (vários controles)

Até 4 jogadores no mesmo console: o próprio console é o **P1**, e cada fonte de botões da página (os botões na tela, o teclado e cada controle ligado no PC/celular) pode ser **P1, P2, P3, P4** ou desligada, em ⚙ › Controles › **Jogadores**. Dá para jogar com o console + 1 controle externo (externo em P2) ou com 2 controles externos (um em P1, outro em P2). Dois controles no mesmo PC podem ser jogadores diferentes.

- P1 continua sendo o controle do próprio console (injeção, como acima). Do P2 ao P4, o console cria um controle virtual por jogador (uinput), que se apresenta como um **controle de Xbox 360 com fio** (`Microsoft X-Box 360 pad`, 045e:028e). O ArchR já traz a configuração dele para o RetroArch, o SDL e o PortMaster, então nada é instalado no console.
- **Escolha o jogador antes de abrir o jogo.** O launcher do ArchR passa ao jogo os controles que existem quando ele abre, na ordem: o do console é o P1, o primeiro virtual é o P2. O controle virtual é criado quando a página escolhe aquele jogador e continua ligado até o ScreenBridge parar, mesmo que a página feche, para o jogo não perder o jogador.
- Os atalhos do RetroArch (Select + …) continuam só no P1: o P2 não fecha o jogo.
- Testado no R36S com Arch‑R (Contra, NES): o P2 virtual entra como jogador 2, aparece na Porta 2 do RetroArch, e volta sozinho se for recriado com o jogo aberto.
- Para 3 ou 4 jogadores, alguns sistemas pedem multitap nas opções do núcleo (SNES, Mega Drive, PS1); no N64 é direto.
- **Testar o atraso dos controles** (⚙ › Controles › Jogadores): 10 s de eco a ~60 Hz pela mesma conexão dos botões, mais o tempo que o navegador leva para entregar cada toque/tecla. Até 20 ms é bom; acima de 35 ms (ou mais de 1% de picos acima de 80 ms) não vale a pena jogar por aquele aparelho. Quem joga pelo celular olha a tela do PC ou do console, então só o atraso dos botões importa.
- Mensagens: as de `pad` ganham `"player": 2..4` (sem o campo = 1, como antes). A página avisa quais jogadores usa com `{"t":"players","use":[1,2],"label":"PC · Teclado"}` e pode pedir `{"t":"players","remove":2}`; o console responde a todos com `{"t":"players","max":4,"pads":[1,2],"who":{"1":[…],"2":[…]}}`. Ao desconectar, cada página solta só os botões dela.
- `[input] players = 4` (padrão). Com `1`, só o controle do console.

### Som do jogo

Configurações › **Som do jogo**: `No console` (padrão), `Neste aparelho` (silencia o alto-falante do console enquanto alguém ouve) ou `Nos dois`. Também em `[audio] mode` no arquivo de configuração (`console` | `device` | `both`).

O servidor grava o *monitor* do PipeWire (o que iria para o alto-falante, antes do volume e do mudo) em blocos de 20 ms. Envia em Opus (~70 kbit/s) para navegadores com WebCodecs em página segura (https) e em PCM 16 bits (~1,5 Mbit/s) para os outros, o que inclui a página comum por `http://`. O alto-falante volta ao normal quando o último ouvinte sai, ao fechar o servidor e, se o servidor cair com ele mudo, no próximo início.

Custo medido no R36S: +11 a 16% de um núcleo (parecord + Opus). A imagem não espera o som.

### RetroArch (melonDS / DeSmuME)

Use `input_driver = udev` e, nas opções do núcleo, ponteiro do tipo *touch* ou *mouse*. O toque do PC/iPad chega como touchscreen.

## Arquivo de configuração

`config/screenbridge.conf` dentro da pasta de instalação (INI comentado). Ordem de leitura: `config/screenbridge.conf` → `/etc/screenbridge.conf` → `--config` → `$SCREENBRIDGE_CONFIG`. Depois vêm as opções de linha de comando.

| Seção | Chaves |
|---|---|
| `[server]` | `port`, `name`, `token` (com token: `http://IP:8090/?token=SEGREDO`; app do PC: `--token`), `web_root`, `client_timeout_s`, `ack_timeout_s`, `max_clients` (conexões mortas, ver TROUBLESHOOTING) |
| `[capture]` | `backend` (`auto`/`drm`/`fbdev`/`synthetic`), `drm_device`, `fb_device`, `rotation`, `skip_unchanged` |
| `[stream]` | `fps`, `quality`, `scale`, `subsampling`, `max_inflight`, `idle_release_s`, `encoder` |
| `[input]` | `enabled`, `backend`, `devices`, `display_size`, `gamepad_merge`, `gamepad_device`, `stick_axes`, `stylus_button`, `stick_gain`, `input_rotation` |
| `[system]` | `nice`, `cpu_affinity`, `discovery`, `discovery_port` |
| `[network]` | `mode` (`wifi`/`ethernet`; o modo USB nunca é salvo) |
| `[ui]` | `theme` (`grafite`/`rubi`/`ametista`/`safira`/`esmeralda`), `appearance` (`dark`/`light`) |

Servidor em primeiro plano: `python3 -m screenbridge --port 8090 --capture drm --fps 30 --quality 80 --scale 0.5 --input uinput -v`.

## PIN para ver o console

Desligado de início. Ligue no menu do console (**PIN de acesso**) ou no PC/iPad (⚙ › Console › No console › **Pedir PIN para ver o console**).

- Ligado, um PC/iPad novo só vê a pergunta do PIN: nada de imagem, botões, som ou configurações. Com o PIN certo, o aparelho guarda uma chave e não é perguntado de novo (a chave é por console e por navegador).
- O PIN só aparece no console: no menu, no painel do QR code e na tela do QR. Quem liga o PIN pelo PC/iPad continua entrando.
- Errar 5 vezes pausa as tentativas por 30 s; cada erro seguinte dobra a pausa, até 15 min.
- **Trocar o PIN** faz todos os aparelhos digitarem de novo, e quem estiver vendo para na hora.
- O próprio console (menu, `ctl`) nunca é perguntado. A atualização mantém o PIN e os aparelhos (`config/pairing.json`, só o dono lê; as chaves ficam guardadas como hash).
- Num PC/iPad que já entrou, apagar os dados do site no navegador faz pedir o PIN de novo.

## Sala online (amigos pela internet)

Configurações › **Sala**. Quem está fora de casa entra por um link, sem instalar nada,
e joga como o próximo jogador livre (P2, depois P3 e P4). Cabem até 3 convidados
(`[room] max_guests`); você e seus próprios aparelhos não contam.

- **Conectar o Tailscale**: se o console não tiver Tailscale, estiver com ele parado ou sem
  login, o menu Sala (e o menu do console, em QR code › Sala online, botão A) resolve na
  ordem: instala (baixa de pkgs.tailscale.com, conferido pelo sha256, em
  `~/.local/share/screenbridge/tailscale`), liga o serviço `tailscaled` do sistema (ou um
  próprio do ScreenBridge, que volta a cada início) e mostra o link/QR de login. Depois do
  login a sala fica pronta sozinha. O console aparece no Tailscale como `screenbridge`.
- **Sala aberta na internet** liga o [Tailscale Funnel](https://tailscale.com/kb/1223/tailscale-funnel)
  no console: um endereço `https://<console>.<tailnet>.ts.net/` que repassa para a porta
  dos convidados (`[room] guest_port`, 8091, só em 127.0.0.1). Na primeira vez o Tailscale
  pode pedir para liberar o Funnel na sua conta: a página mostra o link. O Funnel continua
  ligado depois de reiniciar o console até você desligar aqui.
  Comando equivalente: `tailscale funnel --bg --yes --https=443 http://127.0.0.1:8091`
  (desligar: o mesmo com `off` no fim).
- **Copiar convite** copia a mensagem com o link (vale `[room] invite_hours`, 24 h) e, se
  quiser, o **PIN da sala** (4 números, diferente do PIN do console). Há atalhos para
  WhatsApp e Telegram. **Trocar PIN** invalida todos os links e quem já tinha entrado
  precisa entrar de novo.
- Quem abre o link escolhe um personagem ou uma foto, digita um apelido e o PIN. Isso fica
  salvo no aparelho dele, que volta sem digitar o PIN enquanto você não o desconectar.
  Depois de 5 PINs errados há pausas crescentes (até 15 min).
- **Na sala** mostra todo mundo; você tem **Desconectar** para cada convidado (ele precisa
  do link e do PIN para voltar).

O que um convidado pode: ver a imagem, ouvir o som e apertar os botões do **próprio
jogador**, e só com um jogo aberto (`[room] guest_input = game`; no menu do console e no
menu do ScreenBridge ele só assiste). Ele não recebe o P1, o toque, o mouse, as
configurações, os saves nem a API: tudo que chega pela porta dos convidados é tratado como
convidado, não importa o que peça.

Cada pessoa recebe a sua própria transmissão: com 3 convidados a internet de casa envia
3 vezes mais. O atraso do controle de quem está longe soma a distância de ida e volta.

## Saves dos jogos

Botão do disquete na barra. Lista, copia e devolve saves; nada roda com um jogo aberto.

- **Onde procura:** nos dois cartões (`/storage/roms`, `/storage/games-external`), nas pastas dos sistemas, até 4 níveis abaixo de cada uma, inclusive `backup/`, `saves/` e `save/` (DraStic). Arquivos `.srm .sav .dsv .eep .fla .sra .mpk .mcd .mcr .rtc .bkr`. Também procura as pastas de save do PSP (`psp/PSP/SAVEDATA` e a cópia antiga do ArkOS em `PSP/ppsspp/PSP/SAVEDATA`) e a pasta de saves do RetroArch. Pula `bios`, `media`, `nvram` e parecidas.
- **Nome do jogo:** pela ROM com o mesmo nome (sem as tags `(USA)`, `[!]`…) ou, no PSP, pelo `PARAM.SFO` (nome do jogo e do save) e o ícone `ICON0.PNG`. A figura vem de `<sistema>/media/images/<rom>.png`.
- **Separado da transmissão:** cada pedido roda `python3 -m screenbridge.saves` num processo à parte, com `nice 19` e disco em prioridade *idle*. Ele recusa se `/run/archr/current-game` aponta para um processo vivo, se `archr-game-save-exit` está gravando ou se há um emulador conhecido rodando.
- **Gravar:** antes de substituir, copia o que estava lá para `save-backups/<data>` (guarda as 15 últimas), grava num arquivo temporário e troca de uma vez, mantém a data do save enviado e chama `sync`.
- **Comparar com o PC:** cada save tem `key` (o mesmo save em qualquer cartão: `psp/<pasta>` ou `<sistema>/<arquivo>`) e `hash` (sha1 do conteúdo). O app do PC guarda cada versão em `<pasta>/<Sistema>/<Jogo>/<data>[ - detalhe]/` com um `save.json` (`key`, `hash`, origem). O mesmo hash não é guardado duas vezes.
- **Pasta no PC:** fica em `~/.screenbridge/desktop.json` (`backup_root`). Os caminhos `/api/backup/*` e `/api/fs` do app do PC só respondem para o próprio PC (127.0.0.1).

## API HTTP (para quem quer integrar)

| Método e caminho | Corpo / resposta |
|---|---|
| `GET /api/info` | mesmo conteúdo do `hello` do WebSocket (versão, display, settings, input, tema…) |
| `GET /api/config` | `raw`, `presets`, `stylus_modes`, `profile` (com `stylus_label`), `ui`, `themes`, `platform`, `autostart` |
| `POST /api/config` | `{"raw": "..."}` · `{"preset": "economia"}` · `{"stylus": "r3"}` · `{"set": {"stream": {"fps": 25}}}`. Resposta: `{"ok": true, "restart": bool}` |
| `POST /api/stylus/learn` | `{}` começa a detectar a stylus (30 s) · `{"cancel": true}` cancela |
| `GET /api/stylus/learn` | `state` (`idle`/`stick`/`button`/`done`/`timeout`/`cancelled`/`error`), `message`, `result` (`stick_axes`, `stylus_button`, `label`), `remaining`, `applied`. Em `done`, salva e reinicia sozinho |
| `GET /api/connection` | `mode` (em uso), `saved_mode`, `message`, `links` (`name`, `kind` wifi/ethernet/usb/other, `carrier`, `ipv4`), `peers` (endereços dados por DHCP), `options` (`id`, `label`, `state` active/chosen/ready/possible/unavailable, `detail`) |
| `POST /api/connection` | `{"mode": "wifi"\|"ethernet"\|"usb"}`. Resposta: o mesmo estado, mais `message` (resultado) e `status_message`. Status 400 com o motivo se não der |
| `POST /api/autostart` | `{"enabled": true}` |
| `POST /api/restart` | reinicia o servidor |
| `GET /api/pairing` | `enabled`, `devices` (quantos aparelhos entraram com o PIN). O PIN não sai pela rede |
| `POST /api/pairing` | `{"enabled": true\|false}` · `{"change_pin": true}`. Ligado, a resposta traz `key` para o aparelho que pediu continuar entrando |
| `GET /api/saves` | `playing`, `game`, `items` (`ref`, `key`, `hash`, `game`, `system_name`, `detail`, `card_label`, `mtime`, `size`, `image`…) |
| `GET /api/saves/image?ref=` | figura do jogo (PNG) |
| `POST /api/saves/download` | `{"refs": [...]}` ou `{"all": true}` → `.zip` com `manifest.json`. 409 com um jogo aberto |
| `POST /api/saves/upload?name=` | corpo: o arquivo (zip ou save solto). Resposta: `upload` e `rows` (`n`, `game`, `target`, `action` new/newer/older/same/dup/no_game) |
| `POST /api/saves/apply` | `{"upload": ..., "picks": [n...]}` → `done`, `skipped`, `backup` |
| `GET /ws` | WebSocket: quadros JPEG (cabeçalho de 28 bytes) + mensagens JSON |

Com `token` definido, envie `X-ScreenBridge-Token` ou `?token=`. Com o PIN ligado, envie a chave do aparelho em `X-ScreenBridge-Key` ou `?key=` (no WebSocket, `/ws?key=`). Sem ela, `/api/info` responde só `{"t": "pin", ...}` e o resto responde 403. No WebSocket, `{"t": "pair", "pin": "1234", "device": "iPad"}` responde `{"t": "paired", "key": ...}` e depois o `hello`, ou `{"t": "pin", "error": "wrong", "left": n}` / `{"error": "wait", "wait": s}`.

## App do PC — opções

```bash
python3 client/desktop/screenbridge_desktop.py --host 192.168.1.50:8090 --token SEGREDO
python3 client/desktop/screenbridge_desktop.py --discover      # lista consoles e sai
python3 client/desktop/screenbridge_desktop.py --no-window     # só serve a página em 127.0.0.1:47801
```

## Métricas

| Métrica | Significado |
|---|---|
| Latência estimada | captura no console → desenhado na sua tela (≈ e2e − RTT/2). Não inclui o atraso do monitor. |
| RTT | ida e volta na rede |
| Captura / Codificação | tempo no console por quadro |
| CPU do ScreenBridge | % de **um** núcleo (100 = um núcleo inteiro) |
| CPU total do console | uso dos 4 núcleos (jogo incluso) |
| Quadros iguais ignorados | quadros não reenviados por não terem mudado |
