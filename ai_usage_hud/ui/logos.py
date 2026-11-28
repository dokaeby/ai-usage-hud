"""Official-logo downloader — port of Logos.swift.

Phosphor ships no third-party logos. With the user's OK it downloads each
service's own icon into ``config_dir()/icons/<id>.png``. User-placed files are
never overwritten; a ``.downloaded`` manifest records which files Phosphor
fetched (and the source version) so "Remove Downloaded Logos" only deletes ours.
"""
from __future__ import annotations

import json
import logging
import re
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Optional
from urllib.parse import urljoin, urlparse

from ..paths import config_dir, icon_path

logger = logging.getLogger("ai_usage_hud.ui.logos")

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/120.0 Safari/537.36")


@dataclass
class LogoSource:
    page: Optional[str] = None     # read <link rel="icon"> from this page…
    direct: Optional[str] = None   # …or fetch this URL as is
    knockout: bool = False         # dark ink on a light disc → white ink on transparent
    version: int = 1               # bump when the source changes


# macOS-only localApps entries dropped: no installed-app icons on Windows.
SOURCES: dict[str, LogoSource] = {
    "claude": LogoSource(direct="https://claude.com/icon.png"),
    "codex": LogoSource(page="https://chatgpt.com", knockout=True),
    "gemini": LogoSource(page="https://gemini.google.com"),
    "antigravity": LogoSource(page="https://antigravity.google",
                              direct="https://antigravity.google/assets/image/antigravity-logo.png",
                              version=2),
    "cursor": LogoSource(page="https://cursor.com"),
    "perplexity": LogoSource(page="https://www.perplexity.ai"),
    "grok": LogoSource(page="https://grok.com"),
    # GitHub's own Copilot mark from Primer Octicons (page icon is the plain Octocat).
    "copilot": LogoSource(direct="https://raw.githubusercontent.com/primer/octicons/main/icons/copilot-48.svg",
                          knockout=True, version=2),
    "muse": LogoSource(page="https://dev.meta.ai/products/muse-code", version=2),
    "openrouter": LogoSource(page="https://openrouter.ai"),
    "mistral": LogoSource(page="https://mistral.ai"),
    "deepseek": LogoSource(page="https://www.deepseek.com"),
}


def _manifest_path() -> Path:
    return config_dir() / "icons" / ".downloaded"


def _icons_dir() -> Path:
    d = config_dir() / "icons"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _get(url: str, timeout: float = 15.0) -> bytes:
    # Icon URLs can be extracted from remote pages — http(s) only, never
    # file:// or other schemes urllib would happily open.
    if urlparse(url).scheme not in ("http", "https"):
        raise OSError(f"refusing non-http(s) URL: {url[:80]}")
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        if r.status != 200:
            raise OSError(f"HTTP {r.status}")
        return r.read()


def downloaded_versions() -> dict[str, int]:
    """Ids Phosphor downloaded, with the source version each came from."""
    try:
        lines = _manifest_path().read_text(encoding="utf-8").splitlines()
    except OSError:
        return {}
    out: dict[str, int] = {}
    for line in lines:
        parts = line.split("@", 1)
        if parts and parts[0]:
            try:
                out[parts[0]] = int(parts[1]) if len(parts) > 1 else 1
            except ValueError:
                out[parts[0]] = 1
    return out


def has_downloaded() -> bool:
    return _manifest_path().exists()


def remove_downloaded() -> None:
    """Remove only the files Phosphor downloaded."""
    for pid in downloaded_versions():
        try:
            icon_path(pid).unlink(missing_ok=True)
        except OSError:
            pass
    try:
        _manifest_path().unlink(missing_ok=True)
    except OSError:
        pass


# -- page parsing -----------------------------------------------------------

_LINK_RE = re.compile(r"<link\b[^>]*>", re.IGNORECASE)
_ATTR_RE = r'\b{name}\s*=\s*["\']([^"\']*)["\']'


def icon_links(html: str, base: str) -> list[str]:
    """Icon <link> URLs from a page, largest/best PNG first (Swift parity)."""
    found: list[tuple[int, str]] = []
    for m in _LINK_RE.finditer(html):
        tag = m.group(0)
        rel_m = re.search(_ATTR_RE.format(name="rel"), tag, re.IGNORECASE)
        href_m = re.search(_ATTR_RE.format(name="href"), tag, re.IGNORECASE)
        if not rel_m or not href_m:
            continue
        rel = rel_m.group(1).lower()
        if "icon" not in rel:
            continue
        href = href_m.group(1)
        url = urljoin(base, href)
        if urlparse(url).scheme not in ("http", "https"):
            continue
        size_m = re.search(_ATTR_RE.format(name="sizes"), tag, re.IGNORECASE)
        size = 0
        if size_m:
            try:
                size = int(size_m.group(1).lower().split("x")[0])
            except ValueError:
                size = 0
        ext = urlparse(url).path.rsplit(".", 1)[-1].lower() if "." in urlparse(url).path else ""
        score = (10_000 if ext == "png" else 0) + (1_000 if "apple-touch" in rel else 0) + size
        found.append((score, url))
    found.sort(key=lambda t: -t[0])
    return [u for _, u in found]


# -- image handling ----------------------------------------------------------

def _to_png(data: bytes, knockout: bool) -> Optional[bytes]:
    """Return PNG bytes ≥64px, or None. SVG rasterized via QtSvg when present."""
    from PySide6.QtCore import QByteArray, QBuffer, QIODevice, QSize, Qt
    from PySide6.QtGui import QImage, QPainter
    img = QImage()
    if not img.loadFromData(data):
        # maybe SVG
        try:
            from PySide6.QtSvg import QSvgRenderer
            rend = QSvgRenderer(QByteArray(data))
            if rend.isValid():
                size = rend.defaultSize()
                if size.isEmpty():
                    size = QSize(256, 256)
                img = QImage(size, QImage.Format_ARGB32)
                img.fill(0)
                p = QPainter(img)
                rend.render(p)
                p.end()
        except Exception:
            return None
    if img.isNull():
        return None
    if img.width() < 64:
        img = img.scaled(256, 256, Qt.KeepAspectRatio, Qt.SmoothTransformation)
    if knockout:
        img = _knockout(img)
    buf = QByteArray()
    bio = QBuffer(buf)
    bio.open(QIODevice.WriteOnly)
    img.save(bio, "PNG")
    bio.close()
    return bytes(buf)


def _knockout(img) -> "object":
    """Dark ink on light disc → white ink on transparent (Swift CIImage port)."""
    from PySide6.QtGui import QColor, QImage
    out = QImage(img.size(), QImage.Format_ARGB32)
    for y in range(img.height()):
        for x in range(img.width()):
            c = img.pixelColor(x, y)
            lum = max(c.red(), c.green(), c.blue())
            alpha = 255 - lum          # dark ink → opaque, light disc → clear
            out.setPixelColor(x, y, QColor(255, 255, 255, alpha))
    return out


def fetch_logo(src: LogoSource) -> Optional[bytes]:
    candidates: list[str] = []
    if src.direct:
        candidates.append(src.direct)
    if src.page:
        try:
            html = _get(src.page).decode("utf-8", "replace")
            candidates += icon_links(html, src.page)
        except Exception:
            pass
        candidates.append(urljoin(src.page, "apple-touch-icon.png"))
    for url in candidates:
        try:
            data = _get(url)
        except Exception:
            continue
        png = _to_png(data, src.knockout)
        if png:
            return png
    return None


def download(only: Optional[list[str]] = None) -> list[str]:
    """Download what's missing. Returns ids that now have a logo from this run."""
    _icons_dir()
    done = downloaded_versions()
    got: list[str] = []
    for pid, src in SOURCES.items():
        if only is not None and pid not in only:
            continue
        dest = icon_path(pid)
        # Never overwrite a user file; replace our own only when the source changed.
        if dest.exists():
            if done.get(pid, 0) >= src.version:
                continue
        png = fetch_logo(src)
        if not png:
            continue
        try:
            dest.write_bytes(png)
            got.append(pid)
        except OSError:
            logger.exception("logo write failed for %s", pid)
    if got:
        allv = dict(done)
        for pid in got:
            allv[pid] = SOURCES[pid].version
        lines = [f"{i}@{v}" if v > 1 else i for i, v in sorted(allv.items())]
        try:
            _manifest_path().write_text("\n".join(lines) + "\n", encoding="utf-8")
        except OSError:
            pass
    return sorted(got)
