"""Log parsers — port of PhosphorCore/LogParsers.swift.

Turns one decoded log record into usage. Parsers read only usage fields;
message text is never kept.
"""
from __future__ import annotations

import json
import logging
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Optional

from ..fmt import jint, jdict, jnum, parse_iso
from .token_usage import TokenUsage, UsageEvent

log = logging.getLogger("ai_usage_hud.core.log_parsers")


def claude(obj: dict) -> Optional[UsageEvent]:
    """Claude Code — ~/.claude/projects/**/*.jsonl"""
    msg = jdict(obj.get("message"))
    if msg is None:
        return None
    u = jdict(msg.get("usage"))
    if u is None:
        return None
    ts = obj.get("timestamp")
    if not isinstance(ts, str):
        return None
    date = parse_iso(ts)
    if date is None:
        return None
    model = msg.get("model") if isinstance(msg.get("model"), str) else "unknown"
    if model == "<synthetic>":
        return None
    usage = TokenUsage(input=jint(u.get("input_tokens")),
                       output=jint(u.get("output_tokens")),
                       cache_read=jint(u.get("cache_read_input_tokens")),
                       cache_write=jint(u.get("cache_creation_input_tokens")))
    if usage.is_zero:
        return None
    key = None
    mid = msg.get("id")
    if isinstance(mid, str):
        rid = obj.get("requestId")
        rid = rid if isinstance(rid, str) else ""
        key = f"claude:{mid}:{rid}"
    return UsageEvent(source="claude", model=model, date=date,
                      usage=usage, dedupe_key=key)


# MARK: Codex — ~/.codex/sessions/**/*.jsonl (cumulative counters per session file)

@dataclass
class CodexCounters:
    input: int = 0
    cached: int = 0
    cache_write: int = 0
    output: int = 0

    def __init__(self, d: Optional[dict] = None):
        d = d or {}
        self.input = jint(d.get("input_tokens"))
        self.cached = jint(d.get("cached_input_tokens"))
        self.cache_write = jint(d.get("cache_write_input_tokens"))
        self.output = jint(d.get("output_tokens"))

    def minus(self, other: "CodexCounters") -> Optional["CodexCounters"]:
        r = CodexCounters()
        r.input = self.input - other.input
        r.cached = self.cached - other.cached
        r.cache_write = self.cache_write - other.cache_write
        r.output = self.output - other.output
        if min(r.input, r.cached, r.cache_write, r.output) < 0:
            return None
        return r

    @property
    def usage(self) -> TokenUsage:
        """OpenAI counts cached tokens inside input_tokens, and reasoning
        inside output_tokens."""
        return TokenUsage(input=max(0, self.input - self.cached),
                          output=self.output, cache_read=self.cached,
                          cache_write=self.cache_write)


@dataclass
class CodexState:
    model: Optional[str] = None
    last: Optional[CodexCounters] = None


def codex(obj: dict, state: CodexState) -> Optional[UsageEvent]:
    """Codex session JSONL. `state` is mutated in place (cumulative counters)."""
    typ = obj.get("type")
    if not isinstance(typ, str):
        return None
    payload = jdict(obj.get("payload"))
    if payload is None:
        return None
    if typ == "turn_context":
        m = payload.get("model")
        if isinstance(m, str):
            state.model = m
        return None
    if not (typ == "event_msg" and payload.get("type") == "token_count"):
        return None
    info = jdict(payload.get("info"))
    if info is None:
        return None
    total = jdict(info.get("total_token_usage"))
    if total is None:
        return None
    ts = obj.get("timestamp")
    if not isinstance(ts, str):
        return None
    date = parse_iso(ts)
    if date is None:
        return None

    now = CodexCounters(total)
    if state.last is not None:
        d = now.minus(state.last)
        if d is not None:
            delta = d
        else:
            last = jdict(info.get("last_token_usage"))
            delta = CodexCounters(last) if last is not None else CodexCounters()
    else:
        delta = now
    state.last = now

    usage = delta.usage
    if usage.is_zero:
        return None
    return UsageEvent(source="codex", model=state.model or "unknown",
                      date=date, usage=usage)


# MARK: Gemini CLI — ~/.gemini/tmp/<project>/chats/session-*.jsonl

def gemini(obj: dict) -> Optional[UsageEvent]:
    if obj.get("type") != "gemini":
        return None
    t = jdict(obj.get("tokens"))
    if t is None:
        return None
    ts = obj.get("timestamp")
    if not isinstance(ts, str):
        return None
    date = parse_iso(ts)
    if date is None:
        return None
    cached = jint(t.get("cached"))
    # Gemini's prompt count includes cached tokens; thinking tokens bill as output.
    usage = TokenUsage(input=max(0, jint(t.get("input")) - cached),
                       output=jint(t.get("output")) + jint(t.get("thoughts")),
                       cache_read=cached)
    if usage.is_zero:
        return None
    gid = obj.get("id")
    key = f"gemini:{gid}" if isinstance(gid, str) else None
    model = obj.get("model") if isinstance(obj.get("model"), str) else "gemini"
    return UsageEvent(source="gemini", model=model, date=date,
                      usage=usage, dedupe_key=key)


# MARK: Cline / Roo Code — globalStorage/<ext>/tasks/<id>/ui_messages.json

def cline_task(messages: list, source: str, task_id: str) -> list:
    """Parse a whole `ui_messages.json` file into usage events."""
    out = []
    for m in messages:
        if not isinstance(m, dict):
            continue
        if m.get("say") != "api_req_started":
            continue
        text = m.get("text")
        if not isinstance(text, str):
            continue
        ts = jnum(m.get("ts"))
        if ts == 0:
            continue
        try:
            info = json.loads(text)
        except (ValueError, TypeError):
            continue
        if not isinstance(info, dict):
            continue
        cost = info.get("cost")
        logged_cost = float(cost) if isinstance(cost, (int, float)) and not isinstance(cost, bool) else None
        usage = TokenUsage(input=jint(info.get("tokensIn")),
                           output=jint(info.get("tokensOut")),
                           cache_read=jint(info.get("cacheReads")),
                           cache_write=jint(info.get("cacheWrites")),
                           logged_cost=logged_cost)
        if usage.is_zero:
            continue
        model = info.get("model") if isinstance(info.get("model"), str) else f"{source} (logged cost)"
        out.append(UsageEvent(
            source=source, model=model,
            date=datetime.fromtimestamp(ts / 1000, tz=timezone.utc),
            usage=usage,
            dedupe_key=f"{source}:{task_id}:{int(ts)}"))
    return out
