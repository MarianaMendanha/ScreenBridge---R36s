# ScreenBridge

**Espelhe a tela do seu R36S no PC ou iPad com baixa latência — e toque nos jogos de DS pela tela grande.**

O R36S continua rodando o jogo e os controles físicos continuam funcionando. O ScreenBridge captura a imagem que já está sendo exibida, envia pela rede local e aceita toques/cliques como uma entrada *adicional*.

```
 R36S (Arch-R)                                   PC (Windows) / iPad
┌──────────────────────────────┐   Wi-Fi/USB   ┌─────────────────────────────┐
│ jogo ─► tela (DRM/KMS)       │               │ navegador / app ScreenBridge│
│          │ captura scanout   │  JPEG por     │   ┌───────────────────────┐ │
│          ▼                   │  WebSocket ──►│   │   imagem do jogo      │ │
│ ScreenBridge (Python, nice)  │               │   └───────────────────────┘ │
│          ▲                   │ ◄── toques,   │     mouse / toque           │
│ uinput: touch, mouse, stick  │     cliques   │                             │
└──────────────────────────────┘               └─────────────────────────────┘
```

## Destaques

- **Leve**: servidor em Python puro (sem pip), JPEG via libjpeg-turbo com SIMD NEON. Não roda nada quando ninguém está assistindo.
- **Baixa latência**: captura direta do framebuffer exibido (DRM/KMS), sem filas — o cliente sempre recebe o quadro mais recente; controle de fluxo por confirmação (ack).
- **Plug and play**: o app do PC encontra o console sozinho na rede; no iPad basta abrir o endereço no Safari.
- **Interação**: toque/clique viram toque na tela do console (touchscreen virtual), mouse absoluto/relativo, ou o **cursor da stylus por analógico** (DraStic: analógico direito + R3).
- **Métricas**: latência estimada, RTT, FPS, tempo de captura/codificação, banda, CPU, temperatura e bateria.

## Início rápido

1. **No R36S** — ative o SSH (archr-launcher › Settings › Network › SSH).
2. **No PC (Windows)** — instale no console com um comando (pede a senha do root, padrão `archr`):
   ```bash
   python scripts/deploy_from_pc.py 192.168.1.50
   ```
   ou dê dois cliques em `scripts/deploy.bat`.
3. **No R36S** — abra *Ports › ScreenBridge* (liga/desliga o servidor).
4. **No PC** — dê dois cliques em `client/desktop/ScreenBridge.bat`. **No iPad** — abra `http://IP-DO-R36S:8090/` no Safari (Compartilhar › Adicionar à Tela de Início para tela cheia).

Detalhes: [docs/INSTALLATION.md](docs/INSTALLATION.md) · [docs/USAGE.md](docs/USAGE.md)

## Estado do projeto (v0.1 — protótipo V0 + base da V1)

| Recurso | Implementado | Testado aqui | Validação no R36S físico |
|---|---|---|---|
| Servidor HTTP/WebSocket, fluxo com ack, métricas | ✅ | ✅ testes automáticos + navegador | pendente |
| Codificação JPEG (libturbojpeg via ctypes / Pillow) | ✅ | ✅ macOS e Linux aarch64 | medir tempo no Cortex-A35 |
| Captura DRM/KMS (scanout, PRIME/dma-buf) | ✅ | ⚠️ só ABI (structs/ioctls) — sem GPU no ambiente de teste | **pendente — crítico** |
| Captura /dev/fb0 (fallback) | ✅ | ⚠️ idem | pendente |
| Interface web (iPad/PC): visualização, toque, rotação, ajustes | ✅ | ✅ navegador (Chromium) com fonte sintética | testar no Safari do iPad |
| App do PC (descoberta automática + janela) | ✅ | ✅ macOS (lógica igual no Windows) | testar no Windows |
| Touchscreen / mouse virtuais (uinput) | ✅ | ✅ kernel Linux aarch64 real (container) | testar com RetroArch/DraStic |
| Cursor da stylus por analógico (gamepad merge, experimental) | ✅ | ✅ kernel real com gamepad simulado | **testar com DraStic** |
| Instalador / Ports / serviço systemd | ✅ | ⚠️ só sintaxe | pendente |

Nada marcado como pendente deve ser considerado funcionando. Veja as limitações em [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md#limitações-conhecidas).

## Documentação

- [Arquitetura e decisões técnicas](docs/ARCHITECTURE.md)
- [Instalação](docs/INSTALLATION.md)
- [Uso e configuração](docs/USAGE.md)
- [Desenvolvimento e testes](docs/DEVELOPMENT.md)
- [Solução de problemas](docs/TROUBLESHOOTING.md)
- [Roadmap](docs/ROADMAP.md)

## Licença

MIT — veja [LICENSE](LICENSE).
