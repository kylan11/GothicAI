"""Use the installed Claude Code CLI's own personal login without handling its credentials."""

import json
import os
import subprocess
import tempfile

ISOLATION = ("--safe-mode", "--restricted")


def environment() -> dict[str, str]:
    # In particular, never inherit an API key, custom gateway or company cloud provider.
    keep = ("HOME", "PATH", "USER", "LANG", "XDG_RUNTIME_DIR", "DBUS_SESSION_BUS_ADDRESS",
            "USERPROFILE", "SYSTEMROOT", "APPDATA", "LOCALAPPDATA", "TEMP", "TMP")
    return {key: os.environ[key] for key in keep if key in os.environ} | {
        "CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC": "1",
    }


def login_error() -> str | None:
    try:
        with tempfile.TemporaryDirectory() as cwd:
            result = subprocess.run(
                ["claude", *ISOLATION, "auth", "status", "--json"],
                cwd=cwd, env=environment(), capture_output=True, timeout=5,
            )
        status = json.loads(result.stdout)
    except FileNotFoundError:
        return "Install Claude Code and run claude auth login."
    except (OSError, ValueError, subprocess.TimeoutExpired):
        return "Cannot check Claude Code. Update the CLI and check claude auth status."
    if (
        result.returncode or not isinstance(status, dict) or not status.get("loggedIn")
        or status.get("authMethod") != "claude.ai" or status.get("apiProvider") != "firstParty"
        or status.get("subscriptionType") not in ("pro", "max", "ultra")
    ):
        return "Run claude auth login with a personal Claude subscription (Pro, Max or Ultra)."
    return None
