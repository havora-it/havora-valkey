"""bin/hooks: release (module purge), valkey-cli ersetzt."""
import importlib.machinery
import importlib.util
import io
import json
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent


@pytest.fixture
def hooks(monkeypatch):
    loader = importlib.machinery.SourceFileLoader("hooks", str(ROOT / "module/bin/hooks"))
    spec = importlib.util.spec_from_loader("hooks", loader)
    module = importlib.util.module_from_spec(spec)
    loader.exec_module(module)
    calls = []
    monkeypatch.setattr(module, "running", lambda: True)
    monkeypatch.setattr(module, "cli", lambda *a: (calls.append(a), subprocess.CompletedProcess(a, 0, "3\n", ""))[1])
    monkeypatch.setenv("HAVORA_HOOK", "release")
    return module, calls


def run(module, monkeypatch, data):
    monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps(data) + "\n"))
    module.main()


def test_release_deletes_prefix(hooks, monkeypatch, capsys):
    module, calls = hooks
    run(module, monkeypatch, {"module": "dms", "valkey": {"user": "dms", "prefix": "dms:"}})
    assert calls[0][0] == "EVAL" and calls[0][2:] == ("0", "dms:*")
    assert "SCAN" in calls[0][1] and "UNLINK" in calls[0][1] and "KEYS" not in calls[0][1]
    assert "3 Schlüssel dms:* gelöscht (Modul dms)" in capsys.readouterr().out


def test_release_without_valkey(hooks, monkeypatch):
    module, calls = hooks
    run(module, monkeypatch, {"module": "x", "valkey": None})
    assert calls == []


def test_release_refuses_pattern(hooks, monkeypatch):
    module, calls = hooks
    with pytest.raises(SystemExit, match="ungültiges Präfix"):
        run(module, monkeypatch, {"module": "x", "valkey": {"user": "x", "prefix": "*"}})
    assert calls == []


def test_release_later_when_stopped(hooks, monkeypatch):
    module, calls = hooks
    monkeypatch.setattr(module, "running", lambda: False)
    with pytest.raises(SystemExit) as e:
        run(module, monkeypatch, {"module": "dms", "valkey": {"user": "dms", "prefix": "dms:"}})
    assert e.value.code == 75 and calls == []


def test_cli_uses_socket(monkeypatch):
    """valkey-cli im Container über den Unix-Socket (ADR 0037), nicht über TCP."""
    loader = importlib.machinery.SourceFileLoader("hooks2", str(ROOT / "module/bin/hooks"))
    spec = importlib.util.spec_from_loader("hooks2", loader)
    fresh = importlib.util.module_from_spec(spec)
    loader.exec_module(fresh)
    seen = []
    monkeypatch.setattr(fresh, "podman", lambda *a: seen.append(a))
    fresh.cli("PING")
    assert seen == [("exec", "havora-valkey", "valkey-cli", "-s", "/run/havora-valkey/valkey.sock", "--user",
                     "havora", "--no-auth-warning", "PING")]


def test_release_custom_prefix(hooks, monkeypatch):
    """Eigenes Präfix (valkey.prefix, havora-core >= 0.107.0), z. B. Authelia."""
    module, calls = hooks
    run(module, monkeypatch, {"module": "identity", "valkey": {"user": "identity", "prefix": "authelia-session:"}})
    assert calls[0][2:] == ("0", "authelia-session:*")
