#!/usr/bin/env python3
"""GUIA.md -> GUIA.pdf (pandoc for Markdown -> HTML, headless Chrome for HTML -> PDF).

    python3 tools/build_guide_pdf.py
"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CHROME = ["/Applications/Google Chrome.app/Contents/MacOS/Google Chrome", "google-chrome", "chromium",
          "chromium-browser", r"C:\Program Files\Google\Chrome\Application\chrome.exe"]

CSS = """
@page { size: A4; margin: 16mm 15mm 18mm; }
html { font: 10.5pt/1.5 -apple-system, "SF Pro Text", "Segoe UI", Helvetica, Arial, sans-serif; color: #1d1d1f; }
body { margin: 0; }
h1 { font-size: 26pt; letter-spacing: -.02em; margin: 4px 0 6px; text-align: center; }
h1 + p { text-align: center; color: #555; font-size: 12pt; margin-top: 0; }
h2 { font-size: 17pt; margin: 26px 0 8px; padding-bottom: 6px; border-bottom: 2px solid #ece6ff;
     color: #4c1d95; break-before: page; letter-spacing: -.01em; }
h3 { font-size: 12.5pt; margin: 20px 0 6px; color: #1d1d1f; break-after: avoid; }
h4 { font-size: 11pt; margin: 14px 0 4px; break-after: avoid; }
p, li { orphans: 3; widows: 3; }
a { color: #6d28d9; text-decoration: none; }
img { max-width: 100%; height: auto; display: block; margin: 10px auto; border-radius: 10px;
      box-shadow: 0 2px 10px rgba(30, 20, 60, .18); break-inside: avoid; }
p > img:only-child { max-height: 105mm; width: auto; }
p > img[alt="Logo do ScreenBridge"] { box-shadow: none; border-radius: 0; width: 30mm; height: 30mm; margin-top: 30mm; }
img[alt="Os 10 temas"] { max-height: none; width: 100%; }
img[alt^="Pasta ports"], img[alt^="Visão geral"] { box-shadow: none; max-height: 55mm; }
blockquote { margin: 12px 0; padding: 10px 14px; background: #f5f2ff; border-left: 4px solid #8b5cf6;
             border-radius: 8px; color: #333; break-inside: avoid; }
blockquote p { margin: 0; }
table { border-collapse: collapse; width: 100%; margin: 10px 0; font-size: 9.5pt; break-inside: avoid; }
th, td { border-bottom: 1px solid #e5e5ea; padding: 6px 8px; text-align: left; vertical-align: top; }
th { background: #f5f5f7; font-weight: 600; }
code { font: 9pt ui-monospace, "SF Mono", Menlo, Consolas, monospace; background: #f2f0f8; padding: 1px 4px; border-radius: 4px; }
pre { background: #17151f; color: #eee; padding: 10px 12px; border-radius: 10px; font-size: 8.6pt;
      white-space: pre-wrap; break-inside: avoid; }
pre code { background: none; color: inherit; padding: 0; }
hr { border: 0; height: 0; margin: 0; }
"""


def find_chrome() -> str:
    for c in CHROME:
        if os.path.exists(c) or shutil.which(c):
            return shutil.which(c) or c
    sys.exit("Chrome/Chromium not found")


def main() -> int:
    if not shutil.which("pandoc"):
        sys.exit("pandoc not found (https://pandoc.org)")
    with tempfile.TemporaryDirectory() as tmp:
        css = Path(tmp) / "guia.css"
        css.write_text(CSS, encoding="utf-8")
        html = ROOT / ".guia-build.html"  # next to GUIA.md so relative image paths resolve
        try:
            subprocess.run(["pandoc", str(ROOT / "GUIA.md"), "-f", "gfm", "-t", "html5", "--standalone",
                            "--metadata", "pagetitle=Guia do ScreenBridge", "--metadata", "lang=pt-BR",
                            "--css", css.as_uri(), "-o", str(html)], check=True)
            out = ROOT / "GUIA.pdf"
            subprocess.run([find_chrome(), "--headless=new", "--disable-gpu", "--no-pdf-header-footer",
                            f"--user-data-dir={tmp}/chrome", f"--print-to-pdf={out}", html.as_uri()],
                           check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        finally:
            html.unlink(missing_ok=True)
    print(f"GUIA.pdf  {out.stat().st_size // 1024} KB")
    return 0


if __name__ == "__main__":
    sys.exit(main())
