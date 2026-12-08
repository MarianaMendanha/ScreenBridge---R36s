# Desenvolvimento

## Rodar sem o console

Em qualquer máquina com Python 3.9+ (fora do Linux o backend `auto` vira a fonte sintética, que simula um layout de DS e desenha um cursor onde a entrada simulada indicar):

```bash
cd server
python3 -m screenbridge --capture synthetic --input simulated --port 8090 -v
```

Abra `http://localhost:8090/` ou rode o app do PC (`client/desktop/screenbridge_desktop.py`), que vai encontrá-lo pela descoberta UDP. Para JPEG: `libturbojpeg` (Homebrew: `jpeg-turbo`; Debian: `libturbojpeg0`) ou `pip install pillow`.

## Testes

```bash
python3 -m unittest discover -s tests -v
```

- `test_units.py`: ABI do kernel (tamanhos de struct DRM/uinput e números de ioctl conferidos com os headers UAPI), protocolo, WebSocket (RFC 6455, mascaramento, fragmentação), encoder, escala, mapeamento de rotação, analógico, validação de entrada, configuração.
- `test_server_e2e.py`: servidor real em TCP — página estática, `/api/info`, bloqueio de *path traversal*, stream com ack, clamp de configurações, toque chegando ao backend, soltura do toque ao desconectar, token, ociosidade sem espectadores.
- `linux_uinput_check.py` (Linux, root): cria os dispositivos uinput reais e lê os eventos de volta via evdev; testa o gamepad merge com um gamepad simulado.

Rodando a parte Linux num container (Docker em Mac Apple Silicon = mesmo aarch64 do RK3326):

```bash
docker run --rm --privileged -v "$PWD":/sb:ro -w /sb python:3.12-slim \
  sh -c "apt-get update -qq && apt-get install -y -qq libturbojpeg0 >/dev/null; python3 -B -m unittest discover -s tests; python3 -B tests/linux_uinput_check.py"
```

## Testar no R36S

```bash
python scripts/deploy_from_pc.py IP-DO-R36S
ssh root@IP-DO-R36S
sh /storage/screenbridge/scripts/diagnostics.sh
sh /storage/screenbridge/scripts/start.sh -f        # primeiro plano, log no terminal
python3 /storage/screenbridge/tests/linux_uinput_check.py   # (copie a pasta tests junto, se quiser)
```

Checklist de validação no hardware (abra issues/PRs com os resultados):

1. `diagnostics.sh` com ES/launcher, com RetroArch e com DraStic abertos → backend, formato, modifier, tempo de grab e de encode.
2. Latência e FPS no HUD com 1 e 2 quadros em trânsito, Wi-Fi 2,4/5 GHz.
3. FPS do jogo com e sem stream (RetroArch: *Show FPS*).
4. Modos de entrada × emuladores (preencha a matriz em `ARCHITECTURE.md`).

## Convenções

- Servidor: somente biblioteca padrão do Python 3.8+; dependências nativas só via `ctypes` e opcionais.
- Nada de processamento por pixel em Python no caminho quente.
- Cliente web: JS sem framework nem build.
- Tudo que toca o sistema do console deve ser reversível e listado em `uninstall.sh`.

## Adicionar um backend

- Captura: subclasse de `capture.base.CaptureSource` (`open`/`grab`/`close`/`describe`) e registre em `capture/__init__.py::_build`.
- Entrada: implemente os métodos de `SimulatedBackend` e escolha em `input/manager.py::InputManager._create`.
