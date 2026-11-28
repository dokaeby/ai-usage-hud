"""Plan, price, next bill and reset/refill credits — port of Accounts.swift.

Every value comes from the service itself (its API or the official app's
own local cache). A value it couldn't read carries the reason instead and
is never guessed or typed in.

Values read from each service's own settings/billing screen are saved to
`config_file("billing-screens.json")`:

    {"claude": {"checkedAt": "2026-11-26T08:10:00+09:00",
                "source": "https://claude.ai/settings/billing",
                "plan": "Max 20x", "monthlyPrice": 290000, "currency": "KRW",
                "nextBill": "2026-12-27",
                "credits": [{"title": "Full reset", "amount": "×1",
                             "expires": "2026-12-11T07:00:00+09:00"}]}}
"""
from __future__ import annotations

import json
import logging
import re
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Optional

from . import auth_refresh
from .core.alerts import Credit
from .core.billing import Staleness
from .core.catalog import DataSource, ProviderCatalog
from .fmt import _compact, date as fmt_date, num
from .model import ProviderInfo, as_utc, provider_info_lookup, utcnow
from .paths import config_file, support_file
from .providers import shell
from .providers.claude import ClaudeSource
from .providers.http_util import http_json

_log = logging.getLogger("ai_usage_hud.accounts")

SCREENS_FILE = "billing-screens.json"


# ---------------------------------------------------------------------------
# Data types
# ---------------------------------------------------------------------------

@dataclass
class CreditInfo:
    """One reset or refill credit the service says you hold."""
    title: str
    amount: str
    expires: Optional[datetime] = None


@dataclass
class AccountInfo:
    """What Phosphor could read about a subscription."""
    source: str
    plan: Optional[str] = None
    plan_note: Optional[str] = None
    monthly_price: Optional[float] = None
    currency: str = "USD"
    price_note: Optional[str] = None
    next_bill: Optional[datetime] = None
    bill_note: Optional[str] = None
    credits: list = field(default_factory=list)       # [CreditInfo]
    credits_note: Optional[str] = None
    from_screen: set = field(default_factory=set)
    plan_overridden: bool = False
    screen_source: Optional[str] = None
    screen_checked_at: Optional[datetime] = None
    stale_reasons: list = field(default_factory=list)

    # camelCase aliases matching the Swift field names.
    @property
    def planNote(self): return self.plan_note  # noqa: N802
    @property
    def monthlyPrice(self): return self.monthly_price  # noqa: N802
    @property
    def priceNote(self): return self.price_note  # noqa: N802
    @property
    def nextBill(self): return self.next_bill  # noqa: N802
    @property
    def billNote(self): return self.bill_note  # noqa: N802
    @property
    def creditsNote(self): return self.credits_note  # noqa: N802
    @property
    def fromScreen(self): return self.from_screen  # noqa: N802
    @property
    def screenSource(self): return self.screen_source  # noqa: N802
    @property
    def screenCheckedAt(self): return self.screen_checked_at  # noqa: N802

    @property
    def staleText(self) -> Optional[str]:
        return Staleness.summary(self.stale_reasons)

    @property
    def stale_text(self) -> Optional[str]:
        return self.staleText


# ---------------------------------------------------------------------------
# ScreenReadings
# ---------------------------------------------------------------------------

def _screens_file() -> Path:
    return config_file(SCREENS_FILE)


def _read_json(path: Path) -> Optional[dict]:
    try:
        obj = json.loads(path.read_text(encoding="utf-8"))
        return obj if isinstance(obj, dict) else None
    except (OSError, ValueError):
        return None


def screen_date(v) -> Optional[datetime]:
    """ISO date-time, or a plain "2026-12-27" (local midnight, tz-aware)."""
    if isinstance(v, str) and len(v) == 10:
        try:
            return datetime.strptime(v, "%Y-%m-%d").astimezone()
        except ValueError:
            return None
    return fmt_date(v)


def screen_readings_all() -> dict:
    obj = _read_json(_screens_file())
    return obj if isinstance(obj, dict) else {}


def _screen_merge(a: AccountInfo, r: Optional[dict]) -> None:
    if not isinstance(r, dict):
        return
    checked = screen_date(r.get("checkedAt"))
    if checked is None:
        return
    used = False
    override = set(r.get("override") or [])
    plan = r.get("plan")
    if (a.plan is None or "plan" in override) and isinstance(plan, str) \
            and plan:
        a.plan = plan
        a.from_screen.add("plan")
        used = True
        if "plan" in override:
            a.plan_overridden = True
    price = num(r.get("monthlyPrice"))
    if (a.monthly_price is None or "monthlyPrice" in override) and price is not None:
        a.monthly_price = price
        cur = r.get("currency")
        a.currency = (cur if isinstance(cur, str) else a.currency).upper()
        a.from_screen.add("price")
        used = True
    bill = screen_date(r.get("nextBill"))
    if (a.next_bill is None or "nextBill" in override) and bill is not None:
        a.next_bill = bill
        a.from_screen.add("bill")
        used = True
    have = {c.title for c in a.credits}
    for c in r.get("credits") or []:
        if not isinstance(c, dict):
            continue
        title = c.get("title")
        if not isinstance(title, str) or title in have:
            continue
        exp = screen_date(c.get("expires"))
        if exp is not None and as_utc(exp) < utcnow():
            continue
        amount = c.get("amount")
        a.credits.append(CreditInfo(title=title,
                                    amount=amount if isinstance(amount, str) else "",
                                    expires=exp))
        a.from_screen.add("credits")
        used = True
    if used:
        src = r.get("source")
        a.screen_source = src if isinstance(src, str) else None
        a.screen_checked_at = checked
        # Only a date that came from the screen can go stale; one the
        # service reports is live.
        a.stale_reasons = Staleness.reasons(
            next_bill=a.next_bill if "bill" in a.from_screen else None,
            checked_at=checked)


def fetch_account(pid: str, claude: ClaudeSource,
                  prefs=None) -> Optional[AccountInfo]:
    """Port of `Accounts.fetch`."""
    a = _fetch_service(pid, claude, prefs)
    if a is None:
        return None
    _screen_merge(a, screen_readings_all().get(pid))
    return a


def _fetch_service(pid: str, claude: ClaudeSource, prefs) -> Optional[AccountInfo]:
    if pid == "claude":
        return _claude_info(claude, prefs)
    if pid == "codex":
        return _codex_info()
    if pid == "grok":
        return _grok_info()
    if pid == "grokbot":
        return _grokbot_info()
    if pid == "copilot":
        return _copilot_info()
    if pid == "antigravity":
        return _antigravity_info()
    if pid == "muse":
        return _muse_info()
    # Catalog providers and extra accounts: the service gives Phosphor
    # nothing about the subscription, so anything shown comes from
    # billing-screens.json under this id.
    base = pid.split("@", 1)[0]
    spec = ProviderCatalog.spec(base)
    screens = screen_readings_all()
    if spec is None or not (
            DataSource.BILLING_SCREEN in spec.sources or screens.get(pid) is not None):
        return None
    a = AccountInfo(
        source="extra account (accounts.json)" if "@" in pid
        else f"{spec.name}: no account API")
    hint = (f" · read it from {spec.billing_url} into billing-screens.json"
            if spec.billing_url else "")
    a.plan_note = "Not reported" + hint
    a.price_note = "Not reported"
    a.bill_note = "Not reported"
    a.credits_note = None
    return a


# ---------------------------------------------------------------------------
# Claude Code — its own config cache (~/.claude.json, no secrets in it)
# ---------------------------------------------------------------------------

def _claude_info(claude: ClaudeSource, prefs) -> AccountInfo:
    a = AccountInfo(source="Claude Code's account cache (~/.claude.json)")
    cfg = _read_json(Path.home() / ".claude.json") or {}
    acct = cfg.get("oauthAccount") if isinstance(cfg.get("oauthAccount"), dict) else {}
    org_type = acct.get("organizationType")
    if isinstance(org_type, str) and org_type:
        plan = org_type.replace("claude_", "").capitalize()
        tier = acct.get("organizationRateLimitTier")
        if isinstance(tier, str):
            m = re.search(r"(\d+)x$", tier)
            if m:
                plan += " " + m.group(1) + "x"
        a.plan = plan
    else:
        a.plan_note = "Claude Code hasn't cached the plan"
    billing = acct.get("billingType")
    via_apple = billing == "apple_subscription"
    a.price_note = ("Billed by Apple; Claude doesn't report the price" if via_apple
                    else "Claude doesn't report the price to Claude Code")
    a.bill_note = ("Billed by Apple; Claude doesn't report the date" if via_apple
                   else "Claude doesn't report the billing date to Claude Code")
    notes = []
    if acct.get("hasExtraUsageEnabled") is False:
        notes.append("Extra usage is off")
    passes_cache = cfg.get("passesEligibilityCache")
    if isinstance(passes_cache, dict):
        for v in passes_cache.values():
            if isinstance(v, dict):
                left = num(v.get("remaining_passes"))
                if left is not None and left > 0:
                    a.credits.append(CreditInfo(title="Guest passes",
                                                amount=f"×{int(left)}"))
                    break
    if prefs is not None and getattr(prefs, "claude_reset_credits", False):
        try:
            a.credits += list(claude.reset_credits())
        except Exception as e:  # noqa: BLE001
            notes.append(f"Reset credits: couldn't read ({e})")
    else:
        notes.append("Reset credits: off. Claude Code doesn't expose them; "
                     "reading them uses your Claude login outside Claude Code "
                     "(Providers menu)")
    a.credits_note = " · ".join(notes) if notes else None
    return a


# ---------------------------------------------------------------------------
# Codex — the ChatGPT account endpoints Codex's login already reaches
# ---------------------------------------------------------------------------

def _short_date(d: datetime) -> str:
    months = ["Jan", "Feb", "Mar", "Apr", "May", "Jun",
              "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]
    return f"{months[d.month - 1]} {d.day} {d.hour:02d}:{d.minute:02d}"


def _money(v: float, currency: str) -> str:
    """"$200", "$19.99", "₩290,000": whole amounts without decimals, other
    currencies by code."""
    if currency == "USD":
        return f"${v:,.0f}" if v == round(v) else f"${v:,.2f}"
    if currency == "KRW":
        return f"₩{v:,.0f}"
    dec = 0 if v == round(v) else 2
    return f"{v:,.{dec}f} {currency}"


def _codex_info() -> AccountInfo:
    a = AccountInfo(source="ChatGPT account (Codex login)")
    home = Path.home() / ".codex"
    try:
        creds = auth_refresh.shared().codex_access(home=home)
    except Exception:  # noqa: BLE001
        a.plan_note = "Codex not logged in with ChatGPT"
        return a
    account = creds.account_id

    def get(path: str) -> dict:
        def request(access):
            return {"Authorization": f"Bearer {access.token}",
                    **({"ChatGPT-Account-Id": access.account_id}
                       if access.account_id else {}),
                    "User-Agent": "phosphor-hud/0.2"}
        url = "https://chatgpt.com/backend-api/" + path
        try:
            return http_json(url, headers=request(creds))
        except Exception as e:
            if getattr(e, "kind", None) != "expired":
                raise
            fresh = auth_refresh.shared().codex_access(home=home, force=True)
            return http_json(url, headers=request(fresh))

    plan_key = None
    try:
        sub = get(f"subscriptions?account_id={account or ''}")
        ent = sub.get("entitlement") if isinstance(sub.get("entitlement"), dict) else {}
        plan_type = sub.get("plan_type")
        sub_plan = ent.get("subscription_plan")
        if isinstance(sub_plan, str) and sub_plan:
            plan_key = (sub_plan[7:] if sub_plan.startswith("chatgpt")
                        else sub_plan)
        elif isinstance(plan_type, str):
            plan_key = plan_type
        if isinstance(plan_type, str) and plan_type:
            a.plan = "ChatGPT " + plan_type.capitalize()
        elif isinstance(sub_plan, str) and sub_plan:
            a.plan = sub_plan
        cur = ent.get("billing_currency") or sub.get("billing_currency")
        a.currency = (cur if isinstance(cur, str) else "USD").upper()
        will_renew = sub.get("will_renew")
        will_renew = will_renew if isinstance(will_renew, bool) else True
        cancels = fmt_date(ent.get("cancels_at"))
        renews = fmt_date(ent.get("renews_at")) or fmt_date(sub.get("active_until"))
        if cancels is not None:
            a.bill_note = f"Cancels {_short_date(cancels)}; no next bill"
        elif will_renew and renews is not None:
            a.next_bill = renews
        else:
            a.bill_note = "Not set to renew"
        period = ent.get("billing_period") or sub.get("billing_period")
        discounts = ent.get("applied_discounts")
        discounted = isinstance(ent.get("discount"), dict) or (
            isinstance(discounts, list) and len(discounts) > 0)
        if ent.get("is_active_subscription_gratis") is True:
            a.monthly_price = 0.0
        elif plan_key:
            prices = get(f"checkout_pricing_config/configs/{a.currency}")
            cc = prices.get("currency_config")
            cfg = (cc.get(plan_key) if isinstance(cc, dict)
                   and isinstance(cc.get(plan_key), dict) else None)
            month = cfg.get("month") if cfg else None
            amt = num(month.get("amount")) if isinstance(month, dict) else None
            if period == "monthly" and amt is not None:
                if discounted:
                    a.price_note = ("A discount applies; ChatGPT doesn't report "
                                    "the discounted price")
                else:
                    a.monthly_price = amt
            else:
                a.price_note = ("ChatGPT lists no monthly price for this plan "
                                f"({period or 'unknown period'})")
    except Exception as e:  # noqa: BLE001
        a.plan_note = a.plan_note or f"Couldn't read the subscription ({e})"
        a.price_note = a.price_note or "Couldn't read"
        a.bill_note = a.bill_note or "Couldn't read"

    try:
        r = get("wham/rate-limit-reset-credits")
        for c in r.get("credits") or []:
            if not isinstance(c, dict) or c.get("status") != "available":
                continue
            title = c.get("title")
            a.credits.append(CreditInfo(
                title=title if isinstance(title, str) and title else "Reset",
                amount="×1", expires=fmt_date(c.get("expires_at"))))
        if not a.credits:
            a.credits_note = "No reset credits"
    except Exception as e:  # noqa: BLE001
        a.credits_note = f"Reset credits: couldn't read ({e})"

    try:
        usage = get("wham/usage")
        credits = usage.get("credits") if isinstance(usage.get("credits"), dict) else {}
        bal = num(credits.get("balance"))
        if credits.get("has_credits") is True and bal is not None and bal > 0:
            a.credits.append(CreditInfo(title="Usage credits",
                                        amount=f"{_compact(bal)} left"))
    except Exception:  # noqa: BLE001
        pass
    return a


# ---------------------------------------------------------------------------
# Grok CLI / Grok Bot / Copilot / Antigravity / Muse
# ---------------------------------------------------------------------------

def _grok_info() -> AccountInfo:
    a = AccountInfo(source="Grok CLI billing")
    a.plan_note = "Shown on the row when the Grok CLI login is valid"
    a.price_note = "Grok CLI doesn't report the price"
    a.bill_note = "Grok CLI doesn't report the billing date"
    a.credits_note = "Grok CLI doesn't report reset credits"
    return a


def _grokbot_info() -> AccountInfo:
    from .providers import grokbot as grokbot_mod
    a = AccountInfo(source="Grok Bot app's usage cache")
    file = grokbot_mod.GrokBotSource.usage_file()
    obj = _read_json(file) if file else None
    usage = None
    if isinstance(obj, dict):
        value = obj.get("value")
        if isinstance(value, dict):
            reading = value.get("reading")
            if isinstance(reading, dict) and isinstance(reading.get("usage"), dict):
                usage = reading["usage"]
    if usage is None:
        a.plan_note = "Open Grok Bot once to load it"
        return a
    label = usage.get("grokPlanLabel")
    plan = label if isinstance(label, str) and label else "Grok Bot"
    if usage.get("isSandTrial") is True:
        plan += " (trial)"
    a.plan = plan
    a.price_note = "The Grok Bot app doesn't keep the price on this Mac"
    a.bill_note = "The Grok Bot app doesn't keep the billing date on this Mac"
    od = usage.get("onDemand")
    limit = num(od.get("limitCents")) if isinstance(od, dict) else None
    if limit is not None and limit > 0:
        used = num(od.get("usedCents")) or 0.0
        left = max(0.0, limit - used) / 100
        a.credits.append(CreditInfo(
            title="Extra usage credit",
            amount=f"{_money(left, 'USD')} of {_money(limit / 100, 'USD')} left"))
    else:
        a.credits_note = "No extra credit"
    return a


def _copilot_info() -> AccountInfo:
    a = AccountInfo(source="GitHub Copilot account")
    gh = shell.which("gh")
    token = ""
    if gh:
        try:
            token = shell.run([gh, "auth", "token"], timeout=10).stdout.strip()
        except Exception:  # noqa: BLE001
            token = ""
    if not gh or not token:
        a.plan_note = "GitHub CLI not logged in"
        return a
    try:
        obj = http_json("https://api.github.com/copilot_internal/user",
                        headers={"Authorization": f"token {token}",
                                 "User-Agent": "phosphor-hud"})
    except Exception:  # noqa: BLE001
        a.plan_note = "Couldn't read"
        return a
    sku = obj.get("access_type_sku")
    sku = sku if isinstance(sku, str) else ""
    free = sku.lower().startswith("free")
    if free:
        a.plan = "Copilot Free"
    elif sku:
        a.plan = sku
    else:
        cp = obj.get("copilot_plan")
        a.plan = cp.capitalize() if isinstance(cp, str) and cp else None
    if free:
        a.monthly_price = 0.0
        a.bill_note = "Free plan, no bill"
    else:
        a.price_note = "GitHub doesn't report the price here"
        a.bill_note = "GitHub doesn't report the billing date here"
    snaps = obj.get("quota_snapshots")
    premium = (snaps.get("premium_interactions")
               if isinstance(snaps, dict) else None)
    ent = num(premium.get("entitlement")) if isinstance(premium, dict) else None
    if ent is not None and ent > 0:
        left = num(premium.get("remaining")) or 0.0
        a.credits.append(CreditInfo(
            title="Premium requests",
            amount=f"{int(left)} of {int(ent)} left",
            expires=fmt_date(obj.get("quota_reset_date_utc"))))
    else:
        a.credits_note = "No premium requests on this plan"
    return a


def _antigravity_info() -> AccountInfo:
    a = AccountInfo(source="agy /usage")
    a.plan_note = "agy reports limits only, not the plan"
    a.price_note = "Not reported by agy"
    a.bill_note = "Not reported by agy"
    a.credits_note = (
        "Not reported by agy. agy /usage is Antigravity's own quota only: "
        "Gemini app (web) chat, image and Veo quotas, Google AI credits "
        "(Flow/Whisk), Gemini CLI and the AI Studio API are tracked "
        "separately (Providers → More Providers)")
    return a


def _muse_info() -> AccountInfo:
    a = AccountInfo(source="muse usage --json")
    bin_ = shell.which("muse")
    obj = None
    if bin_:
        try:
            raw = shell.run([bin_, "usage", "--json"], timeout=25).stdout
            parsed = json.loads(raw)
            if isinstance(parsed, dict):
                obj = parsed
        except Exception:  # noqa: BLE001
            obj = None
    if obj is None:
        a.plan_note = "Muse CLI not available"
        return a
    allowance = obj.get("allowance")
    if isinstance(allowance, dict):
        tier = allowance.get("tier")
        a.plan = tier if isinstance(tier, str) else None
        a.price_note = "Muse doesn't report the price"
        a.bill_note = "Muse doesn't report the billing date"
    else:
        a.plan = "No subscription"
        a.price_note = "No subscription"
        a.bill_note = "No subscription"
    a.credits_note = "Muse doesn't report reset credits"
    return a
