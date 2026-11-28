"""Subprocess helpers — port of the `Shell` enum in Providers.swift.

`run` takes a list argv (preferred) or a string command. On Windows `.cmd` /
`.bat` shims and bare names are resolved through PATHEXT and run via
`cmd /c`; on POSIX the list form is exec'd directly. `which` searches PATH
plus the usual per-user install dirs.
"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Optional, Sequence, Union

from ..log import get_logger
from ..model import ProviderError

_log = get_logger("providers.shell")

_IS_WIN = sys.platform == "win32"

# Extra dirs searched by `which` beyond PATH (Swift Shell.which + Detector).
_EXTRA_DIRS_POSIX = [
    "/opt/homebrew/bin", "/usr/local/bin",
]


def _home() -> Path:
    return Path.home()


def _extra_dirs() -> list[str]:
    h = _home()
    dirs = [str(h / ".local" / "bin"), str(h / "bin")]
    if _IS_WIN:
        local = os.environ.get("LOCALAPPDATA") or str(h / "AppData" / "Local")
        dirs += [os.path.join(local, "Programs"), str(h / ".bun" / "bin"),
                 str(h / ".cargo" / "bin")]
    else:
        dirs += _EXTRA_DIRS_POSIX
        dirs += [str(h / ".homebrew" / "bin"), str(h / ".bun" / "bin"),
                 str(h / ".npm-global" / "bin"), str(h / ".cargo" / "bin")]
    return dirs


def _path_dirs() -> list[str]:
    path = os.environ.get("PATH", "")
    sep = ";" if _IS_WIN else ":"
    return [d for d in path.split(sep) if d]


def which(name: str, extra: Optional[Sequence[str]] = None) -> Optional[str]:
    """Absolute path of `name` on PATH/extra dirs, or None."""
    if not name:
        return None
    # Already a path?
    p = Path(name)
    if p.is_absolute() or (len(name) > 1 and name[1] == ":"):
        return name if _is_exe(p) else None
    dirs = list(extra or []) + _path_dirs() + _extra_dirs()
    for d in dirs:
        cand = Path(d) / name
        if _is_exe(cand):
            return str(cand)
    # shutil.which honours PATHEXT on Windows.
    found = shutil.which(name)
    if found:
        return found
    if _IS_WIN and "." not in name:
        for ext in (".exe", ".cmd", ".bat", ".com"):
            found = shutil.which(name + ext)
            if found:
                return found
    return None


def _is_exe(p: Path) -> bool:
    try:
        if not p.exists():
            return False
        if _IS_WIN:
            return p.suffix.lower() in (".exe", ".cmd", ".bat", ".com", ".ps1") \
                or os.access(p, os.X_OK)
        return os.access(p, os.X_OK)
    except OSError:
        return False


def _resolve_argv(argv: Sequence[str]) -> list[str]:
    """Resolve argv[0] to an absolute path when possible."""
    out = list(argv)
    exe = out[0]
    resolved = which(exe) if not Path(exe).is_absolute() else exe
    if resolved:
        out[0] = resolved
    return out


def _needs_cmd_shim(argv: list[str]) -> bool:
    if not _IS_WIN:
        return False
    exe = argv[0].lower()
    return exe.endswith((".cmd", ".bat"))


def run(cmd: Union[str, Sequence[str]], timeout: float = 20,
        cwd: Optional[Union[str, Path]] = None,
        env: Optional[dict] = None) -> subprocess.CompletedProcess:
    """Run a command with a hard timeout; returns CompletedProcess with
    stdout/stderr decoded to str.

    Raises `ProviderError.notConfigured` when the program can't be started or
    exits non-zero (matching the Swift `Shell.run` contract).
    """
    if isinstance(cmd, str):
        if _IS_WIN:
            argv = ["cmd", "/c", cmd]
        else:
            import shlex
            argv = shlex.split(cmd)
    else:
        argv = _resolve_argv(list(cmd))
        if _needs_cmd_shim(argv):
            argv = ["cmd", "/c"] + [subprocess.list2cmdline(argv)]
        elif _IS_WIN and argv and not Path(argv[0]).is_absolute():
            argv = _resolve_argv(argv)

    e = dict(os.environ)
    # Mirror the Swift PATH prepend (homebrew etc.) plus our extra dirs.
    extra = _extra_dirs()
    sep = ";" if _IS_WIN else ":"
    e["PATH"] = sep.join(extra + [e.get("PATH", "")])
    if env:
        e.update({str(k): str(v) for k, v in env.items()})

    try:
        proc = subprocess.run(
            argv, capture_output=True, timeout=timeout, cwd=str(cwd) if cwd else None,
            env=e, text=True, errors="replace",
            creationflags=(subprocess.CREATE_NO_WINDOW if _IS_WIN else 0))
    except FileNotFoundError:
        raise ProviderError("notConfigured", f"cannot run {argv[0]}") from None
    except subprocess.TimeoutExpired:
        raise ProviderError("notConfigured",
                            f"{Path(argv[0]).name} timed out") from None
    except OSError as exc:
        raise ProviderError("notConfigured", f"cannot run {argv[0]}") from exc

    name = Path(argv[0]).name if argv else "?"
    if proc.returncode != 0:
        raise ProviderError("notConfigured", f"{name} exited {proc.returncode}")
    return subprocess.CompletedProcess(argv, proc.returncode,
                                       stdout=(proc.stdout or "").strip(),
                                       stderr=(proc.stderr or ""))


def try_run(cmd, timeout: float = 20, cwd=None, env=None) -> Optional[str]:
    """run() that returns stdout or None on any failure (Swift `try?`)."""
    try:
        return run(cmd, timeout=timeout, cwd=cwd, env=env).stdout
    except Exception:
        return None
