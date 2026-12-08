# Roadmap

Legenda: ✅ feito e testado fora do console · 🔶 feito, falta validar no R36S · ⬜ a fazer

## V0 — Primeiro protótipo

- 🔶 Captura DRM/KMS + fallback fbdev (+ fonte sintética para testes ✅)
- ✅ JPEG libjpeg‑turbo (ctypes, cópia aarch64 inclusa) / Pillow, escala 50%, pulo de quadros iguais
- ✅ HTTP + WebSocket com controle de fluxo por ack
- ✅ Interface web (iPad/PC) com ajustes, rotação e métricas
- ✅ App do PC com descoberta automática
- 🔶 Instalador não destrutivo, entrada no menu, serviço opcional
- ⬜ **Validar a captura DRM no R36S** ← próximo passo
- ⬜ Medir CPU/latência reais e ajustar os perfis

## V1 — Interatividade

- ✅ Touchscreen, mouse absoluto e relativo virtuais (uinput, kernel real)
- ✅ Toque no iPad, mouse no PC, soltura automática ao desconectar
- 🔶 Stylus do DS por analógico (gamepad merge) com **Automático** e **Detectar stylus** — testado com controle simulado (evdev real)
- ⬜ Validar com DraStic e RetroArch (melonDS/DeSmuME); preencher a matriz de compatibilidade
- ⬜ Calibração automática do ganho do analógico (medindo o cursor na imagem capturada)
- ⬜ Modo "região de toque": mapear só a tela de baixo do DS em layouts lado a lado
- ⬜ Botões do console no cliente (opcional, sem substituir os físicos)

## V2 — Compatibilidade e facilidade (v0.2)

- 🔶 Arch‑R, ROCKNIX, AmberELEC, dArkOS, ArkOS com um código só ([COMPATIBILITY.md](COMPATIBILITY.md))
- 🔶 Pacote "copie para `ports`" que se instala sozinho
- 🔶 Menu no console (SDL2/KMSDRM): liga/desliga, perfis, stylus, tema, autostart, QR code, diagnóstico
- ✅ `ctl` (CLI) e API `/api/config`; configuração avançada pela página
- ✅ Tela cheia, modos de preenchimento, PWA (iPad: Adicionar à Tela de Início)
- ✅ Ajustar imagem: pinça/arrastar/girar, salvo por orientação; gestos da página bloqueados
- ✅ Novo logo, visual "liquid glass", 10 temas sincronizados entre console e página, tela inicial com papel de parede
- ✅ Executável do PC (PyInstaller) e CI de release — o `.exe` é gerado na CI, não foi rodado em Windows real
- ✅ Guia ilustrado (`GUIA.md` / `GUIA.pdf`)
- 🔶 Conexão por cabo: USB‑Ethernet (roteador ou direto, com DHCP próprio) e cabo USB experimental (gadget RNDIS/ECM), tela Conexão no menu e na página, Wi‑Fi continua padrão
- ⬜ Composição de 2 planes (overlay)
- ⬜ Encoder JPEG por hardware (V4L2 `hantro`), se o kernel expuser
- ⬜ Rotação do painel automática pela propriedade DRM `rotation`

## V3 — Open source

- ⬜ Pacote para PortMaster
- ⬜ mDNS (`r36s.local`)
- ⬜ Perfis por emulador / por jogo
- ⬜ CI com `linux_uinput_check.py` (precisa de runner com `/dev/uinput`)
- ⬜ Guia de contribuição e templates de issue com a saída do diagnóstico
- ⬜ Traduções da interface (hoje em português)

## Fora do escopo por enquanto

- Áudio (continua saindo do console)
- Protocolo USB próprio e modo webcam (UVC): o primeiro exigiria driver no PC e não funciona no Safari do iPad; o segundo exige kernel com `usb_f_uvc` e, no iPad, um app
- Emulação de 3DS (RK3326 limitado). A arquitetura de entrada já suporta toque, quando houver alvo.
