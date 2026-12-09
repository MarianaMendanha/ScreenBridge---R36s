#!/usr/bin/env python3
"""Build the Windows PC launcher with PyInstaller (run on Windows).

    pip install pyinstaller
    python tools/build_exe.py   -> dist/ScreenBridge/ScreenBridge.exe (+ _internal/)
                                   dist/ScreenBridge-<ver>-windows.zip

Fewer antivirus false alarms than before:
  * folder build (--onedir), not one-file: a one-file exe unpacks itself into a
    temporary folder and runs from there, which is what heuristics flag most;
  * no UPX compression (packed executables are flagged too);
  * a Windows version resource (product, company, description, version), so the
    file is not an anonymous binary.
Only a code-signing certificate removes Windows' "unrecognized app" notice.
"""
import os
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ZIP_FOLDER = "ScreenBridge-Windows"  # not "ScreenBridge": that is the console package's folder


def version_file(version: str, path: Path) -> Path:
    nums = [int("".join(c for c in p if c.isdigit()) or 0) for p in version.split(".")][:3] + [0]
    nums = (nums + [0, 0, 0, 0])[:4]
    t = tuple(nums)
    path.write_text(f"""VSVersionInfo(
  ffi=FixedFileInfo(filevers={t}, prodvers={t}, mask=0x3f, flags=0x0, OS=0x40004, fileType=0x1, subtype=0x0,
                    date=(0, 0)),
  kids=[
    StringFileInfo([StringTable('041604B0', [
      StringStruct('CompanyName', 'ScreenBridge (código aberto)'),
      StringStruct('FileDescription', 'ScreenBridge - ver e tocar a tela do console R36S no PC'),
      StringStruct('FileVersion', '{version}'),
      StringStruct('InternalName', 'ScreenBridge'),
      StringStruct('LegalCopyright', 'Licença MIT'),
      StringStruct('OriginalFilename', 'ScreenBridge.exe'),
      StringStruct('ProductName', 'ScreenBridge'),
      StringStruct('ProductVersion', '{version}')])]),
    VarFileInfo([VarStruct('Translation', [0x0416, 1200])])
  ]
)
""", encoding="utf-8")
    return path


def zip_folder(folder: Path, out: Path) -> None:
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as zf:
        for f in sorted(folder.rglob("*")):
            if f.is_file():
                zf.write(f, ZIP_FOLDER + "/" + f.relative_to(folder).as_posix())


def main() -> int:
    try:
        import PyInstaller.__main__ as pyi
    except ImportError:
        print("PyInstaller not installed: pip install pyinstaller")
        return 1
    version = (ROOT / "VERSION").read_text().strip()
    web = ROOT / "client" / "web"
    icon = web / "icons" / "screenbridge.ico"
    build = ROOT / "build"
    build.mkdir(exist_ok=True)
    args = [
        str(ROOT / "client" / "desktop" / "screenbridge_desktop.py"),
        "--onedir", "--noupx", "--name", "ScreenBridge", "--clean", "--noconfirm",
        "--distpath", str(ROOT / "dist"), "--workpath", str(build), "--specpath", str(build),
        "--add-data", f"{web}{os.pathsep}web",
    ]
    if sys.platform.startswith("win"):
        args += ["--version-file", str(version_file(version, build / "version_info.txt"))]
    if icon.exists():
        args += ["--icon", str(icon)]
    pyi.run(args)
    folder = ROOT / "dist" / "ScreenBridge"
    if folder.is_dir() and sys.platform.startswith("win"):
        out = ROOT / "dist" / f"ScreenBridge-{version}-windows.zip"
        zip_folder(folder, out)
        print(f"{out}  {out.stat().st_size // 1024} KB")
    return 0


if __name__ == "__main__":
    sys.exit(main())
