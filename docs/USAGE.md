# Uso

## Ligar e desligar

- Pelo console: **Ports › ScreenBridge** (alterna liga/desliga).
- Por SSH: `sh /storage/screenbridge/scripts/start.sh` · `stop.sh` · `start.sh -f` (primeiro plano, com log).
- Como serviço (se instalado com `--service`): `systemctl start|stop|status screenbridge`.

Ligado e sem ninguém assistindo, o servidor fica dormindo (sem captura).

## Interface (PC e iPad)

Barra superior: estado da conexão, nome do console e backend de captura, **FPS exibido**, **latência estimada**, seletor rápido do modo de interação, ▶/■, ⚙ e tela cheia.

Atalhos no PC: **F** tela cheia · **S** configurações · **Esc** solta o mouse capturado.

### Configurações (⚙)

| Opção | Efeito | Dica |
|---|---|---|
| Qualidade | Qualidade JPEG 20–95 | 60–75 é um bom equilíbrio |
| FPS máximo | Limite de captura | 30 cobre quase todo jogo; 60 custa ~2× CPU |
| Resolução enviada | Nativa, 75% (precisa Pillow), 50% | 50% reduz CPU e banda no console |
| Prioridade | 1 quadro em trânsito (latência mínima), 2 (Wi-Fi), 3 (fluidez) | Cabo/5 GHz: latência mínima |
| Rotação | Gira só a visualização | Use se o painel for nativo em retrato |
| Pixels nítidos | Desliga suavização | Visual retrô em telas grandes |
| Modo de interação | Toque, mouse absoluto, mouse relativo, cursor L3 (analógico) | ver abaixo |
| Sensibilidade | Ganho dos modos relativos | |
| Mostrar métricas | HUD sobre a imagem | |

Qualidade/FPS/resolução são do servidor (valem para todos os clientes conectados). Rotação, modo e sensibilidade são do cliente.

## Interação

| Modo | PC | iPad | No console |
|---|---|---|---|
| **Toque** | clicar/arrastar = tocar/arrastar | tocar/arrastar | touchscreen virtual |
| **Mouse absoluto** | o ponteiro segue o mouse; clique = botão | tocar = clicar no ponto | mouse absoluto virtual |
| **Mouse relativo** | clique na imagem para capturar o mouse (Esc solta) | arrastar move; toque rápido = clique | mouse relativo virtual |
| **Cursor L3 (analógico)** | mover o mouse move o cursor; botão = R3 (stylus) | arrastar move; toque rápido = R3 | analógico do clone do gamepad |

Os controles físicos do R36S continuam valendo durante todo o tempo.

### DraStic (padrão para Nintendo DS no Arch-R)

No Arch-R o DraStic move a stylus com o **analógico direito** e toca com **R3** (o L3 abre o menu). Para controlar isso pelo PC/iPad:

1. Edite `/storage/screenbridge/config/screenbridge.conf`:
   ```ini
   [input]
   gamepad_merge = true
   stick_axes = ABS_RX,ABS_RY
   stylus_button = BTN_THUMBR
   ```
   Se no seu sistema o cursor for o analógico esquerdo/L3, use `ABS_X,ABS_Y` e `BTN_THUMBL`.
2. Inicie o ScreenBridge **antes** de abrir o jogo.
3. No cliente escolha **Cursor L3 (analógico)**. Ajuste `stick_gain` (servidor) ou a sensibilidade (cliente).

É um modo experimental: veja as observações em [ARCHITECTURE.md](ARCHITECTURE.md#gamepad-merge-cursor-da-stylus-por-analógico). Também vale testar os modos **Toque** e **Mouse absoluto** no DraStic — se ele aceitar, são mais precisos (posição absoluta).

### RetroArch (melonDS / DeSmuME)

Use `input_driver = udev` e, nas opções do núcleo, ponteiro do tipo *touch* ou *mouse*. Escolha o modo **Toque** (ou **Mouse absoluto**) no cliente.

## Configuração do servidor

Arquivo: `/storage/screenbridge/config/screenbridge.conf` (comentado). Principais chaves:

- `[server] port`, `name`, `token` (com token, abra `http://IP:8090/?token=SEGREDO`; o app do PC aceita `ScreenBridge.bat --token SEGREDO`).
- `[capture] backend` (`auto|drm|fbdev`), `rotation`, `skip_unchanged`.
- `[stream] fps`, `quality`, `scale`, `max_inflight`, `encoder`.
- `[input] devices`, `display_size`, `gamepad_merge`, `stick_axes`, `stylus_button`, `stick_gain`, `input_rotation`.
- `[system] nice`, `cpu_affinity` (ex.: `3`), `discovery`.

Linha de comando (sobrepõe o arquivo): `python3 -m screenbridge --port 8090 --capture drm --fps 30 --quality 70 --scale 0.5 --input uinput -v`.

## App do PC — opções

```bash
python client/desktop/screenbridge_desktop.py --host 192.168.1.50:8090 --token SEGREDO
python client/desktop/screenbridge_desktop.py --discover   # lista consoles e sai
```

## Métricas

| Métrica | Significado |
|---|---|
| Latência estimada | captura no console → desenhado na sua tela (≈ e2e − RTT/2). Não inclui o atraso do monitor. |
| RTT | ida e volta de rede |
| Captura / Codificação | tempo no console por quadro |
| CPU do ScreenBridge | % de **um** núcleo (100 = um núcleo inteiro) |
| CPU total do console | uso total dos 4 núcleos (jogo incluso) |
| Quadros iguais ignorados | quadros não reenviados por não mudarem |
