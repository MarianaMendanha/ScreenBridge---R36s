# Servidor de amigos do ScreenBridge (Cloudflare, grátis)

Um servidor pequeno que apresenta um console ao outro, para os amigos não precisarem estar no mesmo Tailscale.

- **O que ele guarda:**
  - apelido e código de 6 letras de cada console;
  - quem é amigo de quem, pedidos e convites;
  - quem está online;
  - códigos de partida rápida (valem uma vez, por 10 min).
- **O que ele faz no jogo:** repassa os botões do P2 entre os dois consoles (mensagens pequenas). A imagem não passa por ele.
- **O que ele nunca vê:**
  - ROMs, nem onde elas estão no cartão. No cabo link vão só o nome do jogo, o sistema e o sha256 da ROM.
  - O token de cada console. Ele guarda só o hash do token.
- **Proteções:**
  - tentativas de código limitadas por console e por IP;
  - só amigos podem chamar para jogar;
  - cada sessão só aceita os dois consoles dela.

Ele roda num **Cloudflare Worker** com um **Durable Object com SQLite**. Os dois cabem no plano grátis, e não precisa de outro banco de dados.

## Publicar (uma vez, no PC)

Precisa do Node.js 18 ou mais novo instalado.

1. Crie a conta grátis em https://dash.cloudflare.com (pode entrar com o GitHub).
2. No PowerShell, entre nesta pasta e instale as dependências:
   ```
   cd cloud\friends-worker
   npm install
   ```
3. Entre na sua conta. O navegador abre para você autorizar:
   ```
   npx wrangler login
   ```
4. Publique:
   ```
   npx wrangler deploy
   ```
   No fim aparece o endereço, algo como `https://screenbridge-friends.SEU-NOME.workers.dev`.
5. Coloque esse endereço no ScreenBridge de **cada console**, no arquivo `config/screenbridge.conf`:
   ```
   [friends]
   hub_url = https://screenbridge-friends.SEU-NOME.workers.dev
   ```
   Depois, reinicie o ScreenBridge.

Na aba **Amigos** do console:
- ao lado do seu apelido aparece o código deste console no servidor;
- **Adicionar amigo** usa esse código;
- **Partida rápida (código)** cria um código para alguém entrar como P2 sem virar amigo (A), ou entra com o código de outra pessoa (Y).

Para atualizar o servidor depois, rode de novo `npx wrangler deploy`. Os dados continuam lá.

## Testar sem conta (no PC)

- `npm test`: as regras do servidor (amigos, convites, partida rápida, limites), com o SQLite do Node.
- `npm run local`: o servidor nesta máquina, em http://127.0.0.1:8787, sem Cloudflare.
- `npx wrangler dev`: o Worker de verdade (o mesmo runtime da Cloudflare), em http://127.0.0.1:8787.
- Testes do console contra ele: na raiz do repositório, rode `python -m unittest tests.test_cloud`. Para usar o wrangler dev, defina antes `SB_HUB_URL=http://127.0.0.1:8787`.

## Custos e limites do plano grátis

O plano grátis tem 100 mil requisições por dia nos Workers. Um console online faz cerca de 1 requisição por minuto (quase 1.500 por dia ligado o dia todo). Os botões de uma partida vão pela conexão aberta e não contam como requisições. Dá para muitos amigos sem pagar nada.

## O que ainda não faz

- **Conexão direta entre os consoles (WebRTC).** Os botões vão sempre pelo servidor. São mensagens pequenas: no console, o repasse usa poucos % de CPU. A latência é a ida e volta até a Cloudflare, normalmente 20–60 ms no Brasil.
