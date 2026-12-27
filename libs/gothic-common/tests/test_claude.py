import json
import subprocess
from pathlib import Path

import pytest

from gothic_common import claude


@pytest.mark.parametrize("plan", ["pro", "max", "ultra", "team", "enterprise", None])
def test_claude_personal_login(monkeypatch, plan):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "never passed to claude")
    monkeypatch.setenv("ANTHROPIC_BASE_URL", "https://example.invalid")
    monkeypatch.setenv("CLAUDE_CODE_OAUTH_TOKEN", "not the local login")

    def status(argv, *, cwd, env, **kwargs):
        assert argv == ["claude", "--safe-mode", "--restricted", "auth", "status", "--json"]
        assert not list(Path(cwd).iterdir())
        assert not {"ANTHROPIC_API_KEY", "ANTHROPIC_BASE_URL", "CLAUDE_CODE_OAUTH_TOKEN"} & env.keys()
        output = {"loggedIn": True, "subscriptionType": plan, "authMethod": "claude.ai",
                  "apiProvider": "firstParty"}
        return subprocess.CompletedProcess(argv, 0, stdout=json.dumps(output))

    monkeypatch.setattr(subprocess, "run", status)
    assert (claude.login_error() is None) == (plan in {"pro", "max", "ultra"})


def test_claude_unusable_status(monkeypatch):
    def missing(*args, **kwargs):
        raise FileNotFoundError

    monkeypatch.setattr(subprocess, "run", missing)
    assert "Install Claude Code" in claude.login_error()
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: subprocess.CompletedProcess([], 0, b"private"))
    assert "check claude auth status" in claude.login_error()
