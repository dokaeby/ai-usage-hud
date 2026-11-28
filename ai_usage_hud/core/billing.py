"""Billing-screen readings & calendar export — port of PhosphorCore/Billing.swift.

`EventsExport.build` writes `config_file("events-export.json")`: dates other
apps (e.g. a calendar) can show.
"""
from __future__ import annotations

import json
import logging
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Optional

from ..fmt import parse_iso
from ..model import as_utc, utcnow
from ..paths import config_file
from .alerts import BillingReading, Credit
from .token_usage import DayKey, resolve_tz

log = logging.getLogger("ai_usage_hud.core.billing")

EXPORT_FILE = "events-export.json"


# ---------------------------------------------------------------------------
# Staleness
# ---------------------------------------------------------------------------

class Staleness:
    """When a reading copied from a billing screen can't be trusted any more."""
    MAX_AGE_DAYS = 30

    @staticmethod
    def reasons(next_bill: Optional[datetime], checked_at: Optional[datetime],
                now: Optional[datetime] = None,
                max_age_days: int = MAX_AGE_DAYS) -> list:
        now = as_utc(now) or utcnow()
        out = []
        nb = as_utc(next_bill)
        ca = as_utc(checked_at)
        if nb is not None and nb < now:
            out.append(("billDatePassed", nb))
        if ca is not None:
            days = int((now - ca).total_seconds() / 86_400)
            if days > max_age_days:
                out.append(("old", days))
        else:
            out.append(("unknownAge", None))
        return out

    @staticmethod
    def _text(r) -> str:
        kind, val = r
        if kind == "billDatePassed":
            # en_US_POSIX "MMM d", e.g. "Nov 30"
            return f"next bill ({_MONTHS[val.month - 1]} {val.day}) has passed"
        if kind == "old":
            return f"read {val} days ago"
        return "no check date"

    @staticmethod
    def summary(reasons: list) -> Optional[str]:
        """"Needs refresh: next bill (Nov 30) has passed · read 41 days ago",
        or None when fresh."""
        if not reasons:
            return None
        return "Needs refresh: " + " · ".join(Staleness._text(r) for r in reasons)


# ---------------------------------------------------------------------------
# EventsExport
# ---------------------------------------------------------------------------

@dataclass
class ExportEvent:
    id: str
    kind: str            # "bill" | "credit-expiry"
    provider: str
    provider_name: str
    title: str
    date: str            # ISO 8601
    all_day: bool
    amount: Optional[str] = None
    source: Optional[str] = None
    checked_at: Optional[str] = None
    stale: bool = False

    @property
    def providerName(self): return self.provider_name  # noqa: N802
    @property
    def allDay(self): return self.all_day  # noqa: N802
    @property
    def checkedAt(self): return self.checked_at  # noqa: N802

    def to_dict(self) -> dict:
        return {"id": self.id, "kind": self.kind, "provider": self.provider,
                "providerName": self.provider_name, "title": self.title,
                "date": self.date, "allDay": self.all_day, "amount": self.amount,
                "source": self.source, "checkedAt": self.checked_at,
                "stale": self.stale}


@dataclass
class EventsExport:
    generated_at: str
    events: list = field(default_factory=list)   # [ExportEvent]
    version: int = 1
    generator: str = "Phosphor"

    @property
    def generatedAt(self): return self.generated_at  # noqa: N802

    def to_dict(self) -> dict:
        return {"version": self.version, "generator": self.generator,
                "generatedAt": self.generated_at,
                "events": [e.to_dict() for e in self.events]}

    def encoded(self) -> bytes:
        return json.dumps(self.to_dict(), ensure_ascii=False, indent=2,
                          sort_keys=True).encode("utf-8")

    def write(self, path=None) -> None:
        p = path or config_file(EXPORT_FILE)
        try:
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_bytes(self.encoded())
        except OSError as e:
            log.warning("could not write events export: %s", e)


@dataclass
class ExportInput:
    provider: str
    provider_name: str
    next_bill: Optional[datetime] = None
    price: Optional[str] = None
    credits: list = field(default_factory=list)   # [Credit]
    source: Optional[str] = None
    checked_at: Optional[datetime] = None

    @property
    def providerName(self): return self.provider_name  # noqa: N802
    @property
    def nextBill(self): return self.next_bill  # noqa: N802
    @property
    def checkedAt(self): return self.checked_at  # noqa: N802


def _iso_with_offset(dt: datetime, tz=None) -> str:
    """ISO 8601 with offset, matching ISO8601DateFormatter .withInternetDateTime
    rendered in `tz`."""
    dt = as_utc(dt)
    if tz is not None:
        dt = dt.astimezone(tz)
    return dt.isoformat(timespec="seconds")


def build(inputs: list, now: Optional[datetime] = None,
          tz=None) -> EventsExport:
    """Upcoming bills and credit expiries only (past dates are dropped),
    soonest first."""
    now = as_utc(now) or utcnow()
    tz = resolve_tz(tz)
    events = []  # (sort_dt, ExportEvent)
    for i in inputs:
        inp = i if isinstance(i, ExportInput) else _input_from_billing(i)
        stale = len(Staleness.reasons(None, inp.checked_at, now=now)) > 0
        checked = _iso_with_offset(inp.checked_at, tz) if inp.checked_at else None
        nb = as_utc(inp.next_bill)
        if nb is not None and nb >= now - _ONE_DAY:
            day = DayKey.of(nb, tz)
            price_part = f" · {inp.price}" if inp.price else ""
            events.append((nb, ExportEvent(
                id=f"phosphor.bill.{inp.provider}.{day}", kind="bill",
                provider=inp.provider, provider_name=inp.provider_name,
                title=f"{inp.provider_name} renews{price_part}",
                date=_iso_with_offset(nb, tz), all_day=True, amount=inp.price,
                source=inp.source, checked_at=checked, stale=stale)))
        for c in inp.credits:
            exp = as_utc(c.expires)
            if exp is None or exp < now:
                continue
            amt = f" {c.amount}" if c.amount else ""
            day = DayKey.of(exp, tz)
            events.append((exp, ExportEvent(
                id=f"phosphor.credit.{inp.provider}.{c.title}.{day}",
                kind="credit-expiry", provider=inp.provider,
                provider_name=inp.provider_name,
                title=f"{inp.provider_name}: {c.title}{amt} expires",
                date=_iso_with_offset(exp, tz), all_day=False, amount=c.amount,
                source=inp.source, checked_at=checked, stale=stale)))
    events.sort(key=lambda t: (t[0], t[1].id))
    return EventsExport(generated_at=_iso_with_offset(now, tz),
                        events=[e for _, e in events])


def _input_from_billing(b) -> ExportInput:
    """Accept a BillingReading-like object."""
    return ExportInput(provider=b.provider,
                       provider_name=b.provider_name,
                       next_bill=b.next_bill, price=b.price,
                       credits=b.credits, source=None, checked_at=None)


_ONE_DAY = timedelta(days=1)
_MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun",
           "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]


# Swift-style access: EventsExport.build(inputs, now, tz)
EventsExport.build = staticmethod(build)
