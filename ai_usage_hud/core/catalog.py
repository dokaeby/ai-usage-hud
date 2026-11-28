"""Provider catalog — port of PhosphorCore/Catalog.swift.

All 30 ProviderSpec entries are ported verbatim. Detection is OS-adaptive:
- `search_path()`: env PATH + platform dirs (Windows adds
  %LOCALAPPDATA%\\Programs, ~/.local/bin etc.; macOS keeps /opt/homebrew/bin,
  /usr/local/bin).
- `app_dirs()`: /Applications + ~/Applications on macOS; %ProgramFiles%,
  %ProgramFiles(x86)%, %LOCALAPPDATA%\\Programs on Windows.
- `apps` entries keep the macOS `.app` names; on Windows each is also tried
  as the `.exe` equivalent (e.g. "Cursor.app" → "Cursor.exe").
"""
from __future__ import annotations

import os
import sys
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import Optional

def _is_windows() -> bool:
    return sys.platform == "win32"


def _home() -> Path:
    return Path.home()


class DataSource(str, Enum):
    """Where a provider's numbers can come from."""
    LIVE_QUOTA = "liveQuota"
    LOCAL_LOGS = "localLogs"
    API_KEY = "apiKey"
    LOCAL_SERVER = "localServer"
    BILLING_SCREEN = "billingScreen"


class ProviderCategory(str, Enum):
    SUBSCRIPTION = "subscription"
    API = "api"
    EDITOR = "editor"
    CLI = "cli"
    LOCAL = "local"


@dataclass(frozen=True)
class Detection:
    """How Phosphor tells a provider is installed: a command on PATH, an app
    bundle, or a folder the tool keeps in your home folder. Any one hit counts."""
    binaries: tuple = ()
    apps: tuple = ()
    paths: tuple = ()      # relative to the home folder

    def __init__(self, binaries=(), apps=(), paths=()):
        object.__setattr__(self, "binaries", tuple(binaries))
        object.__setattr__(self, "apps", tuple(apps))
        object.__setattr__(self, "paths", tuple(paths))


class StatusFeed(str, Enum):
    ANTHROPIC = "anthropic"
    OPENAI = "openai"
    GITHUB = "github"
    XAI = "xai"
    WINDSURF = "windsurf"
    GOOGLE_CLOUD = "googleCloud"


@dataclass(frozen=True)
class StatusRef:
    """Which public status page covers a provider, and which components matter."""
    feed: StatusFeed
    # Component names (or name prefixes) on that page that affect this provider.
    components: tuple
    # Words that tie an open incident to this provider even when no component
    # is marked.
    incident_keywords: tuple = ()

    def __init__(self, feed, components=(), incident_keywords=()):
        object.__setattr__(self, "feed", feed if isinstance(feed, StatusFeed) else StatusFeed(feed))
        object.__setattr__(self, "components", tuple(components))
        object.__setattr__(self, "incident_keywords", tuple(incident_keywords))


@dataclass(frozen=True)
class ProviderSpec:
    id: str
    name: str
    monogram: str
    color_hex: str
    category: ProviderCategory
    sources: frozenset
    detect: Detection
    status: Optional[StatusRef] = None
    # The page where the plan, price and next bill appear (for
    # billing-screens.json readings).
    billing_url: Optional[str] = None
    # Environment variable that may hold an API key for `.apiKey` providers.
    api_key_env: Optional[str] = None

    @property
    def keychain_service(self) -> str:
        """Keychain/Credential-Manager service name for a key the user stores
        for this app: "Phosphor: <id>"."""
        return f"Phosphor: {self.id}"

    @property
    def screen_only(self) -> bool:
        """Neither live API nor logs nor a key nor a local server: only the
        billing screen."""
        return self.sources == frozenset({DataSource.BILLING_SCREEN})

    # camelCase aliases matching the Swift field names.
    @property
    def colorHex(self) -> str:  # noqa: N802
        return self.color_hex

    @property
    def billingURL(self) -> Optional[str]:  # noqa: N802
        return self.billing_url

    @property
    def apiKeyEnv(self) -> Optional[str]:  # noqa: N802
        return self.api_key_env


def _ds(*names: str) -> frozenset:
    return frozenset(DataSource(n) for n in names)


def _det(binaries=(), apps=(), paths=()) -> Detection:
    return Detection(binaries=binaries, apps=apps, paths=paths)


def _cat(c: str) -> ProviderCategory:
    return ProviderCategory(c)


def _st(feed, components=(), keywords=()) -> Optional[StatusRef]:
    return StatusRef(feed, components, keywords)


# VS Code-family editor names (matches paths.vscode_hosts() leaf names).
_VSCODE_HOST_NAMES = ["Code", "Code - Insiders", "Cursor", "Windsurf", "VSCodium", "Kiro"]


def _ext_dirs(ext: str) -> list:
    """VS Code-family globalStorage dirs, home-relative, per-OS."""
    if _is_windows():
        return [f"AppData/Roaming/{h}/User/globalStorage/{ext}"
                for h in _VSCODE_HOST_NAMES]
    return [f"Library/Application Support/{h}/User/globalStorage/{ext}"
            for h in _VSCODE_HOST_NAMES]


def _specs() -> list:
    """The 30 catalog entries, verbatim from Catalog.swift."""
    return [
        # Native live-quota providers
        ProviderSpec(id="claude", name="Claude Code", monogram="C", color_hex="#D97757",
                     category=_cat("subscription"),
                     sources=_ds("liveQuota", "localLogs", "billingScreen"),
                     detect=_det(binaries=["claude"], paths=[".claude"]),
                     status=_st("anthropic", ["Claude Code"], ["Claude Code"]),
                     billing_url="https://claude.ai/settings/billing"),
        ProviderSpec(id="codex", name="Codex", monogram="Cx", color_hex="#10A37F",
                     category=_cat("subscription"),
                     sources=_ds("liveQuota", "localLogs", "billingScreen"),
                     detect=_det(binaries=["codex"], paths=[".codex"]),
                     status=_st("openai", ["Codex"], ["Codex"]),
                     billing_url="https://chatgpt.com/#settings/Subscription"),
        ProviderSpec(id="antigravity", name="Antigravity", monogram="A", color_hex="#34A853",
                     category=_cat("subscription"),
                     sources=_ds("liveQuota", "billingScreen"),
                     detect=_det(binaries=["agy"], apps=["Antigravity.app"],
                                 paths=[".gemini/antigravity"]),
                     status=_st("googleCloud", ["Gemini"]),
                     billing_url="https://one.google.com/settings"),
        ProviderSpec(id="grok", name="Grok CLI", monogram="X", color_hex="#E5E7EB",
                     category=_cat("subscription"),
                     sources=_ds("liveQuota", "billingScreen"),
                     detect=_det(binaries=["grok"], paths=[".grok"]),
                     status=_st("xai", ["Grok Build and Cursor: CLI"]),
                     billing_url="https://grok.com/?_s=billing"),
        ProviderSpec(id="grokbot", name="Grok Bot", monogram="GB", color_hex="#7DD3FC",
                     category=_cat("subscription"),
                     sources=_ds("liveQuota", "billingScreen"),
                     detect=_det(apps=["Grok Bot.app"]),
                     status=_st("xai", ["Grok Bot"])),
        ProviderSpec(id="copilot", name="Copilot", monogram="Co", color_hex="#8B5CF6",
                     category=_cat("subscription"),
                     sources=_ds("liveQuota", "billingScreen"),
                     detect=_det(paths=[".config/github-copilot"]),
                     status=_st("github", ["Copilot"]),
                     billing_url="https://github.com/settings/copilot"),
        ProviderSpec(id="muse", name="Muse Code", monogram="M", color_hex="#0866FF",
                     category=_cat("subscription"),
                     sources=_ds("liveQuota", "billingScreen"),
                     detect=_det(binaries=["muse"], paths=[".config/muse"])),

        # Subscriptions and editors without a public usage API
        ProviderSpec(id="cursor", name="Cursor", monogram="Cu", color_hex="#9CA3AF",
                     category=_cat("editor"), sources=_ds("billingScreen"),
                     detect=_det(binaries=["cursor-agent", "cursor"], apps=["Cursor.app"]),
                     status=_st("xai", ["Grok Build and Cursor:", "IDE"]),
                     billing_url="https://cursor.com/dashboard?tab=billing"),
        ProviderSpec(id="windsurf", name="Windsurf", monogram="Ws", color_hex="#0EA5E9",
                     category=_cat("editor"), sources=_ds("billingScreen"),
                     detect=_det(binaries=["windsurf"], apps=["Windsurf.app"],
                                 paths=[".codeium/windsurf"]),
                     status=_st("windsurf", ["Cascade", "Windsurf Tab"]),
                     billing_url="https://windsurf.com/subscription/usage"),
        ProviderSpec(id="kiro", name="Kiro", monogram="Kr", color_hex="#7C3AED",
                     category=_cat("editor"), sources=_ds("billingScreen"),
                     detect=_det(binaries=["kiro", "kiro-cli"], apps=["Kiro.app"],
                                 paths=[".kiro"]),
                     billing_url="https://app.kiro.dev/account/usage"),
        ProviderSpec(id="warp", name="Warp", monogram="W", color_hex="#01A4FF",
                     category=_cat("editor"), sources=_ds("billingScreen"),
                     detect=_det(apps=["Warp.app"], paths=[".warp"]),
                     billing_url="https://app.warp.dev/settings/billing"),
        ProviderSpec(id="jetbrains", name="JetBrains AI", monogram="JB", color_hex="#FE2857",
                     category=_cat("editor"), sources=_ds("billingScreen"),
                     detect=_det(
                         apps=["IntelliJ IDEA.app", "IntelliJ IDEA Ultimate.app", "PyCharm.app",
                               "WebStorm.app", "GoLand.app", "RustRover.app", "CLion.app",
                               "Rider.app", "PhpStorm.app", "DataGrip.app", "Android Studio.app"],
                         paths=["Library/Application Support/JetBrains"]),
                     billing_url="https://account.jetbrains.com/licenses"),
        ProviderSpec(id="zed", name="Zed", monogram="Z", color_hex="#084CCF",
                     category=_cat("editor"), sources=_ds("billingScreen"),
                     detect=_det(binaries=["zed"], apps=["Zed.app"], paths=[".config/zed"]),
                     billing_url="https://zed.dev/account"),
        ProviderSpec(id="amp", name="Amp", monogram="Am", color_hex="#EF4444",
                     category=_cat("cli"), sources=_ds("billingScreen"),
                     detect=_det(binaries=["amp"], paths=[".config/amp", ".local/share/amp"]),
                     billing_url="https://ampcode.com/settings"),
        ProviderSpec(id="kimi", name="Kimi Code", monogram="K", color_hex="#6366F1",
                     category=_cat("cli"), sources=_ds("billingScreen"),
                     detect=_det(binaries=["kimi"], paths=[".kimi-code", ".kimi"])),
        ProviderSpec(id="droid", name="Droid", monogram="Dr", color_hex="#F97316",
                     category=_cat("cli"), sources=_ds("billingScreen"),
                     detect=_det(binaries=["droid"], paths=[".factory"]),
                     billing_url="https://app.factory.ai/settings/billing"),
        ProviderSpec(id="opencode", name="OpenCode", monogram="Oc", color_hex="#A3A3A3",
                     category=_cat("cli"), sources=_ds("billingScreen"),
                     detect=_det(binaries=["opencode"], paths=[".local/share/opencode"])),
        ProviderSpec(id="aider", name="Aider", monogram="Ai", color_hex="#14B8A6",
                     category=_cat("cli"), sources=_ds("billingScreen"),
                     detect=_det(binaries=["aider"], paths=[".aider.conf.yml"])),

        # Google AI surfaces that agy /usage does NOT cover
        ProviderSpec(id="gemini-app", name="Gemini app (web)", monogram="Gw", color_hex="#8AB4F8",
                     category=_cat("subscription"), sources=_ds("billingScreen"),
                     detect=_det(),
                     status=_st("googleCloud", ["Gemini app", "Gemini"]),
                     billing_url="https://gemini.google.com/app"),
        ProviderSpec(id="google-ai-credits", name="Google AI credits (Flow/Whisk/Veo)",
                     monogram="Gc", color_hex="#FBBC04",
                     category=_cat("subscription"), sources=_ds("billingScreen"),
                     detect=_det(),
                     billing_url="https://one.google.com/settings"),
        ProviderSpec(id="gemini-api", name="Gemini API (AI Studio)", monogram="Gk",
                     color_hex="#1A73E8", category=_cat("api"),
                     sources=_ds("apiKey"), detect=_det(),
                     status=_st("googleCloud", ["Gemini API", "Generative Language", "AI Studio"]),
                     billing_url="https://aistudio.google.com/usage",
                     api_key_env="GEMINI_API_KEY"),
        ProviderSpec(id="vertex", name="Vertex AI (gcloud)", monogram="Vx", color_hex="#4285F4",
                     category=_cat("api"), sources=_ds("billingScreen"),
                     detect=_det(binaries=["gcloud"],
                                 paths=[".config/gcloud/configurations"]),
                     status=_st("googleCloud", ["Vertex"]),
                     billing_url="https://console.cloud.google.com/billing"),

        # Local session logs with token counts
        ProviderSpec(id="gemini", name="Gemini CLI", monogram="G", color_hex="#4796E3",
                     category=_cat("cli"), sources=_ds("localLogs"),
                     detect=_det(binaries=["gemini"], paths=[".gemini/tmp"]),
                     status=_st("googleCloud", ["Gemini"])),
        ProviderSpec(id="cline", name="Cline", monogram="Cl", color_hex="#F5F5F5",
                     category=_cat("editor"), sources=_ds("localLogs"),
                     detect=_det(paths=_ext_dirs("saoudrizwan.claude-dev"))),
        ProviderSpec(id="roo", name="Roo Code", monogram="Ro", color_hex="#FACC15",
                     category=_cat("editor"), sources=_ds("localLogs"),
                     detect=_det(paths=_ext_dirs("rooveterinaryinc.roo-cline"))),

        # API keys you give Phosphor
        ProviderSpec(id="openrouter", name="OpenRouter", monogram="OR", color_hex="#94A3B8",
                     category=_cat("api"), sources=_ds("apiKey"), detect=_det(),
                     api_key_env="OPENROUTER_API_KEY"),
        ProviderSpec(id="openai-api", name="OpenAI API", monogram="OA", color_hex="#74AA9C",
                     category=_cat("api"), sources=_ds("apiKey"), detect=_det(),
                     status=_st("openai", ["Chat Completions", "Responses"]),
                     api_key_env="OPENAI_ADMIN_KEY"),
        ProviderSpec(id="anthropic-api", name="Anthropic API", monogram="An",
                     color_hex="#CC785C", category=_cat("api"),
                     sources=_ds("apiKey"), detect=_det(),
                     status=_st("anthropic", ["Claude API"]),
                     api_key_env="ANTHROPIC_ADMIN_KEY"),

        # Local model servers
        ProviderSpec(id="ollama", name="Ollama", monogram="Ol", color_hex="#E5E5E5",
                     category=_cat("local"), sources=_ds("localServer"),
                     detect=_det(binaries=["ollama"], apps=["Ollama.app"], paths=[".ollama"])),
        ProviderSpec(id="lmstudio", name="LM Studio", monogram="LM", color_hex="#6D28D9",
                     category=_cat("local"), sources=_ds("localServer"),
                     detect=_det(binaries=["lms"], apps=["LM Studio.app"], paths=[".lmstudio"])),
    ]


_ALL: list = _specs()
_BY_ID: dict = {s.id: s for s in _ALL}


class ProviderCatalog:
    @staticmethod
    def all() -> list:
        return list(_ALL)

    @staticmethod
    def spec(pid: str) -> Optional[ProviderSpec]:
        return _BY_ID.get((pid or "").lower())

    @staticmethod
    def by_id() -> dict:
        return dict(_BY_ID)


# ---------------------------------------------------------------------------
# Detection
# ---------------------------------------------------------------------------

class FileProbe:
    """What the detector may look at; swapped for a fake in tests."""
    def exists(self, path: str) -> bool:
        return Path(path).exists()

    def is_executable(self, path: str) -> bool:
        try:
            return os.access(path, os.X_OK)
        except OSError:
            return False


class LocalFileProbe(FileProbe):
    pass


def _exe_variants(name: str) -> list[str]:
    """On Windows, each app name is also tried as its .exe equivalent."""
    if not _is_windows():
        return [name]
    if name.lower().endswith(".app"):
        return [name, name[:-4] + ".exe"]
    if "." not in name:
        return [name, name + ".exe"]
    return [name]


class Detector:
    """Finds installed providers. GUI apps get a minimal PATH, so the usual
    install folders are searched too."""

    def __init__(self, home: Optional[str] = None, environment_path: Optional[str] = None,
                 probe: Optional[FileProbe] = None):
        self.home = home or str(_home())
        self.probe = probe or LocalFileProbe()
        env_path = environment_path if environment_path is not None else os.environ.get("PATH", "")
        sep = ";" if _is_windows() else ":"
        dirs = [d for d in env_path.split(sep)]
        home = self.home
        if _is_windows():
            local = os.environ.get("LOCALAPPDATA", str(Path(home) / "AppData" / "Local"))
            dirs += [
                os.path.join(local, "Programs"),
                os.path.join(os.environ.get("ProgramFiles", r"C:\Program Files")),
                os.path.join(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")),
                os.path.join(home, ".local", "bin"),
                os.path.join(home, ".bun", "bin"),
                os.path.join(home, ".cargo", "bin"),
                os.path.join(home, "bin"),
            ]
        else:
            dirs += ["/opt/homebrew/bin", "/usr/local/bin", "/usr/bin",
                     f"{home}/.local/bin", f"{home}/.bun/bin",
                     f"{home}/.npm-global/bin", f"{home}/.cargo/bin", f"{home}/bin"]
        seen = set()
        self._search_path = [d for d in dirs if d and not (d in seen or seen.add(d))]
        self._app_dirs = self.app_dirs()

    def search_path(self) -> list:
        return list(self._search_path)

    def app_dirs(self) -> list:
        if _is_windows():
            dirs = []
            for var in ("ProgramFiles", "ProgramFiles(x86)", "LOCALAPPDATA"):
                base = os.environ.get(var)
                if base:
                    dirs.append(os.path.join(base, "Programs") if var == "LOCALAPPDATA" else base)
            dirs.append(str(Path(self.home) / "AppData" / "Local" / "Programs"))
            return dirs
        return ["/Applications", f"{self.home}/Applications", "/Applications/Setapp"]

    def evidence(self, spec: ProviderSpec) -> Optional[str]:
        """The first thing that shows `spec` is installed ("bin claude",
        "app Cursor.app", "~/path"), or None."""
        for b in spec.detect.binaries:
            candidates = [b, b + ".exe"] if _is_windows() else [b]
            for cand in candidates:
                for d in self._search_path:
                    if self.probe.is_executable(os.path.join(d, cand)):
                        return f"bin {b}"
        for a in spec.detect.apps:
            for name in _exe_variants(a):
                for d in self._app_dirs:
                    if self.probe.exists(os.path.join(d, name)):
                        return f"app {a}"
        for p in spec.detect.paths:
            if self.probe.exists(os.path.join(self.home, p)):
                return f"~/{p}"
        return None

    def detected(self, specs: Optional[list] = None) -> dict:
        out = {}
        for s in (specs if specs is not None else ProviderCatalog.all()):
            e = self.evidence(s)
            if e:
                out[s.id] = e
        return out


class ProviderSelection:
    @staticmethod
    def enabled(catalog: list, detected: set, overrides: dict) -> list:
        """Which providers are on: the user's explicit choice wins, otherwise
        "installed"."""
        return [s.id for s in catalog
                if overrides.get(s.id, s.id in detected)]
