""""Connect" — port of Connect.swift.

"Connect" = run the service's own official sign-in (installing its CLI
first if needed) in a visible terminal window, then pick the result up the
moment it finishes. Phosphor never handles the password, the OAuth code or
the token itself: the official CLI does the login and stores the
credential exactly where it always does, and Phosphor reads it as usual.
"""
from __future__ import annotations

import logging
import os
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

from .paths import support_dir
from .providers import shell

_log = logging.getLogger("ai_usage_hud.connect")

_IS_WIN = sys.platform == "win32"
IS_MAC = sys.platform == "darwin"

SUPPORTED = ["claude", "codex", "antigravity", "grok", "copilot", "muse"]
PENDING_WINDOW = 900  # 15 minutes


def connect_dir() -> Path:
    return support_dir() / "connect"


def _url(pid: str, ext: str) -> Path:
    return connect_dir() / f"{pid}.{ext}"


class Plan:
    def __init__(self, title: str, script: str):
        self.title = title
        self.script = script


def _install_cmd(name: str, brew_pkg: Optional[str],
                 npm_pkg: Optional[str]) -> str:
    brew = shell.which("brew") if not _IS_WIN else None
    npm = shell.which("npm")
    if brew_pkg and brew:
        return f'"{brew}" install {brew_pkg}'
    if npm_pkg and npm:
        return f'"{npm}" install -g {npm_pkg}'
    return (f"echo 'Install {name} first (Homebrew or npm not found).'; "
            "exit 1" if not _IS_WIN else
            f"echo Install {name} first. & pause & exit /b 1")


def plan_for(pid: str) -> Optional[Plan]:
    def have(b):
        return shell.which(b)

    if pid == "claude":
        bin_ = have("claude")
        return Plan("Sign in to Claude Code",
                    f"{':' if bin_ else _install_cmd('Claude Code', '--cask claude-code', '@anthropic-ai/claude-code')}\n"
                    "claude auth login")
    if pid == "codex":
        bin_ = have("codex")
        return Plan("Sign in to Codex with ChatGPT",
                    f"{':' if bin_ else _install_cmd('Codex CLI', '--cask codex', '@openai/codex')}\n"
                    "codex login")
    if pid == "antigravity":
        bin_ = have("agy")
        brew = shell.which("brew") if not _IS_WIN else None
        installer = (f'"{brew}" install --cask antigravity-cli' if brew
                     else "curl -fsSL https://antigravity.google/cli/install.sh | bash")
        return Plan("Sign in to Antigravity",
                    f"{':' if bin_ else installer + ' || exit 1'}\n"
                    'export PATH="$HOME/.local/bin:$PATH"\n'
                    "echo\n"
                    'echo "  Sign in with Google in the browser."\n'
                    'echo "  When agy is ready, type /quit here and Phosphor checks the connection."\n'
                    "echo\n"
                    "agy")
    if pid == "grok":
        # Absolute path on purpose: a shell function named `grok` (e.g. an
        # API-key wrapper) must not shadow the CLI's own login.
        bin_ = have("grok")
        if not bin_:
            return Plan("Grok CLI not found",
                        "echo 'Install the Grok CLI from xAI, then press "
                        "Connect again.'; exit 1")
        return Plan("Sign in to Grok", f'"{bin_}" login')
    if pid == "copilot":
        bin_ = have("gh")
        return Plan("Sign in to GitHub (Copilot)",
                    f"{':' if bin_ else _install_cmd('GitHub CLI', 'gh', None)}\n"
                    "gh auth login --hostname github.com --web "
                    "--git-protocol https")
    if pid == "muse":
        # Meta's own installer (checks the launcher's sha256) puts `muse`
        # in ~/.local/bin. `muse login` is a device-code flow.
        bin_ = have("muse")
        return Plan("Sign in to Muse Code",
                    f"{':' if bin_ else 'curl -fsSL https://dev.meta.ai/install.sh | bash || exit 1'}\n"
                    'export PATH="$HOME/.local/bin:$PATH"\n'
                    "echo\n"
                    'echo "  Open the link, check the code matches, and press Approve in the browser."\n'
                    'echo "  Nothing happens until you press Approve."\n'
                    "echo\n"
                    "muse login")
    return None


class Started:
    OPENED = "opened"
    ALREADY_OPEN = "alreadyOpen"
    UNSUPPORTED = "unsupported"


def _module_invocation(check_arg: str) -> str:
    """`python -m ai_usage_hud --check <id>` with PYTHONPATH set."""
    pkg_parent = str(Path(__file__).resolve().parent.parent)
    env = f'PYTHONPATH="{pkg_parent}" '
    return f'{env}"{sys.executable}" -m ai_usage_hud --check {check_arg}'


def _script_for(pid: str, name: str, p: Plan) -> str:
    """The login script body (POSIX sh)."""
    work = connect_dir() / "workspace"
    q = lambda u: '"' + str(u) + '"'
    check = _module_invocation(pid)
    return f"""#!/bin/sh
echo $$ > {q(_url(pid, "pid"))}
trap 'rm -f {q(_url(pid, "pid"))}' EXIT
# Run from an empty folder: agent CLIs ask whether to trust the current
# directory, and that question shouldn't be about the user's home folder.
mkdir -p {q(work)} && cd {q(work)}
clear
echo "{p.title}  ·  started by Phosphor"
echo
(
{p.script}
)
echo
echo "Checking that {name} is really connected…"
i=1
while [ $i -le 4 ]; do
  out="$({check} 2>&1)" && {{
    echo "$out"; echo; echo "You can close this window."; exit 0; }}
  sleep 3
  i=$((i+1))
done
echo "$out" > {q(_url(pid, "failed"))}
echo "$out"
echo
echo "Not connected yet. Press Connect in Phosphor to try again."
"""


def _win_plan(pid: str) -> Optional[Plan]:
    """Windows equivalent of plan_for: same sign-in commands, batch syntax."""
    brew = None
    npm = shell.which("npm")

    def install(name, npm_pkg):
        if npm_pkg and npm:
            return f'"{npm}" install -g {npm_pkg}'
        return f"echo Install {name} first. & pause & exit /b 1"

    if pid == "claude":
        bin_ = shell.which("claude")
        return Plan("Sign in to Claude Code",
                    f"{'rem .' if bin_ else install('Claude Code', '@anthropic-ai/claude-code')}\r\n"
                    "claude auth login")
    if pid == "codex":
        bin_ = shell.which("codex")
        return Plan("Sign in to Codex with ChatGPT",
                    f"{'rem .' if bin_ else install('Codex CLI', '@openai/codex')}\r\n"
                    "codex login")
    if pid == "grok":
        bin_ = shell.which("grok")
        if not bin_:
            return Plan("Grok CLI not found",
                        "echo Install the Grok CLI from xAI, then press "
                        "Connect again. & pause & exit /b 1")
        return Plan("Sign in to Grok", f'"{bin_}" login')
    if pid == "copilot":
        bin_ = shell.which("gh")
        if not bin_:
            return Plan("GitHub CLI not found",
                        "echo Install GitHub CLI from https://cli.github.com, "
                        "then press Connect again. & pause & exit /b 1")
        return Plan("Sign in to GitHub (Copilot)",
                    "gh auth login --hostname github.com --web "
                    "--git-protocol https")
    if pid == "muse":
        bin_ = shell.which("muse")
        return Plan("Sign in to Muse Code",
                    f"{'rem .' if bin_ else 'echo Install Muse Code first. & pause & exit /b 1'}\r\n"
                    "muse login")
    # antigravity has no Windows CLI path worth scripting here.
    return None


def _script_for_win(pid: str, name: str, p: Plan) -> str:
    work = connect_dir() / "workspace"
    pkg_parent = str(Path(__file__).resolve().parent.parent)
    check = (f'set "PYTHONPATH={pkg_parent}" && '
             f'"{sys.executable}" -m ai_usage_hud --check {pid}')
    lines = [
        "@echo off",
        f'cd /d "{work}" 2>nul || (mkdir "{work}" & cd /d "{work}")',
        f'echo {p.title}  ·  started by Phosphor',
        "echo.",
        "(",
        p.script.replace("\n", "\r\n"),
        ")",
        "echo.",
        f'echo Checking that {name} is really connected...',
    ]
    for i in range(4):
        lines += [
            f"{check} > check.out 2>&1",
            "if not errorlevel 1 (",
            "  type check.out",
            '  echo.',
            '  echo You can close this window.',
            "  del check.out 2>nul",
            "  exit /b 0",
            ")",
            "timeout /t 3 /nobreak >nul",
        ]
    lines += [
        "type check.out > \"" + str(_url(pid, "failed")) + '"',
        "type check.out",
        "echo.",
        "echo Not connected yet. Press Connect in Phosphor to try again.",
        "del check.out 2>nul",
        "pause",
    ]
    # pid marker: %~ doesn't give a pid; write a token the watcher can check
    # via the .started file's freshness instead (see pending_ids).
    return "\r\n".join(lines) + "\r\n"


def _launch(path: Path) -> bool:
    """Open the script in a visible terminal."""
    try:
        if IS_MAC:
            subprocess.Popen(["open", str(path)],
                             stdout=subprocess.DEVNULL,
                             stderr=subprocess.DEVNULL)
            return True
        if _IS_WIN:
            os.startfile(str(path))  # type: ignore[attr-defined]
            return True
        # Linux/other POSIX: xdg-open a .desktop-less script may fail;
        # fall back to a visible terminal emulator when present.
        for term in ("x-terminal-emulator", "gnome-terminal", "konsole",
                     "xterm"):
            t = shell.which(term)
            if t:
                subprocess.Popen([t, "-e", f"sh {path}"],
                                 stdout=subprocess.DEVNULL,
                                 stderr=subprocess.DEVNULL)
                return True
        subprocess.Popen(["sh", str(path)],
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                         start_new_session=True)
        return True
    except Exception as e:  # noqa: BLE001
        _log.warning("could not launch connect window: %s", e)
        return False


def start(pid: str, name: str) -> str:
    """Opens the official sign-in for `pid`, unless it's already open
    (then it's a no-op). Returns one of Started.*"""
    if is_running(pid):
        return Started.ALREADY_OPEN
    p = plan_for(pid)
    if p is None:
        return Started.UNSUPPORTED
    try:
        connect_dir().mkdir(parents=True, exist_ok=True)
        try:
            _url(pid, "failed").unlink()
        except OSError:
            pass
        if _IS_WIN:
            p = _win_plan(pid)
            if p is None:
                return Started.UNSUPPORTED
        script = (_script_for_win(pid, name, p) if _IS_WIN
                  else _script_for(pid, name, p))
        ext = ".cmd" if _IS_WIN else (".command" if IS_MAC else ".sh")
        file = connect_dir() / f"{pid}{ext}"
        file.write_text(script, encoding="utf-8")
        try:
            file.chmod(0o700)
        except OSError:
            pass
        from datetime import datetime, timezone
        _url(pid, "started").write_text(
            datetime.now(timezone.utc).isoformat(), encoding="utf-8")
        if not _launch(file):
            return Started.UNSUPPORTED
    except OSError as e:
        _log.warning("connect %s failed: %s", pid, e)
        return Started.UNSUPPORTED
    return Started.OPENED


def _pid_alive(pid: int) -> bool:
    if _IS_WIN:
        try:
            import ctypes
            PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
            STILL_ACTIVE = 259
            h = ctypes.windll.kernel32.OpenProcess(  # type: ignore[attr-defined]
                PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
            if not h:
                return False
            code = ctypes.c_ulong()
            ok = ctypes.windll.kernel32.GetExitCodeProcess(  # type: ignore[attr-defined]
                h, ctypes.byref(code))
            ctypes.windll.kernel32.CloseHandle(h)  # type: ignore[attr-defined]
            return bool(ok) and code.value == STILL_ACTIVE
        except Exception:  # noqa: BLE001
            return False
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


def is_running(pid: str) -> bool:
    """The sign-in window for `pid` is still running."""
    if _IS_WIN:
        # cmd has no reliable self-PID; the .cmd window's lifetime is bounded
        # by the fresh .started marker (pending_ids window).
        try:
            started = datetime.fromisoformat(
                _url(pid, "started").read_text(encoding="utf-8").strip())
            age = (datetime.now(timezone.utc) - started).total_seconds()
            return age <= PENDING_WINDOW
        except (OSError, ValueError, TypeError):
            return False
    try:
        text = _url(pid, "pid").read_text(encoding="utf-8").strip()
        proc_pid = int(text)
    except (OSError, ValueError):
        return False
    if _pid_alive(proc_pid):
        return True
    try:
        _url(pid, "pid").unlink()  # stale
    except OSError:
        pass
    return False


def failure(pid: str) -> Optional[str]:
    """The reason the post-sign-in check failed, once the script gave up."""
    try:
        text = _url(pid, "failed").read_text(encoding="utf-8").strip()
    except OSError:
        return None
    return text.replace("✗ ", "") or None


def pending_ids() -> list:
    """Providers with a sign-in started in the last 15 minutes; Phosphor
    polls them quickly."""
    from datetime import datetime, timezone
    out = []
    try:
        files = list(connect_dir().iterdir())
    except OSError:
        return out
    for f in files:
        if f.suffix != ".started":
            continue
        try:
            started = datetime.fromisoformat(
                f.read_text(encoding="utf-8").strip())
            age = (datetime.now(timezone.utc) - started).total_seconds()
        except (OSError, ValueError, TypeError):
            age = PENDING_WINDOW + 1
        if age > PENDING_WINDOW:
            try:
                f.unlink()
            except OSError:
                pass
            continue
        out.append(f.stem)
    return out


def finish(pid: str) -> None:
    for ext in ("started", "failed", "pid"):
        try:
            _url(pid, ext).unlink()
        except OSError:
            pass
