"""Quota/billing alerts — port of PhosphorCore/Alerts.swift.

`AlertEngine.evaluate` is pure; memory persists as JSON via
`support_file("alerts-memory.json")`.
"""
from __future__ import annotations

import json
import logging
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Optional

from ..fmt import parse_iso
from ..model import as_utc, utcnow
from ..paths import support_file
from .token_usage import DayKey, local_tz, resolve_tz

log = logging.getLogger("ai_usage_hud.core.alerts")

ALERTS_FILE = "alerts.json"
MEMORY_FILE = "alerts-memory.json"


@dataclass
class AlertSettings:
    warn_enabled: bool = True
    warn_at: float = 70.0            # percent used
    critical_enabled: bool = True
    critical_at: float = 90.0
    reset_enabled: bool = True
    # Only say a window reset if it had reached this much (a reset from 3 %
    # is not news).
    reset_from: float = 50.0
    bill_enabled: bool = True
    bill_days_before: int = 1
    credit_enabled: bool = True
    credit_days_before: int = 3

    # camelCase aliases matching the Swift field names.
    @property
    def warnEnabled(self): return self.warn_enabled  # noqa: N802
    @property
    def warnAt(self): return self.warn_at  # noqa: N802
    @property
    def criticalEnabled(self): return self.critical_enabled  # noqa: N802
    @property
    def criticalAt(self): return self.critical_at  # noqa: N802
    @property
    def resetEnabled(self): return self.reset_enabled  # noqa: N802
    @property
    def resetFrom(self): return self.reset_from  # noqa: N802
    @property
    def billEnabled(self): return self.bill_enabled  # noqa: N802
    @property
    def billDaysBefore(self): return self.bill_days_before  # noqa: N802
    @property
    def creditEnabled(self): return self.credit_enabled  # noqa: N802
    @property
    def creditDaysBefore(self): return self.credit_days_before  # noqa: N802

    @staticmethod
    def decode(data) -> "AlertSettings":
        """Missing keys keep their defaults, so an old or hand-written file
        still loads."""
        s = AlertSettings()
        try:
            o = json.loads(data.decode("utf-8") if isinstance(data, (bytes, bytearray)) else data)
        except (ValueError, TypeError):
            return s
        if not isinstance(o, dict):
            return s
        for k, attr in (("warnEnabled", "warn_enabled"), ("warnAt", "warn_at"),
                        ("criticalEnabled", "critical_enabled"), ("criticalAt", "critical_at"),
                        ("resetEnabled", "reset_enabled"), ("resetFrom", "reset_from"),
                        ("billEnabled", "bill_enabled"), ("creditEnabled", "credit_enabled")):
            if isinstance(o.get(k), bool):
                setattr(s, attr, o[k])
        for k, attr in (("warnAt", "warn_at"), ("criticalAt", "critical_at"),
                        ("resetFrom", "reset_from")):
            v = o.get(k)
            if isinstance(v, (int, float)) and not isinstance(v, bool):
                setattr(s, attr, float(v))
        for k, attr in (("billDaysBefore", "bill_days_before"),
                        ("creditDaysBefore", "credit_days_before")):
            v = o.get(k)
            if isinstance(v, (int, float)) and not isinstance(v, bool):
                setattr(s, attr, int(v))
        return s

    @staticmethod
    def load(path=None) -> "AlertSettings":
        from ..paths import config_file
        p = path or config_file(ALERTS_FILE)
        try:
            return AlertSettings.decode(p.read_bytes())
        except OSError:
            return AlertSettings()

    def to_dict(self) -> dict:
        return {
            "warnEnabled": self.warn_enabled, "warnAt": self.warn_at,
            "criticalEnabled": self.critical_enabled, "criticalAt": self.critical_at,
            "resetEnabled": self.reset_enabled, "resetFrom": self.reset_from,
            "billEnabled": self.bill_enabled, "billDaysBefore": self.bill_days_before,
            "creditEnabled": self.credit_enabled, "creditDaysBefore": self.credit_days_before,
        }


@dataclass
class QuotaReading:
    provider: str
    provider_name: str
    window: str
    used: float               # percent
    resets_at: Optional[datetime] = None

    @property
    def providerName(self): return self.provider_name  # noqa: N802
    @property
    def resetsAt(self): return self.resets_at  # noqa: N802

    @property
    def key(self) -> str:
        return f"{self.provider}.{self.window}"


@dataclass
class Credit:
    title: str
    amount: Optional[str]
    expires: datetime

    @property
    def expiresAt(self): return self.expires  # noqa: N802


@dataclass
class BillingReading:
    provider: str
    provider_name: str
    next_bill: Optional[datetime] = None
    price: Optional[str] = None
    credits: list = field(default_factory=list)   # [Credit]

    @property
    def providerName(self): return self.provider_name  # noqa: N802
    @property
    def nextBill(self): return self.next_bill  # noqa: N802


@dataclass
class UsageAlert:
    """kind: warning|critical|reset|bill|creditExpiry"""
    kind: str
    key: str
    title: str
    body: str


@dataclass
class AlertMemory:
    """What has already been said, so each alert fires once. Persisted
    between launches."""
    # key -> epoch seconds when sent
    sent: dict = field(default_factory=dict)
    # key -> last QuotaReading (serialized)
    last: dict = field(default_factory=dict)

    def to_dict(self) -> dict:
        return {
            "sent": {k: (v.timestamp() if isinstance(v, datetime) else v)
                     for k, v in self.sent.items()},
            "last": {k: _quota_to_dict(v) for k, v in self.last.items()},
        }

    @staticmethod
    def from_dict(d: dict) -> "AlertMemory":
        m = AlertMemory()
        for k, v in (d.get("sent") or {}).items():
            if isinstance(v, (int, float)):
                m.sent[k] = datetime.fromtimestamp(v, tz=timezone.utc)
            elif isinstance(v, str):
                dt = parse_iso(v)
                if dt:
                    m.sent[k] = as_utc(dt)
        for k, v in (d.get("last") or {}).items():
            q = _quota_from_dict(v)
            if q:
                m.last[k] = q
        return m

    @staticmethod
    def load(path=None) -> "AlertMemory":
        p = path or support_file(MEMORY_FILE)
        try:
            return AlertMemory.from_dict(json.loads(p.read_text(encoding="utf-8")))
        except (OSError, ValueError):
            return AlertMemory()

    def save(self, path=None) -> None:
        p = path or support_file(MEMORY_FILE)
        try:
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(json.dumps(self.to_dict(), ensure_ascii=False),
                         encoding="utf-8")
        except OSError as e:
            log.warning("could not save alert memory: %s", e)


def _quota_to_dict(q: QuotaReading) -> dict:
    return {"provider": q.provider, "providerName": q.provider_name,
            "window": q.window, "used": q.used,
            "resetsAt": q.resets_at.timestamp() if q.resets_at else None}


def _quota_from_dict(d: dict) -> Optional[QuotaReading]:
    if not isinstance(d, dict):
        return None
    rt = d.get("resetsAt")
    resets = None
    if isinstance(rt, (int, float)):
        resets = datetime.fromtimestamp(rt, tz=timezone.utc)
    elif isinstance(rt, str):
        resets = as_utc(parse_iso(rt))
    return QuotaReading(provider=d.get("provider", ""),
                        provider_name=d.get("providerName") or d.get("provider_name", ""),
                        window=d.get("window", ""), used=float(d.get("used", 0)),
                        resets_at=resets)


class AlertEngine:
    @staticmethod
    def bucket(d: Optional[datetime]) -> str:
        return str(int(as_utc(d).timestamp() / 3600)) if d else "x"

    @staticmethod
    def countdown(d: datetime, now: datetime) -> str:
        s = max(0, int((as_utc(d) - as_utc(now)).total_seconds()))
        days = s // 86_400
        h = (s % 86_400) // 3600
        m = (s % 3600) // 60
        if days > 0:
            return f"{days}d {h}h"
        if h > 0:
            return f"{h}h {m}m"
        return f"{m}m"

    @staticmethod
    def relative_day(d: datetime, now: datetime, tz=None) -> str:
        tz = resolve_tz(tz)
        n = as_utc(now).astimezone(tz)
        t = as_utc(d).astimezone(tz)
        days = (t.date() - n.date()).days
        if days == 0:
            return "today"
        if days == 1:
            return "tomorrow"
        return f"in {days} days"

    @staticmethod
    def evaluate(quotas: list, bills: list, settings: AlertSettings,
                 memory: AlertMemory, now: Optional[datetime] = None,
                 tz=None) -> list:
        """Port of `AlertEngine.evaluate`. Mutates `memory`; returns fired
        alerts (each fires once per key)."""
        now = as_utc(now) or utcnow()
        tz = resolve_tz(tz)
        s = settings
        out = []

        def fire(a: UsageAlert) -> None:
            if a.key in memory.sent:
                return
            memory.sent[a.key] = now
            out.append(a)

        for q in quotas:
            qr = q if isinstance(q, QuotaReading) else _quota_from_dict(q)
            if qr is None:
                continue
            prev = memory.last.get(qr.key)
            cycle = AlertEngine.bucket(as_utc(qr.resets_at))
            reset_in = (f" Resets in {AlertEngine.countdown(qr.resets_at, now)}."
                        if qr.resets_at else "")
            if s.critical_enabled and qr.used >= s.critical_at:
                fire(UsageAlert(kind="critical", key=f"crit.{qr.key}.{cycle}",
                                title=f"{qr.provider_name} {qr.window} at {int(qr.used)}%",
                                body=f"Critical (≥{int(s.critical_at)}%).{reset_in}"))
                # don't also warn
                memory.sent.setdefault(f"warn.{qr.key}.{cycle}", now)
            elif s.warn_enabled and qr.used >= s.warn_at:
                fire(UsageAlert(kind="warning", key=f"warn.{qr.key}.{cycle}",
                                title=f"{qr.provider_name} {qr.window} at {int(qr.used)}%",
                                body=f"Passed {int(s.warn_at)}%.{reset_in}"))
            if s.reset_enabled and prev is not None and prev.used >= s.reset_from \
                    and qr.used < prev.used:
                passed_reset = prev.resets_at is not None and now >= as_utc(prev.resets_at)
                big_drop = prev.used - qr.used >= 40 and qr.used <= 10
                if passed_reset or big_drop:
                    fire(UsageAlert(kind="reset",
                                    key=f"reset.{qr.key}.{AlertEngine.bucket(as_utc(prev.resets_at))}.{int(prev.used)}",
                                    title=f"{qr.provider_name} {qr.window} reset",
                                    body=f"Back to {int(qr.used)}% used (was {int(prev.used)}%)."))
            memory.last[qr.key] = qr

        for b in bills:
            br = b if isinstance(b, BillingReading) else _billing_from_dict(b)
            if br is None:
                continue
            if s.bill_enabled and br.next_bill is not None:
                bill = as_utc(br.next_bill)
                left = (bill - now).total_seconds()
                if 0 < left <= s.bill_days_before * 86_400:
                    fire(UsageAlert(kind="bill",
                                    key=f"bill.{br.provider}.{DayKey.of(bill, tz)}",
                                    title=f"{br.provider_name} bills {AlertEngine.relative_day(bill, now, tz)}",
                                    body=f"Renews at {br.price}." if br.price else "Subscription renews."))
            if not s.credit_enabled:
                continue
            for c in br.credits:
                exp = as_utc(c.expires)
                left = (exp - now).total_seconds()
                if 0 < left <= s.credit_days_before * 86_400:
                    amt = f" {c.amount}" if c.amount else ""
                    fire(UsageAlert(kind="creditExpiry",
                                    key=f"credit.{br.provider}.{c.title}.{DayKey.of(exp, tz)}",
                                    title=f"{br.provider_name}: {c.title}{amt} expires {AlertEngine.relative_day(exp, now, tz)}",
                                    body=f"Use it before {AlertEngine.countdown(exp, now)} runs out."))

        # forget alerts older than 40 days
        horizon = now - timedelta(days=40)
        memory.sent = {k: v for k, v in memory.sent.items()
                       if as_utc(v) >= horizon}
        return out


def _billing_from_dict(d: dict) -> Optional[BillingReading]:
    if not isinstance(d, dict):
        return None
    nb = d.get("nextBill") or d.get("next_bill")
    next_bill = as_utc(parse_iso(nb)) if isinstance(nb, str) else (
        datetime.fromtimestamp(nb, tz=timezone.utc) if isinstance(nb, (int, float)) else None)
    credits = []
    for c in d.get("credits") or []:
        if not isinstance(c, dict):
            continue
        ex = c.get("expires")
        exp = as_utc(parse_iso(ex)) if isinstance(ex, str) else (
            datetime.fromtimestamp(ex, tz=timezone.utc) if isinstance(ex, (int, float)) else None)
        if exp is None:
            continue
        credits.append(Credit(title=c.get("title", ""), amount=c.get("amount"),
                              expires=exp))
    return BillingReading(provider=d.get("provider", ""),
                          provider_name=d.get("providerName") or d.get("provider_name", ""),
                          next_bill=next_bill, price=d.get("price"), credits=credits)
