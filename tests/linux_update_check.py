"""Linux + internet: update a fake installation from the real latest GitHub release.

Pretends the installed version is 0.0.1, downloads the real console zip (SHA-256
checked), runs its installer into a temporary prefix that already has a personal
config, and checks the files were replaced and the config kept.
    python3 tests/linux_update_check.py
"""

import os
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "server"))

from screenbridge import updater  # noqa: E402


def main():
    updater.__version__ = "0.0.1"
    info = updater.check()
    assert info["newer"] and info["sha256"], info
    prefix = Path(tempfile.mkdtemp()) / "screenbridge"
    (prefix / "config").mkdir(parents=True)
    (prefix / "config" / "screenbridge.conf").write_text("[server]\nname = MeuConsole\n")
    stages = []
    v = updater.update(info, lambda s, f: stages.append((s, round(f, 2))), prefix=prefix)
    assert v == info["latest"], (v, info)
    assert (prefix / "VERSION").read_text().strip() == info["latest"]
    assert (prefix / "server" / "screenbridge" / "app.py").is_file()
    assert "name = MeuConsole" in (prefix / "config" / "screenbridge.conf").read_text(), "config must be kept"
    assert ("Baixando", 1.0) in stages and stages[-1][0] == "Instalando", stages[-3:]
    print(f"PASS: updated a fake 0.0.1 install to {v} from GitHub (SHA-256 ok, config kept)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
