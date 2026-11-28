"""Themes — Python port of Theme.swift + BuiltinThemes.swift + docs/THEMES.md.

Themes are plain JSON with deep-merge `extends` resolution (missing keys
inherit from the extended theme, ultimately Clean). User themes live in
``config_dir()/themes/*.json``; a user file with a built-in id overrides it.
"""
from __future__ import annotations

import json
import logging
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Optional

from ..paths import config_dir

logger = logging.getLogger("ai_usage_hud.ui.theme")

VERSION = "0.2"

# The five built-ins, verbatim from BuiltinThemes.swift.
_BUILTIN_JSON = [
    # clean
    r"""
    {
      "id": "clean",
      "name": "Clean",
      "layout": "list",
      "font": "rounded",
      "bar": "capsule",
      "colors": {
        "fg": "#FFFFFF", "dim": "#FFFFFFC7", "track": "#FFFFFF26",
        "danger": "#FF453A", "warn": "#FF9F0A", "border": "#FFFFFF1F",
        "hpHigh": "#1EBE3C", "hpMid": "#E0B000", "hpLow": "#C41E3A", "mana": "#2F6FEB"
      },
      "backdrop": { "type": "material", "opacity": 0.65 },
      "effects": { "glow": false, "glowRadius": 3, "scanlines": false, "vignette": false, "rain": false, "cursor": false },
      "monochrome": false,
      "uppercase": false,
      "corner": 16,
      "borderWidth": 1,
      "width": 330,
      "compactWidth": 250,
      "header": "Usage",
      "prompt": null
    }
    """,
    # retro
    r"""
    {
      "id": "retro",
      "name": "Retro CRT · Amber",
      "font": "monospaced",
      "bar": "blocks",
      "colors": {
        "fg": "#FFB000", "dim": "#FFB0008C", "track": "#FFB00026",
        "danger": "#FF5F1F", "warn": "#FF5F1F", "border": "#FFB00059"
      },
      "backdrop": { "type": "solid", "color": "#140B00" },
      "effects": { "glow": true, "scanlines": true, "vignette": true, "cursor": true },
      "monochrome": true,
      "uppercase": true,
      "corner": 6,
      "header": "PHOSPHOR v{version}  QUOTA MONITOR",
      "prompt": "C:\\>"
    }
    """,
    # matrix
    r"""
    {
      "id": "matrix",
      "name": "Matrix",
      "font": "monospaced",
      "bar": "segments",
      "colors": {
        "fg": "#00FF41", "dim": "#00FF4180", "track": "#00FF411F",
        "danger": "#E6FFE6", "warn": "#E6FFE6", "border": "#00FF4140"
      },
      "backdrop": { "type": "solid", "color": "#000000" },
      "effects": { "glow": true, "rain": true, "cursor": true },
      "monochrome": true,
      "uppercase": true,
      "corner": 4,
      "header": "> tail -f /dev/quota",
      "prompt": ">"
    }
    """,
    # glasses
    r"""
    {
      "id": "glasses",
      "name": "Glasses HUD · Green Mono",
      "font": "monospaced",
      "bar": "hairline",
      "colors": {
        "fg": "#3CFF7A", "dim": "#3CFF7A8C", "track": "#3CFF7A2E",
        "danger": "#3CFF7A", "warn": "#B6FFCC", "border": null
      },
      "backdrop": { "type": "clear", "opacity": 0.45 },
      "effects": { "glow": true, "glowRadius": 2.5 },
      "monochrome": true,
      "uppercase": true,
      "corner": 10,
      "header": "◢ QUOTA",
      "prompt": null
    }
    """,
    # raid
    r"""
    {
      "id": "raid",
      "name": "Raid Frames",
      "layout": "raid",
      "font": "serif",
      "bar": "health",
      "colors": {
        "fg": "#F5E6C8", "dim": "#B8A67E", "track": "#0000008C",
        "danger": "#E0303F", "warn": "#FF8C1A", "border": "#C8A24A",
        "hpHigh": "#1EBE3C", "hpMid": "#E0B000", "hpLow": "#C41E3A", "mana": "#2F6FEB"
      },
      "backdrop": { "type": "solid", "color": "#15110C" },
      "monochrome": false,
      "corner": 4,
      "borderWidth": 1.5,
      "header": "Raid  ·  {online} online"
    }
    """,
]

_LAYOUTS = ("list", "raid")
_FONTS = ("default", "rounded", "monospaced", "serif")
_BARS = ("capsule", "blocks", "segments", "hairline", "health")


def _merge(base: dict, override: dict) -> dict:
    """Deep merge: nested objects merge key by key; `extends` never carries over."""
    out = dict(base)
    for k, v in override.items():
        if k == "extends":
            continue
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _merge(out[k], v)
        else:
            out[k] = v
    return out


def _as_dict(spec: Any, default: dict) -> dict:
    return dict(spec) if isinstance(spec, dict) else dict(default)


@dataclass
class Theme:
    """Fully-resolved theme; every field is filled, views never see optionals."""

    id: str = "clean"
    name: str = "Clean"
    layout: str = "list"            # "list" | "raid"
    font: str = "default"           # "default" | "rounded" | "monospaced" | "serif"
    bar: str = "capsule"            # "capsule" | "blocks" | "segments" | "hairline" | "health"
    colors: dict = field(default_factory=dict)   # fg/dim/track/danger/warn/border/hpHigh/hpMid/hpLow/mana (hex or None)
    backdrop: dict = field(default_factory=dict) # type: material|solid|clear, opacity, color
    effects: dict = field(default_factory=dict)  # glow, glowRadius, scanlines, vignette, rain, cursor
    monochrome: bool = False
    uppercase: bool = False
    corner: float = 16.0
    border_width: float = 1.0
    width: float = 330.0
    compact_width: float = 250.0
    header: str = "Usage"
    prompt: Optional[str] = None

    # -- colours -------------------------------------------------------
    # Theme JSON is user-editable; colour strings are interpolated into Qt
    # stylesheets, so only accept plain hex colours (#RGB…#RRGGBBAA).
    _HEX = re.compile(r"^#[0-9a-fA-F]{3,8}$")

    @classmethod
    def _safe_color(cls, v, default):
        return v if isinstance(v, str) and cls._HEX.match(v) else default

    def color(self, key: str, default: str = "#FFFFFF") -> str:
        v = self.colors.get(key)
        return self._safe_color(v, default)

    @property
    def border(self) -> Optional[str]:
        v = self.colors.get("border")
        return self._safe_color(v, None)

    # -- Qt-facing helpers ---------------------------------------------
    def qcolor(self, key: str, alpha: float = 1.0):
        from PySide6.QtGui import QColor
        c = QColor(self.color(key))
        if alpha < 1.0:
            c.setAlphaF(alpha)
        return c

    def css(self, key: str, alpha: float = 1.0) -> str:
        """Stylesheet-safe rgba() — Qt QSS rejects #RRGGBBAA."""
        from PySide6.QtGui import QColor
        c = QColor(self.color(key))
        a = c.alphaF() * alpha
        return f"rgba({c.red()},{c.green()},{c.blue()},{a:.3f})"

    def font_family(self) -> str:
        return {
            "rounded": "Segoe UI",          # closest rounded fallback on Windows
            "monospaced": "Consolas",
            "serif": "Georgia",
            "default": "Segoe UI",
        }.get(self.font, "Segoe UI")

    def font_mono(self) -> str:
        return "Cascadia Mono" if self.font == "monospaced" else self.font_family()

    def display(self, s: str) -> str:
        """Upper-case text when the theme asks for it (Swift `theme.name(s)`)."""
        return s.upper() if self.uppercase else s

    def header_text(self, online: int) -> str:
        return (self.header
                .replace("{online}", str(online))
                .replace("{version}", VERSION))

    def tint_hex(self, color_hex: str) -> str:
        """Provider tint: monochrome themes paint everything fg."""
        if self.monochrome:
            return self.color("fg")
        return self._safe_color(color_hex, self.color("fg"))


# ---------------------------------------------------------------------------
# Registry

_raw_cache: Optional[list] = None


def _builtin_dicts() -> list[dict]:
    out = []
    for js in _BUILTIN_JSON:
        try:
            d = json.loads(js)
        except json.JSONDecodeError as e:
            logger.error("builtin theme JSON invalid: %s", e)
            continue
        if isinstance(d, dict) and d.get("id"):
            out.append(d)
    return out


def _user_dir() -> Path:
    return config_dir() / "themes"


def _load_raw() -> tuple[list[tuple[str, dict]], list[str]]:
    """(id, dict) list — builtins first, then user files; user file may override."""
    raw: list[tuple[str, dict]] = [(d["id"], d) for d in _builtin_dicts()]
    problems: list[str] = []
    udir = _user_dir()
    try:
        files = sorted(udir.glob("*.json")) if udir.is_dir() else []
    except OSError:
        files = []
    for f in files:
        try:
            d = json.loads(f.read_text(encoding="utf-8"))
        except Exception as e:
            problems.append(f"{f.name}: not a JSON object ({e})")
            continue
        if not isinstance(d, dict):
            problems.append(f"{f.name}: not a JSON object")
            continue
        d = dict(d)
        if "id" not in d:
            d["id"] = f.stem
        if "name" not in d:
            d["name"] = d["id"]
        rid = str(d["id"])
        for i, (oid, _) in enumerate(raw):
            if oid == rid:
                raw[i] = (rid, d)
                break
        else:
            raw.append((rid, d))
    return raw, problems


def _resolve(spec: dict, by_id: dict, problems: list[str]) -> Theme:
    """Merge base=clean → extends parent → this dict, then coerce to Theme."""
    base = by_id.get("clean", _builtin_dicts()[0])
    merged = dict(base)
    parent = spec.get("extends")
    if isinstance(parent, str) and parent and parent != spec.get("id"):
        p = by_id.get(parent)
        if p is not None:
            merged = _merge(merged, p)
        else:
            problems.append(f"{spec.get('id')}: unknown theme in \"extends\": {parent}")
    merged = _merge(merged, spec)

    colors = _as_dict(merged.get("colors"), {})
    backdrop = _as_dict(merged.get("backdrop"), {"type": "material", "opacity": 0.0})
    effects = _as_dict(merged.get("effects"), {})
    # defaults per Swift Spec decode
    def _b(k, d=False): return bool(effects.get(k, d))
    eff = {
        "glow": _b("glow"), "glowRadius": float(effects.get("glowRadius", 3) or 0),
        "scanlines": _b("scanlines"), "vignette": _b("vignette"),
        "rain": _b("rain"), "cursor": _b("cursor"),
    }
    bd_type = backdrop.get("type", "material")
    if bd_type not in ("material", "solid", "clear"):
        bd_type = "material"
    bd = {"type": bd_type,
          "color": Theme._safe_color(backdrop.get("color"), None),
          "opacity": backdrop.get("opacity")}
    return Theme(
        id=str(merged.get("id", "clean")),
        name=str(merged.get("name", merged.get("id", "clean"))),
        layout=merged.get("layout") if merged.get("layout") in _LAYOUTS else "list",
        font=merged.get("font") if merged.get("font") in _FONTS else "default",
        bar=merged.get("bar") if merged.get("bar") in _BARS else "capsule",
        colors={k: (v if isinstance(v, str) else None) for k, v in colors.items()},
        backdrop=bd,
        effects=eff,
        monochrome=bool(merged.get("monochrome", False)),
        uppercase=bool(merged.get("uppercase", False)),
        corner=float(merged.get("corner", 16) or 0),
        border_width=float(merged.get("borderWidth", 1) or 0),
        width=float(merged.get("width", 330) or 0),
        compact_width=float(merged.get("compactWidth", 250) or 0),
        header=str(merged.get("header", "Usage")),
        prompt=merged.get("prompt") if isinstance(merged.get("prompt"), str) else None,
    )


def _registry() -> tuple[list[Theme], list[str]]:
    """All resolved themes + problems. Rebuilt on every call (files may change)."""
    raw, problems = _load_raw()
    by_id = dict(raw)
    out: list[Theme] = []
    for rid, spec in raw:
        try:
            out.append(_resolve(spec, by_id, problems))
        except Exception as e:  # bad values degrade to a problem line, not a crash
            problems.append(f"{rid}: {e}")
            logger.error("theme %s failed to resolve: %s", rid, e)
    return out, problems


def reload() -> None:
    """No-op kept for parity with the Swift ThemeRegistry API; reads are live."""


def builtin_themes() -> list[Theme]:
    return [t for t in _registry()[0] if t.id in {d["id"] for d in _builtin_dicts()}]


def all_themes() -> list[Theme]:
    return _registry()[0]


def theme_problems() -> list[str]:
    return _registry()[1]


def load_theme(theme_id: str, prefs=None) -> Theme:
    themes = _registry()[0]
    for t in themes:
        if t.id == theme_id:
            return t
    return themes[0] if themes else Theme()


def export_themes(directory) -> int:
    """Write the five built-ins as JSON starting points. Returns count written."""
    out = Path(directory)
    out.mkdir(parents=True, exist_ok=True)
    n = 0
    for d in _builtin_dicts():
        try:
            (out / f"{d['id']}.json").write_text(
                json.dumps(d, indent=2, sort_keys=True) + "\n", encoding="utf-8")
            n += 1
        except OSError as e:
            logger.error("export theme failed: %s", e)
    return n
