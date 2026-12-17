# Página de admin do servidor de amigos

Worker separado (`screenbridge-admin`), para o Cloudflare Access proteger ele inteiro sem
tocar no `screenbridge-friends`, que os consoles usam. Ele fala com o hub pelo Durable Object
(`script_name = "screenbridge-friends"`); o Worker público nunca repassa `/admin`.

O que a página faz: consoles cadastrados e quantos estão online, amizades, convites e sessões
abertas, quantos ligaram o Telegram; bloquear e desbloquear um console (pela lista ou pelo
código de 6 letras); mudar os limites de tentativas sem publicar de novo; pausa de emergência
(os consoles recebem "servidor em pausa"; nada é apagado). Não mostra tokens nem o que
cada pessoa está jogando.

## Ligar (no painel da Cloudflare, com o seu login)

1. Workers & Pages › `screenbridge-admin` › Settings › Domains & Routes › na linha
   `workers.dev`, **Enable Cloudflare Access**. Se pedir para criar o Zero Trust, escolha um
   nome de equipe (vira `<nome>.cloudflareaccess.com`) e o plano Free. Se pedir cartão, pare
   aí: é você quem decide.
2. Em Zero Trust › Access › Applications, abra a aplicação criada para o `screenbridge-admin`:
   - Policies: deixe só o seu e-mail (Include › Emails).
   - Overview: copie o **Application Audience (AUD) Tag**.
3. Os três valores entram como segredos do Worker (não vão para o GitHub):

```
cd cloud/friends-worker/admin
npx wrangler secret put ACCESS_TEAM     # só o nome da equipe, sem .cloudflareaccess.com
npx wrangler secret put ACCESS_AUD      # o AUD Tag
npx wrangler secret put ADMIN_EMAIL     # o e-mail do seu login
```

4. Abra https://screenbridge-admin.screenbridge-friends.workers.dev: o Access pede o login;
   depois aparece a página. Sem os três segredos, a resposta é 503; com outro login, 403.

Publicar de novo: `npx wrangler deploy` nesta pasta (o `screenbridge-friends` antes, se o hub mudou).
