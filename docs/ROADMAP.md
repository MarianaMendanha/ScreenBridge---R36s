# Roadmap

## V0 — Primeiro protótipo · *implementado, validação no hardware pendente*

- [x] Captura DRM/KMS + fallback fbdev + fonte sintética
- [x] JPEG libjpeg-turbo (ctypes) / Pillow, escala 50% sem dependências, pulo de quadros iguais
- [x] HTTP + WebSocket com controle de fluxo por ack
- [x] Interface web (iPad/PC) com ajustes, rotação, métricas
- [x] App do PC com descoberta automática
- [x] Instalador não destrutivo, entrada no menu Ports, serviço opcional
- [ ] **Validar captura DRM no R36S (Arch-R)** ← próximo passo
- [ ] Medir CPU/latência reais e ajustar padrões

## V1 — Interatividade · *base implementada*

- [x] Touchscreen, mouse absoluto e relativo virtuais (uinput) — verificados em kernel Linux real
- [x] Toque no iPad, mouse no PC, soltura automática ao desconectar
- [x] Cursor da stylus por analógico (gamepad merge) — verificado com gamepad simulado
- [ ] Validar com DraStic e RetroArch (melonDS/DeSmuME); preencher matriz de compatibilidade
- [ ] Calibração automática do ganho do analógico (medindo o cursor na imagem capturada)
- [ ] Modo "região de toque": mapear só a tela de baixo do DS em layouts lado a lado
- [ ] Atalhos de botões do console no cliente (opcional, sem substituir os físicos)

## V2 — Compatibilidade

- [ ] ArkOS, dArkOS, ROCKNIX (caminhos, usuários, init)
- [ ] Planes overlay: composição de 2 planes
- [ ] Encoder JPEG por hardware (V4L2 `hantro` JPEG encoder) se exposto pelo kernel
- [ ] Detecção automática de rotação do painel via DRM `rotation` property

## V3 — Open source

- [ ] Executável do app do PC (PyInstaller) e pacote para PortMaster
- [ ] mDNS (`r36s.local`) e QR code na tela do console
- [ ] Perfis por emulador / por jogo
- [ ] CI com testes Linux aarch64 (inclui `linux_uinput_check.py`)
- [ ] Guia de contribuição e templates de issue com saída do diagnóstico

## Fora do escopo por enquanto

- Áudio (continua no console)
- Emulação de 3DS (sem emulador documentado no Arch-R; RK3326 limitado). A arquitetura de entrada já suporta toque, quando houver alvo.
