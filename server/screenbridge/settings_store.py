"""Read/modify screenbridge.conf without destroying comments, plus presets.

Used by the web UI (/api/config), the on-console menu tool and the CLI, so
beginners can pick presets while advanced users keep a hand-edited, commented
file — both edit the same file.
"""

from __future__ import annotations

import configparser
import re
import shutil
from pathlib import Path

from . import config as config_mod

# Quality/performance presets (all keys live in [stream]).
PRESETS = {
    "equilibrado": {"label": "Equilibrado (recomendado)",
                    "stream": {"fps": 30, "quality": 80, "scale": 1.0, "subsampling": "420", "max_inflight": 3}},
    "fluido": {"label": "Fluido: 60 fps (jogos 3D/ação; usa mais CPU e Wi-Fi)",
               "stream": {"fps": 60, "quality": 72, "scale": 1.0, "subsampling": "420", "max_inflight": 3}},
    "latencia": {"label": "Latência mínima (rede boa / cabo)",
                 "stream": {"fps": 30, "quality": 60, "scale": 1.0, "subsampling": "420", "max_inflight": 1}},
    "economia": {"label": "Economia (jogos pesados / bateria)",
                 "stream": {"fps": 20, "quality": 60, "scale": 0.5, "subsampling": "420", "max_inflight": 2}},
    "qualidade": {"label": "Qualidade máxima de imagem",
                  "stream": {"fps": 30, "quality": 85, "scale": 1.0, "subsampling": "444", "max_inflight": 2}},
}

# How the remote moves the emulator's stylus cursor.
STYLUS = {
    "off": {"label": "Desligado (só toque/mouse virtuais)", "input": {"gamepad_merge": "false"}},
    "auto": {"label": "Automático (pelo controle: analógico direito + R2/R3)",
             "input": {"gamepad_merge": "true", "stick_axes": "auto", "stylus_button": "auto"}},
    "r2": {"label": "Analógico direito + R2",
           "input": {"gamepad_merge": "true", "stick_axes": "ABS_RX,ABS_RY", "stylus_button": "BTN_TR2"}},
    "r3": {"label": "Analógico direito + R3",
           "input": {"gamepad_merge": "true", "stick_axes": "ABS_RX,ABS_RY", "stylus_button": "BTN_THUMBR"}},
    "l3": {"label": "Analógico esquerdo + L3",
           "input": {"gamepad_merge": "true", "stick_axes": "ABS_X,ABS_Y", "stylus_button": "BTN_THUMBL"}},
}

# Colour themes (console menu + default of the web page). Names are the UI labels.
THEMES = {"grafite": "Grafite", "rubi": "Rubi", "ametista": "Ametista", "safira": "Safira", "esmeralda": "Esmeralda"}
APPEARANCES = {"dark": "Escuro", "light": "Claro"}

# Sections whose changes need a server restart (stream settings apply live, ui is cosmetic).
RESTART_SECTIONS = {"server", "capture", "input", "system"}


def conf_path() -> Path:
    return config_mod.PROJECT_ROOT / "config" / "screenbridge.conf"


def ensure_conf() -> Path:
    p = conf_path()
    if not p.exists():
        p.parent.mkdir(parents=True, exist_ok=True)
        tpl = config_mod.PROJECT_ROOT / "config" / "screenbridge.conf.default"
        if tpl.exists():
            shutil.copy(tpl, p)
        else:
            p.write_text("# ScreenBridge configuration\n", encoding="utf-8")
    return p


def read_raw() -> str:
    return ensure_conf().read_text(encoding="utf-8")


def validate_raw(text: str) -> None:
    """Raise ValueError if the text is not a usable config."""
    p = configparser.ConfigParser(interpolation=None)
    try:
        p.read_string(text)
    except configparser.Error as e:
        raise ValueError(str(e)) from e
    unknown = [s for s in p.sections() if s not in config_mod.DEFAULTS]
    if unknown:
        raise ValueError(f"seções desconhecidas: {', '.join(unknown)}")


def write_raw(text: str) -> None:
    validate_raw(text)
    p = ensure_conf()
    shutil.copy(p, p.with_suffix(".conf.bak"))  # one-step undo
    p.write_text(text if text.endswith("\n") else text + "\n", encoding="utf-8")


def update_text(text: str, changes: dict) -> str:
    """Set section/key values, keeping every comment and the file layout."""
    lines = text.splitlines()
    for section, values in changes.items():
        for key, value in values.items():
            value = str(value)
            sec_start = sec_end = None
            for i, line in enumerate(lines):
                m = re.match(r"\s*\[([^\]]+)\]\s*$", line)
                if m:
                    if sec_start is not None and sec_end is None:
                        sec_end = i
                    if m.group(1).strip() == section:
                        sec_start, sec_end = i, None
            if sec_start is None:
                lines += ["", f"[{section}]", f"{key} = {value}"]
                continue
            end = sec_end if sec_end is not None else len(lines)
            for i in range(sec_start + 1, end):
                if re.match(rf"\s*{re.escape(key)}\s*[=:]", lines[i]):
                    lines[i] = f"{key} = {value}"
                    break
            else:
                # insert after the last non-blank line of the section
                j = end
                while j > sec_start + 1 and not lines[j - 1].strip():
                    j -= 1
                lines.insert(j, f"{key} = {value}")
    return "\n".join(lines) + "\n"


def apply_changes(changes: dict) -> bool:
    """Write changes; return True if a restart is needed."""
    clean = {}
    for section, values in changes.items():
        if section not in config_mod.DEFAULTS or not isinstance(values, dict):
            raise ValueError(f"seção inválida: {section}")
        for k in values:
            if k not in config_mod.DEFAULTS[section]:
                raise ValueError(f"chave inválida: {section}.{k}")
            if any(c in str(values[k]) for c in "\n\r["):
                raise ValueError(f"valor inválido para {section}.{k}")
            allowed = {("ui", "theme"): THEMES, ("ui", "appearance"): APPEARANCES,
                       ("network", "mode"): {"wifi": 1, "ethernet": 1}}.get((section, k))
            if allowed and str(values[k]) not in allowed:
                raise ValueError(f"valor inválido para {section}.{k}: {values[k]}")
            v = str(values[k])
            if (section, k) == ("network", "hotspot_password") and v and not 8 <= len(v) <= 63:
                raise ValueError("a senha da rede do console precisa ter de 8 a 63 caracteres")
            if (section, k) == ("network", "hotspot_name") and len(v.encode()) > 32:
                raise ValueError("o nome da rede do console pode ter no máximo 32 letras")
        clean[section] = values
    write_raw(update_text(read_raw(), clean))
    return any(s in RESTART_SECTIONS for s in clean)


def preset_changes(name: str) -> dict:
    if name in PRESETS:
        return {k: v for k, v in PRESETS[name].items() if k != "label"}
    if name in STYLUS:
        return {k: v for k, v in STYLUS[name].items() if k != "label"}
    raise ValueError(f"preset desconhecido: {name}")


def current_ui(cfg) -> dict:
    theme, appearance = cfg.get("ui", "theme"), cfg.get("ui", "appearance")
    return {"theme": theme if theme in THEMES else "ametista",
            "appearance": appearance if appearance in APPEARANCES else "dark"}


def upgrade_old_defaults(cfg) -> bool:
    """Move configs still on an older Equilibrado to the current one (0.2.2: quality
    70 -> 80; 0.2.4: 3 frames in flight, so a Wi-Fi hiccup no longer stalls the
    stream). Any other value is the user's own choice and is kept."""
    base = {"fps": "30", "scale": "1.0", "subsampling": "420", "max_inflight": "2"}
    for q in ("70", "80"):
        if all(cfg.get("stream", k) == v for k, v in dict(base, quality=q).items()):
            apply_changes({"stream": {"quality": "80", "max_inflight": "3"}})
            return True
    return False


def current_profile(cfg) -> dict:
    """Which preset/stylus mode the current config matches (or 'custom')."""
    preset = "personalizado"
    for name, p in PRESETS.items():
        if all(str(cfg.get("stream", k)) in (str(v), str(float(v)) if isinstance(v, (int, float)) else str(v))
               for k, v in p["stream"].items()):
            preset = name
            break
    stylus = "off"
    if cfg.getbool("input", "gamepad_merge"):
        stylus = "personalizado"
        for name, p in STYLUS.items():
            if name != "off" and all(cfg.get("input", k) == v for k, v in p["input"].items()):
                stylus = name
    return {"preset": preset, "stylus": stylus, "stylus_label": stylus_label(cfg)}


def stylus_label(cfg) -> str:
    """What the remote stylus is set to, in words ('Analógico direito + R2')."""
    if not cfg.getbool("input", "gamepad_merge"):
        return STYLUS["off"]["label"]
    axes, button = cfg.get("input", "stick_axes"), cfg.get("input", "stylus_button")
    if axes.strip().lower() == "auto" or button.strip().lower() == "auto":
        return STYLUS["auto"]["label"]
    from .input.learn import describe
    return describe(axes, button)


def learned_changes(result: dict) -> dict:
    """Config changes for a stylus mapping found by 'Detectar'."""
    return {"input": {"gamepad_merge": "true", "stick_axes": result["stick_axes"],
                      "stylus_button": result["stylus_button"]}}
