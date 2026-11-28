"""Extra accounts — port of PhosphorCore/Profiles.swift.

Extra accounts for one provider, from `config_file("accounts.json")`:

    {"profiles": [
        {"provider": "codex",  "name": "work", "home": "~/.codex-work"},
        {"provider": "claude", "name": "work", "configDir": "~/.claude-work"}
    ]}

Each profile points at a login the official CLI already made
(`CODEX_HOME=~/.codex-work codex login`,
`CLAUDE_CONFIG_DIR=~/.claude-work claude`). This app never signs in or stores
tokens itself.
"""
from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

from ..paths import config_file

ACCOUNTS_FILE = "accounts.json"


@dataclass
class Profile:
    provider: str
    name: str
    home: Optional[str] = None            # Codex: its CODEX_HOME
    config_dir: Optional[str] = None      # Claude Code: its CLAUDE_CONFIG_DIR
    keychain_service: Optional[str] = None  # exact credential item, when known

    @property
    def id(self) -> str:
        return f"{self.provider}@{Profile.slug(self.name)}"

    @property
    def configDir(self):  # noqa: N802
        return self.config_dir

    @property
    def keychainService(self):  # noqa: N802
        return self.keychain_service

    @staticmethod
    def slug(s: str) -> str:
        # Swift: lowercase, keep alphanumerics + "-_." (Unicode-aware), else "-".
        return "".join(c if (c.isalnum() or c in "-_.") else "-" for c in s.lower())

    SUPPORTED_PROVIDERS = frozenset({"claude", "codex"})

    def expanded(self, home: Optional[str] = None) -> "Profile":
        h = home or str(Path.home())

        def x(p: Optional[str]) -> Optional[str]:
            if p is None:
                return None
            if p == "~":
                return h
            if p.startswith("~/"):
                return h + p[1:]
            return p

        return Profile(provider=self.provider, name=self.name,
                       home=x(self.home), config_dir=x(self.config_dir),
                       keychain_service=self.keychain_service)

    @property
    def claude_keychain_service(self) -> Optional[str]:
        """Claude Code keeps a non-default config dir's login in
        "Claude Code-credentials-<first 8 hex of sha256(dir)>"."""
        if self.keychain_service:
            return self.keychain_service
        if not self.config_dir:
            return None
        hex_digest = hashlib.sha256(self.config_dir.encode("utf-8")).hexdigest()
        return f"Claude Code-credentials-{hex_digest[:8]}"

    @property
    def claudeKeychainService(self):  # noqa: N802
        return self.claude_keychain_service


@dataclass
class ProfilesResult:
    profiles: list = None
    problems: list = None

    def __post_init__(self):
        if self.profiles is None:
            self.profiles = []
        if self.problems is None:
            self.problems = []


class ProfilesConfig:
    FILE_NAME = ACCOUNTS_FILE

    @staticmethod
    def parse(data, home: Optional[str] = None) -> ProfilesResult:
        try:
            o = json.loads(data.decode("utf-8") if isinstance(data, (bytes, bytearray)) else data)
        except (ValueError, TypeError):
            return ProfilesResult(profiles=[], problems=["accounts.json is not a JSON object"])
        if not isinstance(o, dict):
            return ProfilesResult(profiles=[], problems=["accounts.json is not a JSON object"])
        out, problems, ids = [], [], set()
        raw_profiles = o.get("profiles") or []
        if not isinstance(raw_profiles, list):
            raw_profiles = []
        for n, raw in enumerate(raw_profiles):
            if not isinstance(raw, dict):
                problems.append(f"profile {n + 1}: needs provider and name")
                continue
            provider = raw.get("provider")
            provider = provider.lower() if isinstance(provider, str) else None
            name = raw.get("name")
            if not provider or not isinstance(name, str) or not name:
                problems.append(f"profile {n + 1}: needs provider and name")
                continue
            if provider not in Profile.SUPPORTED_PROVIDERS:
                problems.append(f"profile {n + 1}: {provider} has no multi-account support yet")
                continue
            ks = raw.get("keychainService")
            if ks is not None and not (
                    isinstance(ks, str)
                    and re.fullmatch(r"[A-Za-z0-9 ._\-]{1,128}", ks)):
                problems.append(f"profile {n + 1}: bad keychainService")
                continue
            p = Profile(provider=provider, name=name,
                        home=raw.get("home"), config_dir=raw.get("configDir"),
                        keychain_service=ks).expanded(home=home)
            if provider == "codex" and p.home is None:
                problems.append(f"{p.id}: set \"home\" (its CODEX_HOME)")
                continue
            if provider == "claude" and p.config_dir is None and p.keychain_service is None:
                problems.append(f"{p.id}: set \"configDir\" or \"keychainService\"")
                continue
            if p.id in ids:
                problems.append(f"{p.id}: duplicate")
                continue
            ids.add(p.id)
            out.append(p)
        return ProfilesResult(profiles=out, problems=problems)

    @staticmethod
    def load(home: Optional[str] = None) -> ProfilesResult:
        p = config_file(ACCOUNTS_FILE)
        try:
            return ProfilesConfig.parse(p.read_bytes(), home=home)
        except OSError:
            return ProfilesResult(profiles=[], problems=[])
