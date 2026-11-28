"""Incremental session-log scanner — port of PhosphorCore/LogScanner.swift.

Reads Claude Code / Codex / Gemini CLI / Cline / Roo Code session logs
read-only, keeping per-file byte offsets so each scan only reads new bytes.
The ledger persists to `support_file("usage-ledger.json")`.

Log roots branch per-OS:
- claude: ~/.claude/projects, ~/.config/claude/projects, $CLAUDE_CONFIG_DIR*/projects
- codex:  $CODEX_HOME/sessions or ~/.codex/sessions
- gemini: ~/.gemini/tmp
- cline/roo: paths.cline_roots() task dirs (VS Code-family globalStorage)
"""
from __future__ import annotations

import json
import logging
import os
import sys
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, Optional

from ..fmt import parse_iso
from ..model import as_utc, utcnow
from ..paths import cline_roots, support_file
from . import log_parsers
from .log_parsers import CodexState
from .pricing import PriceTable
from .token_usage import DayKey, TokenUsage, UsageEvent, local_tz

log = logging.getLogger("ai_usage_hud.core.log_scanner")

LEDGER_FILE = "usage-ledger.json"
_CHUNK = 8 << 20  # 8 MB


def _is_windows() -> bool:
    return sys.platform == "win32"


def _fnv(s: str) -> int:
    h = 0xcbf29ce484222325
    for b in s.encode("utf-8"):
        h ^= b
        h = (h * 0x100000001b3) & 0xFFFFFFFFFFFFFFFF
    return h


def _iso(dt: Optional[datetime]) -> Optional[str]:
    return dt.astimezone(timezone.utc).isoformat().replace("+00:00", "Z") if dt else None


def _parse_dt(s) -> Optional[datetime]:
    if isinstance(s, datetime):
        return as_utc(s)
    if isinstance(s, str):
        return parse_iso(s)
    return None


# ---------------------------------------------------------------------------
# UsageLedger
# ---------------------------------------------------------------------------

@dataclass
class FileMark:
    size: int = 0
    mtime: float = 0.0
    offset: int = 0
    codex: Optional[CodexState] = None

    def to_dict(self) -> dict:
        d = {"size": self.size, "mtime": self.mtime, "offset": self.offset}
        if self.codex is not None:
            c = {"model": self.codex.model}
            if self.codex.last is not None:
                l = self.codex.last
                c["last"] = {"input": l.input, "cached": l.cached,
                             "cacheWrite": l.cache_write, "output": l.output}
            d["codex"] = c
        return d

    @staticmethod
    def from_dict(d: dict) -> "FileMark":
        codex = None
        cd = d.get("codex")
        if isinstance(cd, dict):
            codex = CodexState(model=cd.get("model"))
            last = cd.get("last")
            if isinstance(last, dict):
                codex.last = CodexCounters_from(last)
        return FileMark(size=int(d.get("size", 0)), mtime=float(d.get("mtime", 0)),
                        offset=int(d.get("offset", 0)), codex=codex)


def CodexCounters_from(d: dict):
    from .log_parsers import CodexCounters
    c = CodexCounters()
    c.input = int(d.get("input", 0))
    c.cached = int(d.get("cached", 0))
    c.cache_write = int(d.get("cacheWrite", 0))
    c.output = int(d.get("output", 0))
    return c


def _usage_to_dict(u: TokenUsage) -> dict:
    d = {"input": u.input, "output": u.output,
         "cacheRead": u.cache_read, "cacheWrite": u.cache_write}
    if u.logged_cost is not None:
        d["loggedCost"] = u.logged_cost
    return d


def _usage_from_dict(d: dict) -> TokenUsage:
    return TokenUsage(input=int(d.get("input", 0)),
                      output=int(d.get("output", 0)),
                      cache_read=int(d.get("cacheRead", 0)),
                      cache_write=int(d.get("cacheWrite", 0)),
                      logged_cost=d.get("loggedCost"))


@dataclass
class UsageLedger:
    """Daily token totals per "source|model", plus scan resume state."""
    version: int = 1
    files: dict = field(default_factory=dict)          # path -> FileMark
    days: dict = field(default_factory=dict)           # day -> "src|model" -> TokenUsage
    seen: dict = field(default_factory=dict)           # day -> [fnv hashes]
    scanned_at: Optional[datetime] = None
    # Oldest moment this ledger covers. The first scan only goes back
    # `initialDays` so it stays light; history then grows forward.
    since: Optional[datetime] = None

    # camelCase aliases matching the Swift field names.
    @property
    def scannedAt(self):  # noqa: N802
        return self.scanned_at

    @property
    def files_dict(self) -> dict:
        return {k: (v.to_dict() if isinstance(v, FileMark) else v)
                for k, v in self.files.items()}

    def add(self, e: UsageEvent, tz=None, seen_set: Optional[set] = None) -> None:
        tz = tz or local_tz()
        day = DayKey.of(e.date, tz)
        if e.dedupe_key:
            h = _fnv(e.dedupe_key)
            if seen_set is None:
                seen_set = set()
                for v in self.seen.values():
                    seen_set.update(v)
            if h in seen_set:
                return
            seen_set.add(h)
            self.seen.setdefault(day, []).append(h)
        key = f"{e.source}|{e.model}"
        row = self.days.setdefault(day, {})
        row[key] = row.get(key, TokenUsage()) + e.usage

    def prune(self, keep_days: int, now: Optional[datetime] = None, tz=None) -> None:
        now = as_utc(now) or utcnow()
        tz = tz or local_tz()
        cutoff = DayKey.of(
            datetime.fromtimestamp(now.timestamp() - keep_days * 86_400, tz=timezone.utc), tz)
        self.days = {d: r for d, r in self.days.items() if d >= cutoff}
        self.seen = {d: v for d, v in self.seen.items() if d >= cutoff}

    # ---- persistence -----------------------------------------------------

    def to_dict(self) -> dict:
        return {
            "version": self.version,
            "files": {k: (v.to_dict() if isinstance(v, FileMark) else v)
                      for k, v in self.files.items()},
            "days": {d: {k: _usage_to_dict(u) for k, u in rows.items()}
                     for d, rows in self.days.items()},
            "seen": {d: list(v) for d, v in self.seen.items()},
            "scannedAt": _iso(self.scanned_at),
            "since": _iso(self.since),
        }

    @staticmethod
    def from_dict(d: dict) -> "UsageLedger":
        l = UsageLedger(version=int(d.get("version", 1)))
        l.files = {k: FileMark.from_dict(v) for k, v in (d.get("files") or {}).items()}
        l.days = {day: {k: _usage_from_dict(u) for k, u in rows.items()}
                  for day, rows in (d.get("days") or {}).items()}
        l.seen = {day: [int(x) for x in v] for day, v in (d.get("seen") or {}).items()}
        l.scanned_at = _parse_dt(d.get("scannedAt"))
        l.since = _parse_dt(d.get("since"))
        return l

    # ---- reading the totals ----------------------------------------------

    @dataclass
    class DayTotal:
        day: str
        source: str
        tokens: int
        cost: float          # priced part only
        unpriced_tokens: int  # tokens of models with no list price

        @property
        def unpricedTokens(self):  # noqa: N802
            return self.unpriced_tokens

    def daily_totals(self, prices: PriceTable) -> list:
        out = []
        for day, rows in list(self.days.items()):
            by_source = {}
            for key, u in list(rows.items()):
                parts = key.split("|", 1)
                source = parts[0]
                model = parts[1] if len(parts) > 1 else "unknown"
                t = by_source.get(source)
                if t is None:
                    t = UsageLedger.DayTotal(day=day, source=source,
                                             tokens=0, cost=0.0, unpriced_tokens=0)
                    by_source[source] = t
                t.tokens += u.total
                c = prices.cost(u, model)
                if c is not None:
                    t.cost += c
                else:
                    t.unpriced_tokens += u.total
            out.extend(by_source.values())
        return sorted(out, key=lambda t: (t.day, t.source))

    @dataclass
    class Summary:
        tokens: int = 0
        cost: float = 0.0
        unpriced_tokens: int = 0

        @property
        def unpricedTokens(self):  # noqa: N802
            return self.unpriced_tokens

    def summary(self, last_days: int, prices: PriceTable,
                source: Optional[str] = None,
                now: Optional[datetime] = None, tz=None) -> Summary:
        """Totals for the last `days` days including today, optionally for one
        source."""
        now = as_utc(now) or utcnow()
        tz = tz or local_tz()
        cutoff = DayKey.of(
            datetime.fromtimestamp(now.timestamp() - (last_days - 1) * 86_400,
                                   tz=timezone.utc), tz)
        s = UsageLedger.Summary()
        for t in self.daily_totals(prices):
            if t.day >= cutoff and (source is None or t.source == source):
                s.tokens += t.tokens
                s.cost += t.cost
                s.unpriced_tokens += t.unpriced_tokens
        return s

    def model_breakdown(self, last_days: int, source: str,
                        now: Optional[datetime] = None, tz=None) -> list:
        """[(model, usage)] sorted by total tokens desc."""
        now = as_utc(now) or utcnow()
        tz = tz or local_tz()
        cutoff = DayKey.of(
            datetime.fromtimestamp(now.timestamp() - (last_days - 1) * 86_400,
                                   tz=timezone.utc), tz)
        acc = {}
        prefix = f"{source}|"
        for day, rows in list(self.days.items()):
            if day < cutoff:
                continue
            for key, u in list(rows.items()):
                if key.startswith(prefix):
                    model = key[len(prefix):]
                    acc[model] = acc.get(model, TokenUsage()) + u
        return sorted(acc.items(), key=lambda kv: kv[1].total, reverse=True)


# ---------------------------------------------------------------------------
# LogSource specs
# ---------------------------------------------------------------------------

class LogFormat:
    CLAUDE = "claude"
    CODEX = "codex"
    GEMINI = "gemini"
    CLINE = "cline"


@dataclass
class LogSource:
    """One family of log files and how to read them."""
    id: str
    format: str
    roots: list
    # Lines that do not contain one of these byte strings are skipped without
    # decoding.
    needles: list
    file_suffix: str
    # Whole-file JSON (re-read on change) instead of append-only JSONL.
    whole_file: bool = False

    @staticmethod
    def standard(home: Optional[str] = None, env: Optional[dict] = None) -> list:
        home = home or str(Path.home())
        env = env if env is not None else dict(os.environ)
        h = Path(home)

        claude_roots = [str(h / ".claude" / "projects"),
                        str(h / ".config" / "claude" / "projects")]
        cfg = env.get("CLAUDE_CONFIG_DIR")
        if cfg:
            for d in cfg.split(","):
                d = d.strip()
                if d:
                    claude_roots.append(str(Path(d) / "projects"))

        codex_home = env.get("CODEX_HOME") or str(h / ".codex")

        roots = cline_roots()  # {"cline": [task dirs], "roo": [task dirs]}
        return [
            LogSource(id="claude", format=LogFormat.CLAUDE, roots=claude_roots,
                      needles=['"usage"'], file_suffix=".jsonl"),
            LogSource(id="codex", format=LogFormat.CODEX,
                      roots=[str(Path(codex_home) / "sessions")],
                      needles=['"turn_context"', '"token_count"'],
                      file_suffix=".jsonl"),
            LogSource(id="gemini", format=LogFormat.GEMINI,
                      roots=[str(h / ".gemini" / "tmp")],
                      needles=['"tokens"'], file_suffix=".jsonl"),
            LogSource(id="cline", format=LogFormat.CLINE,
                      roots=[str(p) for p in roots.get("cline", [])],
                      needles=[], file_suffix="ui_messages.json",
                      whole_file=True),
            LogSource(id="roo", format=LogFormat.CLINE,
                      roots=[str(p) for p in roots.get("roo", [])],
                      needles=[], file_suffix="ui_messages.json",
                      whole_file=True),
        ]


# ---------------------------------------------------------------------------
# LogScanner
# ---------------------------------------------------------------------------

def matching_lines(buf: bytes, needles: list) -> list:
    """Lines (in file order) containing any needle; found with a byte
    substring search so the rest is never decoded."""
    if not needles:
        return [ln for ln in buf.split(b"\n") if ln]
    n = len(buf)
    ranges = []
    starts = set()
    for needle in needles:
        nb = needle.encode("utf-8") if isinstance(needle, str) else bytes(needle)
        pos = 0
        while pos < n:
            at = buf.find(nb, pos)
            if at < 0:
                break
            s = at
            while s > 0 and buf[s - 1] != 0x0A:
                s -= 1
            e = at
            while e < n and buf[e] != 0x0A:
                e += 1
            if s not in starts:
                starts.add(s)
                ranges.append((s, e))
            pos = e + 1
    ranges.sort()
    return [buf[s:e] for s, e in ranges]


class LogScanner:
    """Reads session logs incrementally (byte offsets per file), read-only."""

    def __init__(self, sources: Optional[list] = None, window_days: int = 35,
                 initial_days: int = 7, tz=None):
        self.sources = sources if sources is not None else LogSource.standard()
        self.window_days = window_days
        self.initial_days = initial_days
        self.tz = tz or local_tz()

    def scan(self, ledger: UsageLedger, now: Optional[datetime] = None) -> None:
        now = as_utc(now) or utcnow()
        if ledger.since is None:
            # Ledgers written before `since` existed already covered the full
            # window.
            base = as_utc(ledger.scanned_at) or now
            days_back = self.window_days if ledger.scanned_at else self.initial_days
            ledger.since = datetime.fromtimestamp(
                base.timestamp() - days_back * 86_400, tz=timezone.utc)
        cutoff_ts = max(ledger.since.timestamp(),
                        now.timestamp() - self.window_days * 86_400)
        seen_set = set()
        for v in ledger.seen.values():
            seen_set.update(v)
        live = set()

        for src in self.sources:
            for root in src.roots:
                rp = Path(root)
                if not rp.exists():
                    continue
                for p in self._walk(rp, src.file_suffix):
                    try:
                        st = p.stat()
                    except OSError:
                        continue
                    if not p.is_file():
                        continue
                    if st.st_mtime < cutoff_ts:
                        continue
                    path = str(p)
                    live.add(path)
                    size = st.st_size
                    mtime = st.st_mtime
                    mark = ledger.files.get(path) or FileMark()
                    if mark.size == size and mark.mtime == mtime:
                        continue
                    if size < mark.offset:
                        mark.offset = 0
                        mark.codex = None       # replaced or truncated

                    def keep(e: UsageEvent, _src=src) -> None:
                        if as_utc(e.date).timestamp() >= cutoff_ts:
                            ledger.add(e, tz=self.tz, seen_set=seen_set)

                    if src.whole_file:
                        self._read_whole(p, src, keep)
                        mark.offset = size
                    else:
                        codex = mark.codex or CodexState()
                        mark.offset = self._read_lines(
                            p, mark.offset, src, codex, keep)
                        if src.format == LogFormat.CODEX:
                            mark.codex = codex
                    mark.size = size
                    mark.mtime = mtime
                    ledger.files[path] = mark

        ledger.files = {k: v for k, v in ledger.files.items() if k in live}
        ledger.prune(keep_days=max(self.window_days, 60), now=now, tz=self.tz)
        ledger.scanned_at = now

    @staticmethod
    def _walk(root: Path, suffix: str):
        """All files under `root` ending with `suffix`, skipping hidden."""
        try:
            for dirpath, dirnames, filenames in os.walk(root):
                dirnames[:] = [d for d in dirnames if not d.startswith(".")]
                for fn in filenames:
                    if fn.startswith("."):
                        continue
                    if fn.endswith(suffix):
                        yield Path(dirpath) / fn
        except OSError:
            return

    def _read_whole(self, path: Path, src: LogSource, emit: Callable) -> None:
        try:
            data = path.read_bytes()
            arr = json.loads(data.decode("utf-8"))
        except (OSError, ValueError):
            return
        if not isinstance(arr, list):
            return
        task = path.parent.name
        for e in log_parsers.cline_task(arr, src.id, task):
            emit(e)

    def _read_lines(self, path: Path, start: int, src: LogSource,
                    codex: CodexState, emit: Callable) -> int:
        """Returns the offset just past the last complete line read."""
        try:
            f = open(path, "rb")
        except OSError:
            return start
        with f:
            try:
                f.seek(start)
            except OSError:
                return start
            needles = [n.encode("utf-8") for n in src.needles]
            offset = start
            carry = b""
            while True:
                chunk = f.read(_CHUNK)
                if not chunk:
                    break
                carry += chunk
                last_nl = carry.rfind(b"\n")
                if last_nl < 0:
                    continue
                complete = carry[:last_nl + 1]
                for line in matching_lines(complete, needles):
                    try:
                        obj = json.loads(line.decode("utf-8"))
                    except (ValueError, UnicodeDecodeError):
                        continue
                    if not isinstance(obj, dict):
                        continue
                    e = None
                    if src.format == LogFormat.CLAUDE:
                        e = log_parsers.claude(obj)
                    elif src.format == LogFormat.CODEX:
                        e = log_parsers.codex(obj, codex)
                    elif src.format == LogFormat.GEMINI:
                        e = log_parsers.gemini(obj)
                    # .cline format never reaches here (whole_file only)
                    if e is not None:
                        emit(e)
                offset += len(complete)
                carry = carry[last_nl + 1:]
            return offset


# ---------------------------------------------------------------------------
# Persistence helpers
# ---------------------------------------------------------------------------

def load_ledger(path: Optional[Path] = None) -> UsageLedger:
    path = path or support_file(LEDGER_FILE)
    try:
        return UsageLedger.from_dict(json.loads(path.read_text(encoding="utf-8")))
    except (OSError, ValueError):
        return UsageLedger()


def save_ledger(ledger: UsageLedger, path: Optional[Path] = None) -> None:
    path = path or support_file(LEDGER_FILE)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(ledger.to_dict(), ensure_ascii=False),
                        encoding="utf-8")
    except OSError as e:
        log.warning("could not save usage ledger: %s", e)
