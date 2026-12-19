# Teste com dois consoles (versão 0.2.39)

Roteiro para quando o segundo R36S chegar. Quase tudo abaixo só foi testado com **um** console real e um segundo simulado; as notas de cada versão dizem "nunca testado com dois consoles de verdade" para os itens 1 a 7.

- **Console A** = o que você já tem. **Console B** = o novo.
- Em cada item, preencha a tabela: ✅ funcionou, ❌ não funcionou, e o **sintoma** (o texto exato da tela, quanto tempo esperou, em qual console).
- Navegação do menu: L1/R1 trocam de aba (Início, Conexão, Imagem, Sistema, Amigos).

## 0. Preparar os dois consoles (uma vez)

1. Instale a **0.2.39** no B (menu **Atualização** ou a pasta `ports` do cartão) e confira que o A também está na 0.2.39 (Sistema › Diagnóstico mostra a versão).
2. Dê **apelidos diferentes** aos dois (Amigos › "Você: …" › A).
3. **Servidor de amigos:** o endereço vem vazio. Em cada console, em `config/screenbridge.conf`:
   ```
   [friends]
   hub_url = https://<endereço do Worker>
   ```
   O menu lê o arquivo ao abrir (Início › Sair e abra de novo). O servidor do ScreenBridge (que manda o "jogando X") só lê ao iniciar: desligue e ligue a Transmissão, ou por SSH `systemctl restart screenbridge`. **Não** é preciso reiniciar o console.
4. **Tailscale** com login nos dois (Início › QR code e endereço › página "Sala online"), na mesma conta ou compartilhados, para os itens 4 a 6 e 8.
5. **Mesma ROM** nos dois para os itens 4 e 5: copie o **mesmo arquivo** (o console compara o sha256). Separe também uma ROM de versão diferente (ex.: outra região) para o teste do item 5.
6. Celular com Telegram (item 2) e um celular/PC **fora da sua rede** (dados móveis) para o item 8.

### Onde ver os logs

- **No console:** Sistema › Diagnóstico › A. Mostra as verificações e a caixa "Últimos registros do ScreenBridge" (Cima/Baixo rolam). Não há botão de exportar: **tire foto da tela** quando algo falhar.
- **Por SSH** (mais completo), em cada console:
  - `journalctl -u screenbridge -n 200 --no-pager` (servidor; o Diagnóstico mostra só este)
  - `journalctl -u screenbridge-live -n 200 --no-pager` (servidor quando a Transmissão foi ligada sem "Iniciar com o console"; o Diagnóstico **não** lê esta)
  - `/tmp/screenbridge-menu.log` (menu), `/tmp/screenbridge.log`
  - `~/.local/share/screenbridge/tailscale/tailscaled.log` (Tailscale)
  - Estado dos amigos: `config/friends.json` e `config/cloud.json`
- **Na página web do console:** cinco toques no logo ou `?diag=1` no endereço.
- Anote a **hora** de cada falha: fica fácil achar a linha no log.

---

## 1. Adicionar amigo

**a) Pela rede local** (0.2.34)
- Preparar: A e B na mesma Wi-Fi, menu do ScreenBridge **aberto nos dois** (só responde com o menu aberto). Com `hub_url` preenchido, o console só aparece depois de conhecer o próprio código do servidor: abra a aba Amigos e espere uns segundos.
- A: Amigos › Adicionar amigo › A. Deve aparecer "Procurando consoles por perto…" e depois o B na lista. Escolha o B › A (Pedir amizade). Y procura de novo.
- A deve mostrar "Pedido enviado para <B>. Falta aceitar lá, em Amigos".
- B: aviso "<A> quer ser seu amigo: veja em Amigos", com som. Amigos › linha "<A> quer ser seu amigo" › A.
- Deve aparecer no B "<A> agora é seu amigo" e no A "<B> aceitou seu pedido de amizade".

**b) Pelo código de 6 letras** (servidor: 0.2.24)
- Antes, **remova a amizade** do item a) nos dois (A no amigo › Y duas vezes).
- B: Amigos › "Você: …" mostra o código à direita. Anote.
- A: Amigos › Adicionar amigo › última linha "Digitar código" › Esquerda/Direita escolhem a letra, A adiciona, Y apaga, "pronto" envia.
- Mesmos avisos do item a). Tente também um código errado: deve dizer que não achou (o servidor responde 404).

| Teste | ✅/❌ | Sintoma |
|---|---|---|
| B aparece na lista "por perto" do A | | |
| Pedido pela rede local chega e é aceito | | |
| Pedido pelo código chega no B (até ~15 s) | | |
| A recebe "aceitou seu pedido" | | |
| Código errado mostra erro claro | | |

## 2. Convites

Preparar: A e B amigos pelo código (item 1b), `hub_url` nos dois.

**a) Pelo console**
- A: Início › Jogos multiplayer › um jogo de 2+ jogadores › A › **Chamar amigos** › marque o B com A › Y. O lobby abre; a vaga do B mostra "convidado…".
- B (em qualquer tela do menu): desce uma faixa com "<A> chamou para jogar <jogo>", "A entrar" / "B agora não", por 12 s, com som. Teste os dois botões em rodadas separadas.
- B também deve ver o convite em Amigos e em Início › Entrar numa partida › Convites recebidos.
- Recusar: no A a vaga volta a ficar livre com "<B> recusou".
- Fechar o lobby no A (B) com o convite pendente: no B o convite deve sumir; aceitar um convite velho diz "Esse convite já acabou…".

**b) Pela página do console**
- Abra a página do **dono** do B no celular/PC (Início › QR code e endereço). **Mantenha o menu do B aberto** (o aceite da página é entregue ao menu, que precisa estar aberto e responder em até 60 s).
- A chama o B. Na página deve aparecer um cartão no canto de baixo: "<A> chamou para jogar <jogo>". Clique › "Aceitar". Deve aparecer "Aceito: o console está abrindo o convite de <A>" e o B abre o convite.
- Repita com "Agora não". Atenção: para convite que veio **pelo servidor**, o "Agora não" da página pode não avisar o A (pelo código, só avisa pelo Tailscale). Anote o que o A mostra.

**c) Pelo Telegram** (0.2.26 / 0.2.28)
- B: Amigos › "Você: …" › A › A › "Avisos no Telegram" › A. Leia o QR com o celular e toque "Ativar avisos" no Telegram. O B deve mostrar "Pronto: convites e pedidos vão chegar no seu Telegram". (Se a linha não aparece, o bot não está configurado no servidor.)
- Com o menu do B fechado ou em outra tela, A chama o B. O Telegram deve receber "🎮 <A> quer jogar <jogo> com você no ScreenBridge." com "Aceitar" e "Agora não".
- "Aceitar" **não** entra no jogo sozinho: no A a vaga vira "aceitou, abrindo…", e o B ainda precisa abrir o ScreenBridge e aceitar o convite lá.
- Repita com "Agora não": o A deve ver a recusa.

| Teste | ✅/❌ | Sintoma |
|---|---|---|
| Faixa do convite aparece no B | | |
| "A entrar" leva ao jogo/controle | | |
| "B agora não" libera a vaga no A | | |
| Fechar o lobby cancela o convite no B | | |
| Cartão na página do B aparece | | |
| Aceitar pela página abre no B | | |
| "Agora não" pela página avisa o A | | |
| Telegram recebe o convite | | |
| Aceitar no Telegram muda o lobby do A | | |
| Agora não no Telegram avisa o A | | |

## 3. P2, P3 e P4 pelo servidor (0.2.24 / 0.2.25)

- Preparar: amigos **só pelo código** (desligue o Tailscale do B, ou use redes diferentes, para garantir que passa pelo servidor). Um jogo de 2 a 4 jogadores (ex.: Contra, o único com P2 confirmado).
- A: jogo › A › Chamar amigos › B › Y. No lobby, quando o B aceitar, a vaga dele preenche. "A Começar com 2" abre o jogo no A.
- B: aceita › tela **"Controle do P2"**: "Conectando ao console de <A>…", "Seus botões vão para o jogo de <A>." e "A tela do jogo fica no console dele." (pelo servidor vão só os botões). Segurar SELECT sai: "Você saiu do jogo de <A>".
- A: aviso "<B> entrou como P2. Abra o jogo neste console." (o texto diz P2 mesmo para P3/P4).
- Teste os botões do B no jogo do A (direcionais, A, B, Start).
- **P3/P4:** com só dois consoles, use o celular como terceiro jogador pela Sala (item 8) ou peça a um amigo de fora. Com P2–P4 ocupados, o próximo deve ver "Não deu para entrar: Sala cheia…".
- **Partida rápida por código:** A: jogo › A › "Alguém do seu lado" mostra um código. B: Início › Entrar numa partida › Digitar código. Vale 10 min e uma vez só.

| Teste | ✅/❌ | Sintoma |
|---|---|---|
| B entra como P2 pelo servidor | | |
| Botões do B mexem o P2 no A (atraso?) | | |
| Segurar SELECT sai sem travar o A | | |
| Terceiro jogador vira P3 | | |
| "Sala cheia" com P2–P4 ocupados | | |
| Partida rápida por código | | |

## 4. Netplay com a mesma ROM (0.2.27) — a tela do convidado nunca foi testada

- Preparar: **o mesmo arquivo** de ROM nos dois, de um sistema com cabo link (GB, GBC, GBA, Game Gear, NGP, WonderSwan, NDS, PSP, Lynx, Pokémon Mini): o netplay só sai pelo "Cabo link com amigo". Amigos **diretos** (Tailscale ou mesma rede): pelo servidor só aparece "Mesmo jogo: abra X aqui. Pela rede, só com amigos do Tailscale.".
- A: Jogos multiplayer › X (filtro) "Outro console" › jogo › A › **Cabo link com amigo** › B › A. Lobby abre com o B "convidado…".
- B: aceita. Em Amigos deve aparecer "<A>: cabo link em <jogo>" com "conferindo…" e depois **"mesmo jogo"**.
- **Tela do convidado (B)**, a que nunca foi vista: nome do jogo grande, "Esperando <A> começar…", "Vocês têm a mesma cópia: cada um joga no próprio console." e "O jogo abre sozinho quando o lobby dele começar."
- A: a vaga do B vira "pronto pela rede". "A Começar com 2". O RetroArch abre nos **dois** (porta 55435).
- B (B) na espera desiste e avisa o A. Sem o A começar em 10 min: "<A> não começou o jogo a tempo".

| Teste | ✅/❌ | Sintoma |
|---|---|---|
| B mostra "mesmo jogo" | | |
| Tela de espera do B como descrito | | |
| Jogo abre sozinho no B quando o A começa | | |
| Os dois jogam juntos (atraso, desync?) | | |
| Ao sair do jogo, os dois voltam ao menu | | |
| B desistir avisa o A | | |

## 5. Cabo link no GB/GBA (0.2.23 / 0.2.34)

- Mesmo caminho do item 4, com um Pokémon de GB/GBA: troca ou batalha pelo cabo dentro do jogo.
- **ROM diferente:** troque a ROM do B pela de outra versão. B deve mostrar "versão diferente" e a tela "Vocês precisam ter a mesma cópia do jogo" com "<A> usa:" e "Você tem:". **ROM ausente:** "você não tem" / "Você não tem esse jogo neste console.".
- Amigo só pelo servidor: o A deve dizer "Chamei <B> para cabo link em <jogo>" e **não** abrir lobby (o convite de cabo link não vai ao Telegram).

| Teste | ✅/❌ | Sintoma |
|---|---|---|
| Troca/batalha GB pelo cabo | | |
| Troca/batalha GBA pelo cabo | | |
| "versão diferente" com outra ROM | | |
| "você não tem" sem a ROM | | |

## 6. Ver o jogo do amigo pelo Tailscale (0.2.29)

- Preparar: A e B no mesmo Tailscale, amigos **diretos**. Teste também em redes diferentes (B no 4G do celular) para ter certeza de que é o Tailscale.
- A: chama o B para um jogo de 2+ jogadores (item 2a).
- B: A entrar › "Controle do P2" › "A imagem do jogo dele aparece aqui em instantes." e depois **a imagem do jogo do A** na tela do B. O som fica só no A. SELECT segurado sai.

| Teste | ✅/❌ | Sintoma |
|---|---|---|
| Imagem do A aparece no B (quanto demora?) | | |
| Imagem fluida / atraso dos botões | | |
| Funciona em redes diferentes | | |

## 7. "Jogando X" (0.2.27 / lista 0.2.34)

- Preparar: amigos pelo código. No **A**: Amigos › "Você: …" › A › A › **"Mostrar o que estou jogando"** = Sim (vem desligado; na primeira vez o console pergunta).
- A: abra um jogo (pelo ScreenBridge ou pelo EmulationStation). O servidor do ScreenBridge precisa estar rodando no A (Transmissão ligada ou "Iniciar com o console") e o console já registrado no servidor (abriu a aba Amigos pelo menos uma vez).
- B: Amigos aberto. Em até **~70 s** (o A avisa a cada 60 s; o B olha a cada 5 s na aba Amigos) deve aparecer "jogando <jogo> (<SISTEMA>)" na lista e no perfil do A, e o A no topo da lista.
- A: feche o jogo. Em até ~70 s o B volta a mostrar só "online".
- A: desligue "Mostrar o que estou jogando" e abra um jogo: o B **não** deve ver o nome.
- Se não aparecer: no A, `journalctl -u screenbridge` (ou `-live`) perto da hora; confira `show_game` em `config/friends.json` e que `config/cloud.json` tem `token`.

| Teste | ✅/❌ | Sintoma |
|---|---|---|
| B vê "jogando X" (tempo até aparecer) | | |
| Some ao fechar o jogo | | |
| Desligado: B não vê o jogo | | |
| Jogo aberto pelo EmulationStation também aparece | | |

## 8. Sala online com convidado de fora (0.2.38 / 0.2.39)

- Preparar: Tailscale com login no A e o **Funnel** liberado na conta (se faltar, o console mostra o QR "Libere o Funnel na sua conta"). Celular em **dados móveis** (fora da Wi-Fi).
- A: jogo › A › **Sala por link**, ou Início › QR code e endereço › página "Sala online" › A. Deve mostrar "LIGADA", o **QR do convite**, "PIN nnnn" e o link com `#sala=…`.
- Celular: leia o QR (ou abra o link inteiro). Página "Entrar na sala de <A>": apelido + PIN › entra e joga como P2 pelo navegador.
- Teste PIN errado ("PIN errado. N tentativa(s)…") e um link velho sem `#sala=` (deve explicar que é preciso o link novo).
- Feche o jogo no A: a Sala desliga sozinha depois do tempo escolhido (Y troca) e mostra "PIN novo".
- Com o B: abra o link no navegador do PC/celular de outra pessoa para ter um 2º convidado (máximo 3).

| Teste | ✅/❌ | Sintoma |
|---|---|---|
| Sala liga e mostra QR + PIN | | |
| Convidado de fora entra pelo QR | | |
| Convidado controla o P2 (atraso?) | | |
| PIN errado é recusado | | |
| Link velho explica o que fazer | | |
| Sala desliga sozinha e troca o PIN | | |

---

## Ao terminar

Junte as tabelas preenchidas, as fotos do Diagnóstico e os trechos de log (com a hora) e abra uma issue por item ❌.
