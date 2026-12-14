"""Update ScreenBridge from the console itself (menu > Atualização, or `ctl update`).

1. check():    reads latest.json from the newest release (github.com/.../releases/
               latest/download/latest.json: served by GitHub's download servers,
               which have no per-IP limit), falling back to the GitHub API
               (limited to 60 requests per hour per IP, which made some networks
               get "403").
2. download(): fetches ScreenBridge-<ver>-console.zip over HTTPS and checks its
               size and the SHA-256 that GitHub publishes for the file.
3. install():  unpacks it in a temporary folder and runs the package's own
               scripts/install.sh, the same one used the first time: it keeps
               config/screenbridge.conf and only replaces ScreenBridge's files.
Nothing is installed if any step fails; the current version keeps working.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import tempfile
import urllib.error
import urllib.request
import zipfile
from pathlib import Path

from . import __version__
from . import config as config_mod

REPO = "MarianaMendanha/ScreenBridge---R36s"
API = "https://api.github.com/repos/{repo}/releases/latest"
MANIFEST = "https://github.com/{repo}/releases/latest/download/latest.json"
HEADERS = {"Accept": "application/vnd.github+json", "User-Agent": "ScreenBridge-updater"}


class UpdateError(Exception):
    pass


CA_FILES = ("/etc/ssl/certs/ca-certificates.crt", "/etc/ssl/cert.pem", "/etc/pki/tls/certs/ca-bundle.crt",
            "/usr/lib/ssl/cert.pem", "/etc/ssl/ca-bundle.pem")


def _context():
    """Verified TLS; if Python finds no CA certificates where it expects them (some
    handheld firmwares), look in the usual places. Verification is never turned off."""
    import ssl
    ctx = ssl.create_default_context()
    if not ctx.cert_store_stats().get("x509_ca"):
        for path in CA_FILES:
            if os.path.isfile(path):
                try:
                    ctx.load_verify_locations(path)
                    break
                except (OSError, ssl.SSLError):
                    continue
    return ctx


def _urlopen(req, timeout):
    return urllib.request.urlopen(req, timeout=timeout, context=_context())


def parse_version(v: str) -> tuple:
    v = (v or "").strip().lstrip("vV")
    parts = []
    for p in v.split("."):
        num = "".join(ch for ch in p if ch.isdigit())
        parts.append(int(num) if num else 0)
    return tuple(parts + [0] * (3 - len(parts)))


def _friendly(e: Exception) -> str:
    text = str(e)
    if "CERTIFICATE_VERIFY_FAILED" in text or "certificate" in text.lower():
        return ("não foi possível conferir o certificado do GitHub. Confira a data e a hora do console "
                "(ligue o Wi-Fi para ele acertar sozinho) e tente de novo.")
    if isinstance(e, urllib.error.HTTPError):
        if e.code in (403, 429):
            return ("o GitHub recusou por excesso de consultas vindas da sua rede (erro "
                    f"{e.code}). Espere uns minutos e tente de novo.")
        return f"o GitHub respondeu {e.code}. Tente mais tarde."
    if isinstance(e, (urllib.error.URLError, OSError)):
        return "sem internet. Conecte o Wi-Fi do console e tente de novo."
    return text


def _get_json(url: str, opener, timeout: float, headers=None):
    req = urllib.request.Request(url, headers=headers or {"User-Agent": HEADERS["User-Agent"]})
    with opener(req, timeout=timeout) as r:
        return json.loads(r.read())


def _result(latest: str, url: str, size, sha256: str, page: str) -> dict:
    latest = str(latest or "").lstrip("vV")
    if not latest or not url:
        raise UpdateError("a versão mais nova não tem o pacote do console.")
    return {"current": __version__, "latest": latest,
            "newer": parse_version(latest) > parse_version(__version__),
            "url": url, "size": int(size or 0), "sha256": (sha256 or "").lower(), "page": page or ""}


def installed_variant() -> str:
    """"webrtc" when this install has the WebRTC library. Since 0.2.11 the one
    console package brings it; the -console-webrtc asset is still preferred
    when a release has it (older releases), else the console package."""
    lib = Path(__file__).resolve().parent / "vendor" / "linux-aarch64" / "libdatachannel.so.0.24"
    return "webrtc" if lib.is_file() else "standard"


def check_manifest(repo: str = REPO, timeout: float = 8.0, opener=None, variant: str | None = None) -> dict:
    """latest.json (written by the release workflow): version, console zip URL, size, SHA-256."""
    m = _get_json(MANIFEST.format(repo=repo), opener or _urlopen, timeout)
    variant = variant or installed_variant()
    c = (m.get("console_webrtc") if variant == "webrtc" else None) or m.get("console") or {}
    return _result(m.get("version"), c.get("url"), c.get("size"), c.get("sha256"), m.get("page"))


def check_api(repo: str = REPO, timeout: float = 8.0, opener=None, variant: str | None = None) -> dict:
    rel = _get_json(API.format(repo=repo), opener or _urlopen, timeout, HEADERS)
    assets = [a for a in rel.get("assets") or [] if a.get("name", "").startswith("ScreenBridge-")]
    asset = None
    if (variant or installed_variant()) == "webrtc":
        asset = next((a for a in assets if a["name"].endswith("-console-webrtc.zip")), None)
    asset = asset or next((a for a in assets if a["name"].endswith("-console.zip")), None)
    if not asset:
        raise UpdateError("a versão mais nova não tem o pacote do console.")
    digest = str(asset.get("digest") or "")
    return _result(rel.get("tag_name"), asset["browser_download_url"], asset.get("size"),
                   digest.split(":", 1)[1] if digest.startswith("sha256:") else "", rel.get("html_url"))


def check(repo: str = REPO, timeout: float = 8.0, opener=None) -> dict:
    """Latest release: {"current", "latest", "newer", "url", "size", "sha256", "page"}."""
    err = None
    for fn in (check_manifest, check_api):
        try:
            return fn(repo, timeout, opener)
        except UpdateError as e:
            err = e
        except Exception as e:  # noqa: BLE001
            err = UpdateError(_friendly(e))
    raise err  # the API's answer says more (e.g. rate limit) than "no latest.json"


def download(info: dict, dest: Path, progress=lambda done, total: None, opener=None) -> Path:
    """Download the console zip to dest, checking size and SHA-256."""
    opener = opener or _urlopen
    h = hashlib.sha256()
    total = info.get("size") or 0
    done = 0
    try:
        req = urllib.request.Request(info["url"], headers={"User-Agent": HEADERS["User-Agent"]})
        with opener(req, timeout=30) as r, open(dest, "wb") as f:
            total = total or int(r.headers.get("Content-Length") or 0)
            while True:
                chunk = r.read(64 * 1024)
                if not chunk:
                    break
                f.write(chunk)
                h.update(chunk)
                done += len(chunk)
                progress(done, total)
    except Exception as e:  # noqa: BLE001
        raise UpdateError("o download falhou: " + _friendly(e)) from e
    if total and done != total:
        raise UpdateError(f"o download veio incompleto ({done} de {total} bytes).")
    if info.get("sha256") and h.hexdigest() != info["sha256"].lower():
        raise UpdateError("o arquivo baixado não confere com o publicado no GitHub. Nada foi instalado.")
    return dest


def unpack(zip_path: Path, into: Path) -> Path:
    """Extract safely; return the package folder (ScreenBridge/)."""
    try:
        with zipfile.ZipFile(zip_path) as zf:
            for m in zf.infolist():
                target = (into / m.filename).resolve()
                if into.resolve() not in target.parents and target != into.resolve():
                    raise UpdateError("pacote com caminho inválido.")
            zf.extractall(into)
    except zipfile.BadZipFile as e:
        raise UpdateError("o pacote baixado está corrompido.") from e
    pkg = into / "ScreenBridge"
    if not (pkg / "scripts" / "install.sh").is_file() or not (pkg / "VERSION").is_file():
        raise UpdateError("o pacote baixado não é do ScreenBridge.")
    return pkg


def install(pkg: Path, prefix: Path | None = None, run=subprocess.run) -> str:
    """Run the package's installer into the current install folder (keeps the config)."""
    prefix = prefix or config_mod.PROJECT_ROOT
    cmd = ["bash", str(pkg / "scripts" / "install.sh"), "--yes", "--no-service", "--menu", "--prefix", str(prefix)]
    r = run(cmd, capture_output=True, text=True, timeout=300)
    log = Path(tempfile.gettempdir()) / "screenbridge-update.log"
    try:
        log.write_text((r.stdout or "") + (r.stderr or ""))
    except OSError:
        pass
    if r.returncode != 0:
        raise UpdateError(f"a instalação falhou (veja {log}). A versão atual continua instalada.")
    return (pkg / "VERSION").read_text().strip()


def update(info: dict, progress=lambda stage, frac: None, prefix: Path | None = None,
           opener=None, run=subprocess.run) -> str:
    """Download + install; returns the installed version. progress(stage, 0..1)."""
    tmp = Path(tempfile.mkdtemp(prefix="screenbridge-update-"))
    try:
        progress("Baixando", 0.0)
        z = download(info, tmp / "console.zip", lambda d, t: progress("Baixando", d / t if t else 0.0), opener)
        progress("Conferindo", 1.0)
        pkg = unpack(z, tmp / "pkg")
        progress("Instalando", 1.0)
        return install(pkg, prefix, run)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


USAGE = """uso: python3 -m screenbridge.updater [check | update]
  check   só mostra a versão instalada e a mais nova
  update  baixa, confere (SHA-256) e instala a mais nova (também sem argumento)"""


def main(argv=None) -> int:  # `python3 -m screenbridge.updater [check | update]`
    import sys
    argv = sys.argv[1:] if argv is None else argv
    if argv[:1] in ([], ["update"], ["check"]) and len(argv) <= 1:
        pass
    else:  # --help, a typo, anything else: explain, change nothing
        print(USAGE)
        return 0 if argv[:1] in (["-h"], ["--help"], ["help"]) else 2
    try:
        info = check()
        print(f"Instalada: {info['current']}  ·  mais nova: {info['latest']}")
        if not info["newer"]:
            print("Já está na versão mais nova.")
            return 0
        if argv[:1] == ["check"]:
            return 0
        v = update(info, lambda s, f: print(f"\r{s}… {int(f * 100)}%", end="", flush=True))
        print(f"\nAtualizado para {v}. Abra o ScreenBridge de novo.")
        return 0
    except UpdateError as e:
        print(f"Não foi possível atualizar: {e}")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
