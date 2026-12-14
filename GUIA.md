<p align="center"><img src="client/web/logo.svg" width="110" alt="Logo do ScreenBridge"></p>

# Guia do ScreenBridge

Veja e controle a tela do seu console portátil (R36S e parecidos) no **PC** ou no **iPad**, pela rede Wi‑Fi de casa (padrão) ou, se preferir, por cabo.

![Visão geral: console, Wi‑Fi, PC e iPad](docs/img/visao-geral.png)

Este guia tem duas partes:

- **Parte 1 — Começo rápido** (para todo mundo): copiar, abrir e usar. Não precisa saber programar.
- **Parte 2 — Para quem quer mexer**: configurações, linha de comando e arquivo de configuração.

> **Versão 0.2.** O ScreenBridge foi testado em computador e em Linux ARM igual ao do console. Ainda falta testar no R36S de verdade a captura da imagem durante os jogos. Se algo não funcionar, veja [Problemas comuns](#problemas-comuns).

---

## Parte 1 — Começo rápido

### O que você precisa

| | |
|---|---|
| **Console** | R36S (ou outro com chip RK3326) com **Arch‑R**, **ROCKNIX**, **AmberELEC**, **dArkOS** ou **ArkOS** |
| **Wi‑Fi no console** | O R36S **não tem Wi‑Fi interno**: use um adaptador Wi‑Fi USB na porta OTG e conecte o console à rede de casa |
| **PC ou iPad** | Na **mesma rede Wi‑Fi** do console |
| **Arquivos** | `ScreenBridge-0.2.5-console.zip` (console) e, se quiser o app do PC, `ScreenBridge-0.2.5-windows.zip`. |

> **Importante: Wi‑Fi ligado e na mesma rede.** O jeito padrão do ScreenBridge é pelo **Wi‑Fi** (Bluetooth não é usado). Também dá para usar cabo, com um adaptador: veja o [Passo 8](#passo-8--usar-com-cabo-opcional). Para o Wi‑Fi, antes de usar, sempre:
>
> 1. **No console:** com o adaptador Wi‑Fi USB conectado, **ligue o Wi‑Fi e conecte na rede da sua casa** (nas configurações de rede do sistema, normalmente em *Start → Network Settings* ou *Configurações → Rede*).
> 2. **No PC ou iPad:** conecte no **mesmo Wi‑Fi** (o mesmo roteador e o mesmo nome de rede). Não use os dados móveis do iPad nem uma rede de "convidados".
>
> Pelo Wi‑Fi, o PC/iPad **não se conecta direto no R36S**: os dois se encontram **pelo roteador**. Se o console estiver sem Wi‑Fi, o menu do ScreenBridge mostra **"Sem rede Wi‑Fi"** no lugar do QR code.

### Passo 1 — Copiar para o cartão SD

1. Desligue o console e coloque o cartão SD no PC.
2. Abra a parte do cartão onde ficam os jogos. Ela tem pastas como `gba`, `nes`, `psx`… e uma pasta **`ports`**.
3. Abra o arquivo `ScreenBridge-0.2.5-console.zip` e copie **os dois itens** de dentro dele para a pasta **`ports`**:

![Pasta ports com ScreenBridge e ScreenBridge.sh](docs/img/cartao-sd.png)

4. Ejete o cartão com segurança, volte com ele para o console e ligue.

> Não aparece a parte dos jogos no PC? Alguns sistemas (por exemplo, o ROCKNIX com um cartão só) usam um formato que o Windows não lê. Nesse caso, use a [instalação pela rede](#instalar-pela-rede-sem-tirar-o-cartão).

### Passo 2 — Abrir no console

1. No menu do console, vá em **Ports** (no ArkOS/dArkOS também aparece em **Tools**).
2. Escolha **ScreenBridge**.
   - Na primeira vez, ele se instala sozinho (leva alguns segundos). A pasta `ScreenBridge` que você copiou é apagada depois disso, porque já foi instalada.
3. Abre o menu do ScreenBridge, já com a **transmissão ligada**:

![Menu do ScreenBridge no console](docs/img/console-menu.png)

À direita ficam o **QR code** e o **endereço** (por exemplo `192.168.1.50:8090`). Você vai usar um dos dois no PC ou no iPad.

> Apareceu **"Sem rede Wi‑Fi"** em vez do QR? O console não está conectado. Saia do menu, ligue o Wi‑Fi nas configurações de rede do sistema e abra o ScreenBridge de novo. O endereço pode mudar quando o console reconecta: confira sempre no menu.

| Botão | O que faz |
|---|---|
| Cima / Baixo | escolhe a opção |
| Esquerda / Direita | muda o valor (Qualidade, Tema) |
| **A** | seleciona |
| **SELECT** | sai do menu (a transmissão **continua ligada**) |

> Não achou o ScreenBridge em Ports? Reinicie o console ou atualize a lista de jogos pelo menu Start.

**Capa no Ports:** o ScreenBridge cria sozinho uma capa para ele na lista do Ports, com as cores do tema escolhido (Passo 7). A capa aparece depois que a lista de jogos é recarregada (reinicie o console ou atualize a lista pelo menu Start). Se você já tinha escolhido outra imagem para o ScreenBridge, ela é mantida.

![Capa do ScreenBridge no Ports em quatro temas](docs/img/capa-ports.png)

Saia do menu (**SELECT** ou **Sair**) e abra o seu jogo normalmente. A transmissão continua funcionando por trás, e os controles físicos funcionam como sempre.

### Passo 3a — Ver no PC

Confira antes: o PC está no **mesmo Wi‑Fi** do console (veja [O que você precisa](#o-que-você-precisa)).

**Jeito mais fácil (qualquer PC):** abra o Chrome, o Edge ou o Firefox e digite o endereço que aparece no console, por exemplo `http://192.168.1.50:8090`.

Primeiro aparece a tela inicial com o logo. O botão **Iniciar** mostra a tela do console (por padrão já começa sozinho):

![Tela inicial com o logo](docs/img/pc-inicio.png)

![ScreenBridge no navegador do PC](docs/img/pc-browser.png)

**Com o app do PC (Windows):** extraia o `ScreenBridge-0.2.5-windows.zip` (botão direito › **Extrair tudo**) e, dentro da pasta **ScreenBridge-Windows**, dê dois cliques em **`ScreenBridge.exe`**. Se aparecer "O Windows protegeu o computador", clique em **Mais informações › Executar assim mesmo** (é o aviso de programa sem assinatura paga, não um vírus). Ele **encontra o console sozinho** na rede e abre a tela numa janela própria.

![App do PC encontrando o console](docs/img/pc-app.png)

> O Windows pode perguntar sobre o **firewall**: clique em **Permitir**, senão ele não acha o console. Também pode aparecer o aviso "O Windows protegeu o computador": clique em **Mais informações → Executar assim mesmo**.

Sem o `.exe`? O pacote `ScreenBridge-0.2.5-pc.zip` faz a mesma coisa. Extraia e dê dois cliques em **`ScreenBridge.bat`** (Windows) ou rode `screenbridge-desktop.sh` (macOS/Linux). Ele precisa do [Python 3](https://www.python.org/downloads/): na instalação, marque "Add python.exe to PATH".

#### Tela cheia no PC

Clique no botão de **tela cheia** (os quatro cantinhos, no fim da barra) ou aperte **F**. A imagem ocupa o monitor inteiro e a barra some. Mexa o mouse para ver os botões no canto (pausar, configurações, sair da tela cheia). **Esc** também sai.

![Tela cheia no PC](docs/img/pc-tela-cheia.png)

### Passo 3b — Ver no iPad

Confira antes: em **Ajustes › Wi‑Fi**, o iPad está conectado no **mesmo Wi‑Fi** do console. Com o iPad só nos dados móveis (4G/5G), não funciona. Também funciona no **iPhone**, do mesmo jeito.

> **Não abre no iPad/iPhone?** Siga nesta ordem:
> 1. Abra no console **QR code e endereço** e tente abrir o endereço no iPad. Embaixo do endereço, o console mostra o **último aparelho que chegou até ele**.
>    - Apareceu o iPad: a rede está ok. Feche o Safari (deslize para cima nas abas abertas) e abra de novo, ou tente o segundo endereço, o que **não tem `:8090`**.
>    - Diz **"Nenhum aparelho chegou ao console"**: a rede está bloqueando. Continue:
> 2. Desligue a **VPN** e o **Retransmissão Privada do iCloud** do aparelho, e confira se ele **não está na rede de convidados**.
> 3. Continua sem chegar? O roteador está **isolando** os aparelhos do Wi‑Fi (comum em roteadores de operadora, redes mesh e de convidados). Nenhum truque de endereço passa por isso, porque é o próprio roteador que descarta a conexão. A saída é **não usar o roteador**: use a **Rede do console** (logo abaixo). É o jeito mais direto e com menos atraso.
> 4. Outras saídas: desligar o isolamento nas configurações do roteador; a **ponte pelo PC** (no app do PC, ⚙ › **Console** › **Abrir no iPad/celular por este PC**, funciona se o PC estiver no cabo, mas passa pelo PC e fica um pouco mais lento); ou o **cabo** (Passo 8).

**Rede do console (quando o roteador bloqueia):** o console cria a própria rede Wi‑Fi e o iPad/iPhone entra nela, sem passar pelo roteador.

1. No console, menu → **Conexão** → **Rede do console** → **A**. Leva uns segundos.
2. Aparece uma tela com **dois QR codes**:

   ![Rede do console: entrar na rede e abrir a página](docs/img/console-rede.png)

3. Aponte a **Câmera** do iPad para o **primeiro** QR e toque em **Entrar na rede "ScreenBridge-…"**. Ou entre pelo Ajustes › Wi‑Fi com o nome e a senha mostrados.
4. Aponte para o **segundo** QR (ou digite **http://10.66.0.1:8090**) e jogue.

O nome e a senha ficam salvos: da próxima vez o iPad já conhece a rede. Enquanto ela está ligada, o console **sai do Wi‑Fi de casa** (ele só tem um rádio), então ele fica sem internet e o PC só vê o console se também entrar nessa rede. O iPhone continua com a internet dos dados móveis. Para voltar, escolha **Wi‑Fi** na tela Conexão. Se ninguém entrar na rede por 5 minutos, ou se você sair do ScreenBridge ou reiniciar o console, ele volta sozinho para o Wi‑Fi de casa. Nenhum arquivo do sistema é alterado.

> Precisa de um adaptador Wi‑Fi que crie redes (modo AP). A tela Conexão avisa (**INDISPONÍVEL**) se o seu não criar. **Ainda não testado no R36S físico.**

1. No console, abra **QR code e endereço** (ou use o QR do menu principal).

   ![QR code no console](docs/img/console-qr.png)

2. Abra a **Câmera** do iPad, aponte para o QR e toque no link que aparecer. Abre no Safari.
   ![Tela inicial no iPad](docs/img/ipad-inicio.png)

3. **Para ficar como um app, em tela cheia:** no Safari, toque em **Compartilhar** (quadrado com seta) → **Adicionar à Tela de Início** → **Adicionar**. Daí em diante, abra pelo ícone **ScreenBridge**: abre direto em tela cheia, sem a barra do Safari.

![ScreenBridge no iPad em tela cheia](docs/img/ipad.png)

No app, arrastar o dedo **não rola a página, não dá zoom e não sai do app**. O gesto de "voltar" da borda é ignorado enquanto você joga.

Jogue com o iPad **em pé ou deitado**, como preferir. O ScreenBridge guarda **um ajuste de imagem para cada jeito** (veja o passo 4). Para o iPad não girar sozinho no meio do jogo, ative o **Bloqueio de Rotação** na Central de Controle (deslize do canto superior direito).

### Passo 4 — Ajustar a imagem (tamanho, posição e rotação)

Toque no botão **Ajustar imagem** (ícone de recorte, na barra; em tela cheia ele aparece no canto ao tocar na tela). Também fica em ⚙ › Imagem.

![Ajustar imagem no iPad em pé](docs/img/ipad-ajustar.png)

| Na tela | O que faz |
|---|---|
| **Arrastar** com um dedo | move a imagem |
| **Pinça** (dois dedos) ou **roda do mouse** | aumenta ou diminui a imagem |
| **Dois toques** | volta ao centro, em 100% |
| **Inteira** | a imagem toda, sem distorcer (padrão) |
| **Preencher** | ocupa a tela toda sem distorcer, cortando as sobras |
| **Esticar** | ocupa a tela toda esticando a imagem |
| **Pixel** | escala inteira, nitidez máxima para pixel art |
| **↺ ↻** | gira a imagem 90° |
| Barra de tamanho | o mesmo que a pinça, de 30% a 400% |
| **Redefinir** | volta ao padrão |

Toque em **Pronto** para voltar a jogar. Enquanto o ajuste está aberto, os toques **não** vão para o console.

O ajuste vale para o jeito que a tela está agora: o aviso no topo do painel diz **"Salvo para a tela em pé"** ou **"Salvo para a tela deitada"**. Exemplos:

- **DS com o iPad em pé:** as duas telas do DS ficam no meio da imagem do R36S, com faixas pretas dos lados. Use **Inteira** e faça a pinça até as telas do DS ocuparem a largura do iPad. As faixas pretas saem da tela.
- **Jogo de tela larga (GBA, SNES…) com o iPad deitado:** **Inteira** ou **Preencher**.
- **Só uma parte da tela:** diminua com a pinça e arraste a imagem para onde quiser.

#### Qualidade e fluidez da imagem

**Movimento:** em ⚙ › **Imagem** › **Movimento**, **Suave** (padrão) mostra os quadros no mesmo ritmo em que o console os capturou, sem os trancos do Wi‑Fi. **Menor atraso** mostra cada quadro assim que chega.

**Ampliação:** em ⚙ › **Imagem** › **Ampliação**, o padrão **Nítida** amplia a imagem do console sem borrar e realça um pouco as cores. **Suave** amacia as bordas, e **Pixels quadrados** deixa cada pixel bem marcado. Os três modos abaixo rodam na placa de vídeo do PC/iPad, sem gastar nada do console:

| Modo | O que faz | Melhor para |
|---|---|---|
| **Pixel art (xBR)** | Redesenha as bordas em escada como linhas lisas, sem misturar as cores | Jogos 2D: GBA, SNES, sprites |
| **3D (FSR)** | Amplia seguindo as bordas e reforça a nitidez | Jogos 3D: DS, PSP, N64 |
| **IA para desenho (Anime4K)** | Reconstrói o traço; experimental, pesa mais | Jogos com cara de desenho |

![Nítida, Pixel art e IA lado a lado](docs/img/ampliacao.png)

Com esses modos aparece **Limpar a compressão**, que tira os quadradinhos do JPEG (deixe ligado). Em **Cor**, **Cheia** deixa contornos coloridos finos mais limpos, com quadros uns 40% maiores.

**Enviar só o que mudou** (ligado): o console manda só as faixas da tela que mudaram. Menos dados no Wi‑Fi e menos trabalho para o console.

Marque **Entrar em tela cheia ao iniciar** (⚙ › Imagem) para entrar em tela cheia sem apertar nada.

#### WebRTC (experimental, desligado de início)

O pacote do console já traz a biblioteca de WebRTC; você decide no aparelho se usa. Marque ⚙ › **Imagem** › **Imagens por WebRTC** e as imagens passam a ir por WebRTC sempre que o PC/iPad consegue. Quando o Wi‑Fi perde um pedaço, o quadro perdido é pulado em vez de segurar os seguintes, então há menos trancos. Se o WebRTC não conectar (por exemplo, iPad pela ponte do PC), tudo continua pelo WebSocket.

- **Ver qual está em uso:** a própria opção diz "Em uso" ou o motivo de não estar. Em ⚙ › **Desempenho**, a linha **Canal das imagens** também mostra.
- A escolha vale só para o aparelho em que você marcou.

### Passo 5 — Tocar na tela

Os controles do console continuam funcionando normalmente. O PC e o iPad são um **jeito a mais** de controlar: **tocar no iPad, ou clicar no PC, vira um toque na tela do console**, no mesmo ponto. Arrastar o dedo (ou o mouse com o botão apertado) arrasta na tela do console.

- O botão com a **mão** na barra de cima liga e desliga o toque (no PC, a tecla **T**). Desligado, você só assiste e nada vai para o console.
- O jogo precisa aceitar toque. No DraStic (DS), use a tela de baixo como sempre.

#### Botões do console pelo PC/iPad

Dá para apertar **todos os botões do console** de longe: direcional, A B X Y, L1 L2 R1 R2, Select, Start, FN e os dois analógicos. Funciona no menu do console e em qualquer jogo, porque o aperto entra no próprio controle do console (os botões físicos continuam funcionando junto).

- **Na tela (celular e iPad):** os botões aparecem fora da imagem, sem cobrir o jogo. Com o aparelho **deitado**, ficam dos lados da tela, como no R36H. **Em pé**, ficam embaixo da imagem, como no R36S. Cada toque dá um retorno visual (e vibra no Android). Arrastar o dedo no direcional troca de direção sem soltar; o analógico volta ao meio quando você solta.
- O botão com o **controle** na barra de cima mostra e esconde os botões. Em ⚙ › **Botões do console** dá para escolher *Automático* (aparece em telas de toque), *Sempre* ou *Nunca*, e ligar ou desligar os analógicos na tela.
- **Teclado (PC):** setas = direcional, **X** = A, **Z** = B, **S** = X, **A** = Y, **Q**/**W** = L1/R1, **1**/**2** = L2/R2, **Enter** = Start, **Shift direito** = Select, **Backspace** = FN. Para trocar, em ⚙ › Botões do console clique na tecla da lista e aperte a nova. Os analógicos também podem ganhar teclas.
- **Controle no PC ou iPad:** um controle de Xbox, PlayStation, 8BitDo etc. ligado ao PC/iPad (Bluetooth, sem fio ou cabo) passa a apertar os botões do console. A tela mostra quando o controle foi reconhecido (às vezes é preciso apertar um botão nele primeiro). Os botões seguem a posição: o de baixo é o B do console, o da direita é o A.
- **Modo controle (sem imagem):** use o controle do PC (Xbox, PlayStation…) para jogar olhando a **tela do próprio R36S**, sem adaptador nem cabo de controle no console. Na tela inicial do ScreenBridge, toque em **Modo controle** (ou ⚙ › Botões do console › *Modo controle*). A imagem fica desligada, então o console não gasta nada transmitindo, e os botões do próprio console continuam funcionando junto. Deixe a janela do ScreenBridge aberta e sem minimizar: no app do PC ela pode ficar atrás de outras janelas. **Ver a imagem** volta ao normal.
- Os cliques dos analógicos (L3/R3) do controle também vão para o console.
- Para o console não aceitar botões de longe: ⚙ › Console › Configuração avançada, `buttons = false` na seção `[input]`.

### Passo 5b — Som do jogo (opcional)

Em **⚙ Configurações › Som do jogo** escolha onde o som toca:

- **No console** (padrão): como sempre, só no alto-falante do console.
- **Neste aparelho**: o som vai para o PC/iPad e o alto-falante do console fica mudo enquanto alguém ouve. Ao parar, ele volta sozinho.
- **Nos dois**: no console e no aparelho.

O som chega uns 60–100 ms depois da imagem; a imagem não espera por ele, então não fica mais atrasada. No iPad, toque uma vez na tela se o som não começar (o Safari só libera o som depois de um toque).

### Passo 5c — PIN para ver o console (opcional)

Sem PIN, qualquer um na mesma rede Wi‑Fi que abrir o endereço do console vê a tela e aperta os botões. Para evitar isso, ligue o PIN no console: **Ports › ScreenBridge › PIN de acesso › Ligar o PIN**. Você também pode ligar no PC/iPad: ⚙ › No console › **Pedir PIN para ver o console**.

- O PIN tem 4 números e aparece no console: no menu, ao lado do QR code e na tela do QR code.
- Cada PC/iPad digita o PIN uma vez; depois entra direto.
- **Trocar o PIN** faz todo mundo digitar de novo. Use se alguém que não devia descobriu o número.
- Em **Aparelhos** você vê quem está conectado agora e desde quando, quem já entrou com o PIN e as tentativas com PIN errado (quando e de qual endereço). Quando alguém erra o PIN, o item fica vermelho no menu.

### Passo 5d — Backup dos saves (opcional)

Se o cartão do console estragar, você perde o progresso dos jogos. Pelo botão do **disquete** na barra de cima você guarda os saves fora do console e manda de volta quando precisar, por exemplo para um cartão novo com os mesmos jogos.

- Só funciona com **nenhum jogo aberto** no console: feche o jogo antes (o aviso aparece na tela). A cópia roda separada e com prioridade mínima, sem atrapalhar a imagem.
- Cada save aparece com o **nome do jogo**, o sistema, a figura do jogo (quando o console tem), em qual cartão está e quando foi salvo.
- **Ports** (jogos da pasta `ports`, como Hollow Knight, Stardew Valley, Celeste, Cuphead e os de 3DS do pocket-native) também entram. Cada port guarda o save num lugar diferente da sua pasta; o ScreenBridge acha esses arquivos, deixa de fora o que é jogo, log e cache, e na volta grava cada arquivo no mesmo lugar dentro da pasta do port. O port precisa estar instalado no console para receber o save.
- Cada jogo aparece **recolhido**, com o estado do save no cabeçalho. Toque no jogo para ver os saves dele, ou use **Expandir tudo / Recolher tudo**. Ao procurar um jogo, os resultados já vêm abertos.
- **No app do PC (Windows/macOS/Linux)**, os backups vão para uma pasta do PC. A padrão é *Documentos › ScreenBridge Saves*. **Trocar pasta…** abre as pastas do PC para escolher outra, inclusive uma que já tenha backups.
  - Cada save mostra **Sem backup** (ainda não tem cópia no PC), **Versão nova no console** (você jogou depois do último backup) ou **Em dia**.
  - **Fazer backup do que falta** copia só o que é novo ou mudou. Também dá para marcar saves e usar **Fazer backup dos marcados**. Cada save tem a sua barra de progresso.
  - Cada backup vira uma pasta com a data, dentro da pasta do jogo (`PlayStation/Spyro 2/2026-12-09 18h43`). Um backup novo **não apaga** os anteriores, então você guarda várias versões do mesmo jogo.
  - Em **Mandar para o console**, cada versão guardada tem o botão *Mandar para o console*.
  - Cada backup guarda **de qual console veio**. Se a pasta tem backups de mais de um console, aparece o filtro **Console** para ver só os de um deles (o conectado vem marcado). Backups feitos antes dessa versão aparecem em *Backups antigos (sem console)*.
  - As duas listas mostram **os jogos jogados por último no topo**.
- **No iPad ou num navegador comum**, **Baixar todos (.zip)** ou **Baixar os marcados** baixa um arquivo .zip. Guarde esse arquivo; para mandar de volta, use **Escolher arquivo…** com ele.
- Antes de gravar no console, você vê o que vai para onde: *Novo no console*, *Substitui um mais antigo*, *O do console é mais novo* (vem desmarcado), *Igual*. O save que estava no console é guardado numa cópia antes (pasta `save-backups` do ScreenBridge no console).
- Também dá para mandar um save solto (`.srm`, `.sav`, `.dsv`…): ele vai para a pasta do jogo com o mesmo nome.

### Passo 6 — Deixar sempre ligado (opcional)

No menu do console, **Iniciar com o console → Sim** faz o ScreenBridge ligar sozinho sempre que o console ligar. Aí não precisa abrir o Ports antes de jogar.

### Passo 7 — Temas e cores

São 10 temas: **Escuro** ou **Claro**, cada um em **Grafite**, **Rubi**, **Ametista**, **Safira** ou **Esmeralda**.

![Os 10 temas](docs/img/temas.png)

- **No console:** menu → **Tema** (Esquerda/Direita troca). O PC e o iPad passam a usar o mesmo tema, e a **capa do ScreenBridge no Ports** muda para as mesmas cores. A escolha fica salva.
- **No PC ou iPad:** ⚙ → **Aparência**. Escolha Escuro, Claro ou Automático (segue o sistema) e a cor. As bolinhas embaixo do logo, na tela inicial, também trocam a cor. A escolha fica só naquele aparelho. Para voltar a seguir o console, toque em **Usar o tema escolhido no console**.

![Aparência no PC](docs/img/pc-settings-aparencia.png)
![Tema no menu do console](docs/img/console-menu-tema.png)

**Quando a transmissão para** (botão pausar, ou o console desligou), a tela volta para o papel de parede com o logo. Prefere continuar vendo a última imagem? Ligue **Manter a última imagem quando parar ou desconectar** em **Aparência**.

### Atualizar pelo próprio console

Com o console no Wi‑Fi, o ScreenBridge confere sozinho, ao abrir, se saiu uma versão nova no GitHub. Se tiver, aparece um aviso e o item **Atualização** do menu mostra **vX.Y.Z disponível** em verde.

1. No menu, desça até **Atualização** e aperte **A**.
2. Na tela de atualização, aperte **A** de novo. A barra mostra o download (uns 7 MB), depois a conferência do arquivo e a instalação.
3. No fim, o ScreenBridge **reabre sozinho** já na versão nova. Se a transmissão estava ligada, ela é reiniciada com a versão nova. Suas configurações ficam.

Não desligue o console durante a atualização. Se algo falhar (sem internet, arquivo incompleto), nada é instalado e a versão atual continua funcionando; aperte **A** para tentar de novo. Pelo SSH também dá: `python3 -m screenbridge.ctl update`.

![Atualização no menu do console](docs/img/console-update.png)

### Passo 8 — Usar com cabo (opcional)

O Wi‑Fi continua sendo o padrão e não precisa mudar nada para usá-lo. O cabo serve para quem não tem Wi‑Fi bom ou quer menos atraso. No console, abra o menu → **Conexão**. Ali aparecem todas as opções, cada uma com um selo dizendo se dá para usar **neste** console agora, e o motivo:

![Tela Conexão no console](docs/img/console-conexao.png)

| Selo | Quer dizer |
|---|---|
| **EM USO** | é o jeito que está valendo agora |
| **ESCOLHIDO** | você escolheu, e ele está esperando o cabo ou o PC/iPad |
| **PRONTO** | dá para usar agora: aperte **A** |
| **POSSÍVEL** | falta algo (o texto diz o quê, por exemplo "ligue um adaptador") |
| **INDISPONÍVEL** | este console ou sistema não permite (o texto diz por quê) |

O R36S tem **duas** portas USB‑C: uma só carrega (DC) e a outra é a **OTG**, a de dados. Tudo abaixo usa a **OTG**. Ela tem lugar para uma coisa só: o adaptador Wi‑Fi **ou** o adaptador de rede (com um hub USB dá para ligar os dois).

| Opção | O que precisa | PC (Windows, Mac, Linux) | iPad |
|---|---|---|---|
| **Wi‑Fi** (padrão) | adaptador Wi‑Fi USB na OTG, console e PC/iPad na mesma rede | funciona | funciona |
| **Rede do console** | adaptador Wi‑Fi que crie redes (modo AP); o PC/iPad entra na rede do console (Passo 3b) | funciona | funciona |
| **Cabo de rede pelo roteador** | adaptador **USB‑Ethernet** na OTG (chip Realtek RTL8152/8153 ou ASIX; o sistema precisa ter o driver, e a tela Conexão avisa se não tiver) + cabo de rede até o roteador | funciona; o PC pode estar no Wi‑Fi ou no cabo do mesmo roteador | funciona, com o iPad no Wi‑Fi do mesmo roteador |
| **Cabo de rede direto** | o mesmo adaptador no console + cabo de rede direto até o PC (porta de rede ou adaptador USB‑Ethernet no PC) | funciona: o console dá o endereço ao PC sozinho | precisa de um adaptador USB‑C → Ethernet no iPad |
| **Cabo USB direto** (experimental) | cabo USB **de dados** da OTG até o PC/iPad; depende da placa do console e do sistema | Mac e Linux reconhecem sozinhos; no Windows pode ser preciso escolher o driver "RNDIS" | iPad com USB‑C: possível, ainda não testado |

**Cabo de rede pelo roteador:** não precisa mudar nada no menu. Ligue o adaptador e o cabo, e o endereço novo aparece no menu e no QR code.

**Cabo de rede direto (sem roteador):**

1. Ligue o adaptador USB‑Ethernet na OTG do console e o cabo de rede dele até o PC (ou até o adaptador do iPad).
2. Menu → **Conexão** → **Cabo de rede** → **A**. A escolha fica salva.
3. Em uns 10 segundos o console percebe que não há roteador e passa a usar o endereço **10.44.0.1**. Ele também dá ao PC/iPad um endereço próprio (10.44.0.10). Abra **http://10.44.0.1:8090** (o QR code do menu já mostra esse endereço).
4. O PC/iPad continua com a internet do Wi‑Fi dele, porque o console não se anuncia como saída para a internet.

**Cabo USB direto (experimental):**

1. Menu → **Conexão** → **Cabo USB** → **A**. Só aparece como **POSSÍVEL** se o sistema do console permitir. Se aparecer **INDISPONÍVEL**, o texto diz o motivo (por exemplo, o sistema deixa a porta OTG só para receber aparelhos).
2. Em até **60 segundos**, ligue um cabo de **dados** da OTG do console até o PC/iPad. Muitos cabos USB‑C baratos só carregam.
3. Abra **http://10.55.0.1:8090**. Se não abrir no iPad, tente **http://169.254.55.1:8090**.
4. Se nenhum PC/iPad conectar em 60 segundos, o modo USB **se desliga sozinho** e a porta OTG volta ao normal. Ele nunca fica salvo: ao reiniciar o console, tudo volta ao Wi‑Fi. Nenhum arquivo do sistema é alterado.

> **Por que o Cabo USB só se ativa pelo console?** Enquanto ele está ligado, a porta OTG vira "aparelho" e deixa de aceitar o adaptador Wi‑Fi. Se fosse ativado pelo PC/iPad via Wi‑Fi, a própria conexão cairia.

No PC/iPad, ⚙ → **No console** → **Conexão** mostra as mesmas opções e por qual caminho aquela tela está ligada. Por ali dá para trocar entre Wi‑Fi e Cabo de rede.

> **Ainda não testado no R36S físico:** os três jeitos com cabo. O cabo de rede direto foi testado em Linux ARM com um cabo virtual e um cliente DHCP de verdade. O cabo USB depende de como cada placa liga a porta OTG, e só o teste com cabo mostra se funciona.

---

## Parte 2 — Para quem quer mexer

### Configurar pelo PC/iPad (seção Console)

No ⚙ **Configurações → Console** dá para mudar tudo **sem tocar no console**:

- **Perfil de transmissão**: *Equilibrado* (recomendado), *Fluido (60 fps)* (jogos 3D e de ação; usa mais CPU do console e Wi‑Fi), *Latência mínima*, *Economia* (jogos pesados, poupa bateria) e *Qualidade máxima*.
- **Iniciar o ScreenBridge junto com o console**.
- **Tema do console**: muda o tema do menu do console (e o padrão dos outros aparelhos).
- **Configuração avançada**: editor do arquivo de configuração completo. **Salvar e reiniciar** valida o arquivo, guarda uma cópia (`screenbridge.conf.bak`) e reinicia o servidor em ~2 s.

![Seção Console nas configurações](docs/img/pc-settings-console.png)
![Editor da configuração avançada](docs/img/pc-settings-avancado.png)

As mudanças de imagem (perfil, qualidade, FPS) valem na hora. As de servidor reiniciam o ScreenBridge sozinhas.

### O arquivo de configuração

| Sistema | Pasta de instalação | Arquivo |
|---|---|---|
| Arch‑R, ROCKNIX, AmberELEC | `/storage/screenbridge` | `/storage/screenbridge/config/screenbridge.conf` |
| dArkOS, ArkOS | `/opt/screenbridge` | `/opt/screenbridge/config/screenbridge.conf` |

O arquivo é comentado (formato INI). As opções mais úteis:

| Seção / chave | Padrão | Para que serve |
|---|---|---|
| `[server] port` | `8090` | porta do endereço |
| `[server] name` | `R36S` | nome que aparece no PC |
| `[server] token` | vazio | senha de acesso (`?token=...`): use em Wi‑Fi compartilhado |
| `[stream] fps` / `quality` / `scale` | `30` / `80` / `1.0` | fluidez, qualidade JPEG, resolução enviada |
| `[stream] max_inflight` | `2` | `1` = menor atraso; `3` = mais fluido em Wi‑Fi ruim |
| `[capture] backend` | `auto` | `drm` (padrão), `fbdev` ou `synthetic` (teste) |
| `[input] devices` | `touch,absmouse` | dispositivos virtuais criados |
| `[network] wifi_powersave_off` | `true` | desliga a economia de energia do Wi‑Fi enquanto alguém assiste (menos atraso); volta ao normal depois |
| `[system] nice` | `10` | prioridade menor que a do jogo (não tire FPS do jogo) |
| `[ui] theme` / `appearance` | `ametista` / `dark` | tema do menu do console e padrão do PC/iPad |

Uma atualização do ScreenBridge **nunca sobrescreve** o seu `screenbridge.conf`. O modelo original fica em `screenbridge.conf.default`.

### Acesso por SSH

Ative o SSH no console:

- **Arch‑R:** Configurações → Rede → SSH.
- **ArkOS/dArkOS:** Options → Enable Remote Services.
- **ROCKNIX/AmberELEC:** nas configurações de rede.

| Sistema | Usuário / senha padrão |
|---|---|
| Arch‑R | `root` / `archr` |
| ROCKNIX | `root` / `rocknix` |
| AmberELEC | `root` / `amberelec` |
| dArkOS, ArkOS | `ark` / `ark` |

No console (troque a pasta conforme a tabela acima):

```bash
cd /storage/screenbridge/server
python3 -m screenbridge.ctl status            # estado, endereço, perfil
python3 -m screenbridge.ctl start             # liga / stop desliga / restart
python3 -m screenbridge.ctl preset latencia   # equilibrado | latencia | economia | qualidade
python3 -m screenbridge.ctl autostart on      # liga junto com o console
python3 -m screenbridge.ctl theme safira light   # grafite|rubi|ametista|safira|esmeralda, dark|light
python3 -m screenbridge.ctl set stream.fps 25    # qualquer chave do arquivo: seção.chave valor
python3 -m screenbridge --diagnose            # teste completo de captura, codificação e controle
```

### Instalar pela rede (sem tirar o cartão)

Com o SSH ativo, no PC, dentro da pasta do projeto:

```bash
python3 scripts/deploy_from_pc.py 192.168.1.50                # Arch-R / ROCKNIX / AmberELEC
python3 scripts/deploy_from_pc.py 192.168.1.50 --user ark     # ArkOS / dArkOS
```

No Windows dá para usar `scripts\deploy.bat 192.168.1.50`. A senha é a da tabela de SSH. Ele copia, instala e cria a entrada **Ports › ScreenBridge**.

Para instalar direto no console (código-fonte):

```bash
bash scripts/install.sh            # pergunta cada passo
bash scripts/install.sh --yes      # aceita os padrões
bash scripts/uninstall.sh          # remove o ScreenBridge e as entradas de menu que ele criou
```

### Rodar o app do PC pelo código

```bash
python3 client/desktop/screenbridge_desktop.py                         # procura o console e abre a janela
python3 client/desktop/screenbridge_desktop.py --host 192.168.1.50:8090
python3 tools/build_exe.py                                             # gera dist/ScreenBridge(.exe) com PyInstaller
```

O menu do console também roda no computador para testes: `python3 -m screenbridge.console_ui --window` (dentro de `server/`).

---

## Problemas comuns

| Problema | O que fazer |
|---|---|
| Menu do console mostra "Sem rede Wi‑Fi" | Conecte o adaptador Wi‑Fi USB, ligue o Wi‑Fi nas configurações de rede do sistema e conecte na rede de casa. Depois abra o ScreenBridge de novo. |
| O PC/iPad não abre o endereço | Os dois estão na **mesma rede Wi‑Fi**? Redes "convidado" costumam bloquear aparelhos entre si. Confira o endereço no menu do console. |
| iPhone/iPad: "o servidor parou de responder" | Olhe a tela **QR code e endereço** do console: se diz "Nenhum aparelho chegou ainda", o roteador está bloqueando. Use a **Rede do console** (menu → Conexão), que não passa pelo roteador. Se o iPad aparece lá, tente o endereço sem `:8090`. |
| Rede do console: aparece INDISPONÍVEL | O adaptador Wi‑Fi do console não cria redes (modo AP). Use outro adaptador, a ponte pelo PC ou o cabo. |
| Rede do console: o iPad entrou, mas a página não abre | Abra **http://10.66.0.1:8090** digitando. Se o iPad avisar "sem internet", é normal: escolha continuar na rede. |
| Jogos 3D cortando ou "indo e voltando" | Atualize para a 0.2.4 (a captura copiava às vezes um quadro no meio da troca e mostrava quadros fora de ordem). Em ⚙ › Imagem, deixe **Movimento: Suave**. Para mais quadros, use o perfil **Fluido (60 fps)** (gasta mais CPU do console e Wi‑Fi). |
| Atualização: "o GitHub recusou" ou erro 403 | A 0.2.3 consultava um serviço do GitHub limitado a 60 consultas por hora por rede. Desde a 0.2.4 o console baixa um arquivo que não tem esse limite. Para sair da 0.2.3, copie a 0.2.4 para o cartão uma última vez. |
| O menu diz "Sem conexão" em Atualização | O console precisa estar no Wi‑Fi com internet. Se a data do console estiver errada, o certificado do GitHub não é aceito: ligue o Wi‑Fi para ele acertar a hora e abra o ScreenBridge de novo. |
| O Windows ou o antivírus diz que o `ScreenBridge.exe` não é confiável | O aviso aparece para programas sem certificado de assinatura (que é pago). Desde a 0.2.3 o app vem em pasta, sem compactação, com dados de versão, o que reduz esses alarmes. Clique em **Mais informações › Executar assim mesmo**, ou use o `-pc.zip` com Python, ou só o navegador no endereço do console. |
| Os botões do console pararam de funcionar nos jogos | Era a stylus das versões 0.2.0 e 0.2.1. Atualize para a 0.2.2 e reinicie o console uma vez. |
| Imagem travando com a IA ligada | A IA pesa na placa de vídeo do aparelho. O app volta sozinho para **3D (FSR)** quando percebe; se continuar, use **Pixel art** ou **Nítida**. |
| WebRTC não conecta ("não conectou") | Normal pela ponte do PC e em algumas redes: as imagens continuam pelo WebSocket. Com a **Rede do console** ou no mesmo Wi‑Fi sem isolamento ele costuma conectar. |
| Ao abrir o app do PC aparece "Não foi possível carregar essa extensão… icon" | É uma extensão do seu Edge com defeito (por exemplo o McAfee WebAdvisor), não o ScreenBridge. Desde a 0.2.5 a janela do app abre sem extensões. Se o aviso continuar, remova ou reinstale a extensão em `edge://extensions`. |
| O app do PC não acha o console | Permita o app no **firewall** do Windows (rede privada) ou digite o IP em ⚙ → Console. |
| Imagem travando ou atrasada | O ScreenBridge já desliga a economia de energia do Wi‑Fi enquanto você assiste. Se ainda atrasar: perfil **Latência mínima** (rede boa) ou **Economia** (rede ruim), e deixe o roteador perto. |
| O menu mostra DESLIGADO, mas a imagem continua no PC/iPad | Corrigido na versão 0.2.1 (o console ocupado demorava a responder). Atualize o ScreenBridge. |
| No iPad deitado, a parte de baixo da imagem fica cortada | Corrigido na versão 0.2.1. Atualize e recarregue a página no Safari. |
| O jogo ficou mais lento | Perfil **Economia** (20 FPS, meia resolução). A transmissão para sozinha quando ninguém está assistindo. |
| Tela preta, mas conectado | No console: menu → **Diagnóstico** (imagem abaixo). Se a captura falhar, anote a mensagem e veja `docs/TROUBLESHOOTING.md`. |
| Cabo de rede: o PC/iPad não abre o endereço | Na tela **Conexão**, o selo de Cabo de rede está **INDISPONÍVEL**? O sistema não tem o driver do adaptador; use um com chip Realtek RTL8152/8153. Cabo direto: escolha **Cabo de rede** no menu e espere uns 10 s. |
| Cabo USB: nada acontece no PC/iPad | Use um cabo de **dados** e a porta **OTG**. Se o PC não mostrar uma rede nova em 60 s, o modo se desliga sozinho. Pode ser que a placa do seu console não ligue os fios de dados nessa porta. |
| Os controles do console pararam | Saia e entre no ScreenBridge de novo. Reiniciar o console sempre resolve. |
| Não aparece em Ports | Reinicie o console ou atualize a lista de jogos. Confira se os dois itens estão dentro de `ports`. |

![Tela de diagnóstico no console](docs/img/console-diag.png)

Mais detalhes técnicos: [README.md](README.md), [docs/](docs/).
