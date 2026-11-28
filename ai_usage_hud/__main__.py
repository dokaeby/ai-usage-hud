"""`python -m ai_usage_hud` — entry point.

GUI flags (--demo, --detect, --scan-logs, --export-themes, --fetch-logos,
--stage, PHOSPHOR_CYCLE/AI_USAGE_HUD_CYCLE) are handled by ui.app.
This module keeps the fast headless paths: --check and --account.
"""
from __future__ import annotations

import logging
import sys

from .log import setup as log_setup


def _check(pid: str) -> int:
    """Fetch one provider; print '✓ …' or '✗ …'. Exit 0 when connected."""
    from .model import provider_info_lookup
    from .prefs import Prefs
    from .providers import (antigravity as antigravity_mod,
                            claude as claude_mod, codex as codex_mod,
                            copilot as copilot_mod, grok as grok_mod,
                            grokbot as grokbot_mod, muse as muse_mod)
    from .store import _as_list

    name = provider_info_lookup(pid).name
    prefs = Prefs()
    src = {
        "claude": claude_mod.ClaudeSource(prefs=prefs),
        "codex": codex_mod.CodexSource(prefs=prefs),
        "antigravity": antigravity_mod.AntigravitySource(prefs=prefs),
        "grok": grok_mod.GrokSource(prefs=prefs),
        "copilot": copilot_mod.CopilotSource(prefs=prefs),
        "muse": muse_mod.MuseSource(prefs=prefs),
        "grokbot": grokbot_mod.GrokBotSource(prefs=prefs),
    }.get(pid.split("@", 1)[0])
    if src is None:
        print(f"✗ {name}: no reader")
        return 1
    snaps = _as_list(src.fetch())
    snap = snaps[0] if snaps else None
    if snap is not None and snap.is_connected:
        print(f"✓ {name} connected")
        return 0
    msg = snap.state.message if snap is not None else "no answer"
    print(f"✗ {name}: {msg}")
    return 1


def _account(pid: str) -> int:
    """Print plan / monthly price / next bill / credits for a provider."""
    from .accounts import fetch_account
    from .model import provider_info_lookup
    from .prefs import Prefs
    from .providers.claude import ClaudeSource

    prefs = Prefs()
    claude = ClaudeSource(prefs=prefs)
    info = fetch_account(pid, claude=claude, prefs=prefs)
    if info is None:
        print(f"✗ {pid}: no account info")
        return 1
    print(provider_info_lookup(pid).name)
    print(f"  plan:        {info.plan or '—'}")
    if info.monthly_price is not None:
        cur = info.currency or "USD"
        print(f"  monthly:     {info.monthly_price:g} {cur}"
              + (f" ({info.price_note})" if info.price_note else ""))
    if info.next_bill is not None:
        print(f"  next bill:   {info.next_bill:%Y-%m-%d}"
              + (f" ({info.bill_note})" if info.bill_note else ""))
    for c in info.credits or []:
        amt = f" {c.amount}" if getattr(c, "amount", None) else ""
        exp = f" until {c.expires:%Y-%m-%d}" if getattr(c, "expires", None) else ""
        print(f"  credit:      {c.title}{amt}{exp}")
    if info.stale_text:
        print(f"  note:        {info.stale_text}")
    return 0


def main(argv=None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    log_setup(logging.INFO if "-v" in argv or "--verbose" in argv
              else logging.WARNING)

    if "--check" in argv:
        i = argv.index("--check")
        pid = argv[i + 1] if i + 1 < len(argv) else ""
        return _check(pid) if pid else 2
    if "--account" in argv:
        i = argv.index("--account")
        pid = argv[i + 1] if i + 1 < len(argv) else ""
        return _account(pid) if pid else 2

    # Everything else (GUI + --demo/--detect/--scan-logs/--export-themes/…) → ui.app
    from .ui.app import main as ui_main
    return ui_main()


if __name__ == "__main__":
    sys.exit(main())
