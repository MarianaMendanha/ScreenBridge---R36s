# Solução de problemas

Comece sempre por **menu do console › Diagnóstico** ou, via SSH:

```bash
cd /storage/screenbridge/server    # ou /opt/screenbridge/server
python3 -m screenbridge --diagnose # somente leitura
sh ../scripts/diagnostics.sh       # sistema, dispositivos, rede (somente leitura)
```

| Log | Conteúdo |
|---|---|
| `/tmp/screenbridge-install.log` | instalação feita pelo `ScreenBridge.sh` (pacote no cartão SD) |
| `/tmp/screenbridge-menu.log` | erros do menu do console |
| `/tmp/screenbridge.log` | servidor iniciado pelo menu/ctl sem systemd |
| `journalctl -u screenbridge` / `-u screenbridge-live` | servidor via systemd |

## Instalação e menu

- **Não aparece em Ports**: reinicie o console ou atualize a lista de jogos (menu Start). Confira se `ScreenBridge.sh` e a pasta `ScreenBridge` estão **dentro** de `ports`.
- **"ScreenBridge não está instalado"**: veja `/tmp/screenbridge-install.log`. Causas comuns: `python3` ausente ou < 3.7, ou cartão sem espaço.
- **Aparece uma pasta "ScreenBridge" com scripts na lista de Ports**: a instalação não terminou, então a pasta do pacote não foi apagada. Abra *ScreenBridge* de novo e veja o log.
- **O menu não abre (volta direto ao frontend)**: o menu usa SDL2 (KMSDRM). Veja `/tmp/screenbridge-menu.log`. Mesmo assim, o launcher liga a transmissão (`ctl start`). O endereço fica em `python3 -m screenbridge.ctl status`.
- **Menu de lado**: em painéis nativos em retrato ele gira sozinho. Para forçar: `SB_UI_ROTATE=0|90|180|270`.
- **Menu mostra DESLIGADO, mas a imagem continua no PC/iPad, e Ligar dava "falha"** (até a 0.2.0): o servidor ocupado transmitindo demorava mais que 0,4 s para responder e parecia desligado; **Ligar** então tentava abrir outra cópia. Desde a 0.2.1 o status espera até 2 s e também confere a porta e o serviço.
- **Capa do Ports não aparece**: o frontend só lê o `gamelist.xml` ao iniciar, então reinicie o console. Confira `ports/images/ScreenBridge-image.png` e rode `python3 -m screenbridge.cover` (mostra o que fez em cada pasta). Se você escolheu outra imagem para o ScreenBridge, ela é mantida de propósito.
- **ArkOS/dArkOS**: os scripts de menu rodam como `ark`. O launcher usa `sudo` (sem senha nesses sistemas).

## Não encontra o console

- Mesma rede? Redes de visitantes ou com "isolamento de AP" bloqueiam a descoberta (UDP 47800) e a conexão.
- Digite o IP em ⚙ › Console (`192.168.x.y`; a porta 8090 é acrescentada sozinha).
- O servidor está ligado? Menu do console (LIGADO no canto) ou `ctl status`.
- Firewall do Windows: permita o ScreenBridge/Python em redes privadas.

## Cabo de rede / cabo USB

- Menu → **Conexão** mostra cada opção com o motivo. `ctl connection` mostra o mesmo em JSON, com as interfaces (`links`) e os endereços entregues (`peers`).
- Cabo de rede INDISPONÍVEL: o adaptador foi visto no USB, mas nenhum driver o assumiu (`dmesg | grep -i r815`). Use um com chip Realtek RTL8152/8153.
- Cabo direto sem endereço no PC: confira se o modo é **Cabo de rede** (no Wi‑Fi o console não mexe no cabo) e espere 10 s. `ip -4 addr` deve mostrar `10.44.0.1` no adaptador.
- Cabo USB: o PC precisa mostrar uma rede nova. No console, `cat /sys/class/udc/*/state` mostra `configured` quando o PC aceita. Se ficar em `not attached`, o cabo só carrega ou a porta não tem dados ligados nessa placa. No Windows, se aparecer "RNDIS" sem driver, escolha *Adaptadores de rede › Microsoft › Dispositivo compatível com NDIS remoto*.
- Para voltar ao normal: escolha **Wi‑Fi** ou reinicie o console. O modo USB se desfaz sozinho.

## Tela preta / imagem congelada

- `--diagnose` com um jogo aberto: veja `non-black=` e abra o JPEG salvo em `/tmp`.
- `drm: kernel returned no buffer handle` → precisa rodar como root.
- `modifier 0x… (tiled/AFBC)` → framebuffer comprimido, ainda não suportado. Abra uma issue com a saída do diagnóstico.
- `fbdev` funciona mas fica preto no jogo → esperado em KMS. Use `backend = drm`.
- O menu aparece mas o jogo não → o jogo pode estar num *overlay plane*. Abra uma issue (o diagnóstico lista planes e formatos).
- Congelava depois de mudar a stylus ou outra opção que reinicia o servidor: corrigido na v0.2. Recarregue a página se estiver numa versão antiga.

## Imagem de lado / de cabeça para baixo

**Ajustar imagem** › ↺ ↻ (só a visualização) ou `[capture] rotation`. Se o toque também ficar girado, ajuste `[input] input_rotation`.

## Latência alta ou travadas

- A economia de energia do Wi‑Fi fica desligada enquanto alguém assiste (`[network] wifi_powersave_off = true`, usa `iw`/`iwconfig`; volta ao estado anterior quando ninguém assiste há `idle_release_s` e ao fechar o servidor). Confira com `iw dev wlan0 get power_save` durante a transmissão.
- Wi‑Fi 5 GHz ou USB‑Ethernet; aparelho perto do roteador.
- Perfil **Latência mínima** em rede boa, **Equilibrado** em rede instável.
- **Economia** (20 FPS, 50%) se o console estiver sobrecarregado.
- HUD (⚙ › Desempenho): `enc` alto → console sobrecarregado; `rtt` alto → rede.
- **Movimento cortando ou "indo e voltando"** (0.2.3 e antes): a captura podia copiar o buffer no meio de uma troca de quadro do jogo (o jogo já desenhava o quadro seguinte nele) e o quadro capturado depois parecia mais velho. Desde a 0.2.4:
  - a cópia é refeita se o buffer saiu da tela durante a cópia (HUD: `cópias refeitas`);
  - a captura segue as trocas de quadro do jogo (HUD: `ritmo flip`); `ritmo timer` aparece quando o jogo não troca buffers e o relógio fixo é usado, como antes;
  - o navegador mostra os quadros no ritmo da captura (⚙ › Imagem › Movimento: **Suave**; HUD: `buffer` = atraso extra para cobrir o Wi‑Fi);
  - o Equilibrado manda até 3 quadros antes da confirmação (`max_inflight = 3`), para um soluço do Wi‑Fi não parar o vídeo;
  - perfil **Fluido** = 60 fps (mais CPU e Wi‑Fi).

## O jogo ficou mais lento

- Perfil **Economia**, ou FPS 20–25 / resolução 50%.
- `[system] nice = 15` e `cpu_affinity = 3`.
- Pause a transmissão quando não precisar: sem ninguém assistindo, o custo é zero.
- Antes da 0.2.15, tirar e recolocar o cabo USB deixava conexões antigas penduradas (de IPs antigos do console), e o console seguia transmitindo para elas: um núcleo a 99 %, jogo lento, CPU baixando a frequência por calor. Atualize; o log mostra `client cN (...) dropped: ...` quando uma conexão morta é derrubada. Ajustes em `[server]`: `client_timeout_s`, `ack_timeout_s`, `max_clients`.

## Toque não funciona no jogo

1. O diagnóstico deve listar `ScreenBridge Touchscreen`, `ScreenBridge Pointer` e `ScreenBridge Mouse` (este último é usado pelo modo Mouse absoluto desde a 0.2.1, para jogos que só leem mouse relativo).
2. `/dev/uinput` ausente → `modprobe uinput`.
3. O emulador precisa ler touchscreen (ver [ARCHITECTURE.md](ARCHITECTURE.md#limitações-conhecidas)).
4. Dispositivos criados **depois** que o emulador abriu podem ser ignorados: ligue o ScreenBridge antes do jogo.

## Controles do console pararam nos jogos

- Era a stylus da 0.2.0/0.2.1: com **Stylus (DS)** ligada (inclusive Automático ou depois de Detectar), o controle físico ficava preso e o jogo abria justamente ele. **Atualize para a 0.2.2** (a stylus não prende mais nada) e reinicie o console uma vez para soltar qualquer controle que tenha ficado preso.
- Enquanto não atualiza: menu › **Stylus (DS)** › *Desligado*, ou reinicie o console.

## Stylus do DS

- Desde a 0.2.5 o PC/iPad só envia toque: os modos mouse e stylus pelo analógico saíram do player e do menu do console. Quem tinha a stylus ligada no `screenbridge.conf` (`gamepad_merge = true`) pode deixar: sem eventos de stylus ela não faz nada.

## iPad

- **"O Safari não pôde abrir a página porque o servidor parou de responder"**: até a 0.2.1 o Safari do iPhone/iPad tentava `https://` primeiro e o servidor segurava essa tentativa por 10 s. Desde a 0.2.2 ela é recusada na hora e o Safari usa `http://`. Se continuar:
  - digite o endereço com `http://` na frente, exatamente como aparece no menu;
  - o iPhone/iPad precisa estar no **mesmo Wi‑Fi** do console (não na rede de convidados, e com os dados móveis não funciona);
  - muitos roteadores têm **isolamento de clientes / isolamento de AP** (às vezes só entre a rede 2,4 GHz e a 5 GHz): o PC no cabo funciona e os aparelhos no Wi‑Fi não. Desative isso no roteador, ou ligue o iPhone/iPad na mesma banda do console;
  - VPN ligada no iPhone/iPad também bloqueia a rede local: desligue;
  - a tela **QR code e endereço** do console (e o Diagnóstico) mostra o **último aparelho que chegou** e como: `tentou https`, `abriu a página` ou `conectou`. "Nenhum aparelho chegou ao console" = bloqueio na rede/roteador; o iPad aparece mas não abre = problema no navegador (feche as abas e tente `http://IP/`, sem a porta);
  - o servidor também responde na **porta 80** (`[server] extra_port = 80`; só como root no Linux): `http://IP/`. Se o **gerenciador de arquivos do Arch‑R** estiver ligado, a porta 80 fica com ele e o ScreenBridge usa só a 8090;
  - **Rede do console** (menu › Conexão): o console vira ponto de acesso Wi‑Fi (`ScreenBridge-XXXX`, endereço `10.66.0.1`) e o iPad entra nele, sem passar pelo roteador. É o que resolve o isolamento de clientes. No Arch‑R usa o modo AP do iwd (`iwctl ap … start-profile`, perfil em `/var/lib/iwd/ap/`, o mesmo do netplay do sistema); no ArkOS, uma conexão AP do NetworkManager (`ScreenBridge-Rede`, apagada ao desligar) mais o DHCP do ScreenBridge. Precisa de adaptador com modo AP (`iwctl adapter phy0 show` › SupportedModes tem `ap`). Ao desligar (Wi‑Fi no menu, 5 min sem ninguém, sair do ScreenBridge ou reiniciar) o console volta à rede de casa (`wifictl connect` no Arch‑R);
  - **ponte pelo PC**: no app do PC, ⚙ › Console › *Abrir no iPad/celular por este PC*. O PC repassa uma porta (47802) para o console. Funciona quando o roteador isola só os aparelhos do Wi‑Fi entre si e o PC está no cabo (ou numa rede que não é isolada). O Windows pode pedir permissão de firewall: permita em Rede privada;
  - iPad com USB‑C: modo **Cabo USB** (rede USB CDC‑ECM, experimental).
- Abra como `http://IP:8090/` (não `https`).
- Imagem cortada embaixo com o iPad deitado: corrigido na 0.2.1 (a imagem agora se reajusta quando a área muda de tamanho). Recarregue a página.
- Tela cheia: *Adicionar à Tela de Início* e abrir pelo ícone.
- A página não rola nem dá zoom. Se o Safari ainda mostrar a barra ou sair da tela cheia com um gesto de cima para baixo, use o app da Tela de Início, que não tem esses gestos.
- O iPad girou sozinho: ative o Bloqueio de Rotação na Central de Controle. Uma página web não consegue travar a orientação no iPad.
- Imagem pequena com o iPad em pé: **Ajustar imagem** e pinça (o ajuste em pé fica separado do deitado).

## Tema

- A página não segue o tema do console → você escolheu um tema neste aparelho. Use ⚙ › Aparência › *Usar o tema escolhido no console*.
- Valor inválido em `[ui]` → o menu usa Ametista · Escuro, e `ctl theme`/API recusam o valor.
