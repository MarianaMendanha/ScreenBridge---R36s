# Solução de problemas

Comece sempre por: `sh /storage/screenbridge/scripts/diagnostics.sh` (somente leitura).

## Não encontra o console

- PC e console na mesma rede? Redes de visitantes/"isolamento de AP" bloqueiam tanto a descoberta (UDP 47800) quanto a conexão.
- Digite o IP manualmente em ⚙ › Console (`192.168.x.y:8090`).
- O servidor está rodando? `cat /tmp/screenbridge.log` ou `systemctl status screenbridge`.
- Firewall do Windows: permita Python em redes privadas (a descoberta recebe respostas UDP).

## Tela preta / imagem congelada

- `diagnostics.sh` com um jogo aberto: veja `non-black=` e abra o JPEG salvo em `/tmp`.
- `drm: kernel returned no buffer handle` → rode como root.
- `modifier 0x… (tiled/AFBC)` → o framebuffer é comprimido; não suportado ainda (abra uma issue com a saída do diagnóstico).
- `fbdev` funciona mas fica preto no jogo → esperado em KMS; use `backend = drm`.
- Imagem do menu aparece, mas o jogo não → o jogo pode estar num *overlay plane*. Abra uma issue com o diagnóstico (mostra planes e formatos).

## Imagem de lado / de cabeça para baixo

Ajuste a rotação no cliente (⚙ › Rotação) ou `rotation` no servidor. Se o toque também ficar girado, ajuste `input_rotation`.

## Latência alta ou travadas

- Prefira Wi-Fi 5 GHz ou adaptador USB-Ethernet; deixe o PC/iPad perto do roteador.
- ⚙ › Prioridade › *Latência mínima* em rede boa; *Equilíbrio* em rede instável.
- Diminua resolução (50%) ou qualidade (50–60).
- Veja o HUD: `enc` alto → console sobrecarregado (reduza FPS/resolução); `rtt` alto → rede.

## O jogo ficou mais lento

- Reduza FPS (20–25) ou resolução (50%).
- `nice = 15` e `cpu_affinity = 3` no `[system]`.
- Pare a transmissão (■) quando não precisar: com ninguém assistindo, o custo é zero.

## Toque não funciona no jogo

1. `diagnostics.sh` deve listar `ScreenBridge Touchscreen`, `ScreenBridge Pointer`.
2. `/dev/uinput` ausente → `modprobe uinput`.
3. O emulador precisa ler touchscreen/mouse (ver matriz em [ARCHITECTURE.md](ARCHITECTURE.md#limitações-conhecidas)). Teste os modos Toque, Mouse absoluto e Cursor L3.
4. Dispositivos virtuais criados *depois* que o emulador abriu podem ser ignorados: inicie o ScreenBridge antes do jogo.

## Cursor L3 (gamepad merge)

- `gamepad merge unavailable: no gamepad with the configured stick axes` → confira os eixos no diagnóstico (`abs=0x0,0x1,0x3,0x4` = X, Y, RX, RY) e ajuste `stick_axes`/`gamepad_device`.
- Controles físicos pararam no jogo aberto → o jogo foi aberto antes do merge. Feche e abra o jogo de novo.
- Se algo der errado, pare o ScreenBridge: o kernel libera o gamepad físico na hora. Feche e reabra o jogo.
- Cursor lento/rápido demais → `stick_gain` (servidor) e sensibilidade (cliente).

## iPad

- A página precisa ser aberta como `http://IP:8090/` (não `https`).
- Tela cheia: Adicionar à Tela de Início.
- Zoom/rolagem acidentais são bloqueados sobre a imagem; se acontecer fora dela, recarregue.
