import argparse
import importlib.util
import sys
from pathlib import Path
from types import ModuleType

import pytest

README_PATH = Path(__file__).parents[1] / "README.md"


def _load_probe_module() -> ModuleType:
    script_path = Path(__file__).parents[1] / "probe_mifitness.py"
    spec = importlib.util.spec_from_file_location("probe_mifitness", script_path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


probe_module = _load_probe_module()


def _probe_args(**overrides):
    values = {
        "username": None,
        "user_id": None,
        "pass_token_stdin": False,
        "start_date": "2025-04-01",
        "end_date": "2025-04-01",
        "regions": [],
        "keys": [],
    }
    values.update(overrides)
    return argparse.Namespace(**values)


class _FakeProbe:
    def __init__(self):
        self.user_id = 0
        self.token_login = None
        self.password_login = None

    def login_with_token(self, user_id, pass_token):
        self.token_login = (user_id, pass_token)
        self.user_id = user_id

    def login(self, username, password):
        self.password_login = (username, password)
        self.user_id = "account-12345678"


def test_probe_help_excludes_secret_argv_options(monkeypatch, capsys):
    monkeypatch.setattr(sys, "argv", ["probe_mifitness", "--help"])

    with pytest.raises(SystemExit) as exc_info:
        probe_module.parse_args()

    assert exc_info.value.code == 0
    help_text = capsys.readouterr().out
    assert "--pass-token PASS_TOKEN" not in help_text
    assert "--password PASSWORD" not in help_text
    assert "--token TOKEN" not in help_text
    assert "--pass-token-stdin" in help_text


def test_probe_readme_documents_only_safe_secret_flow():
    readme = README_PATH.read_text(encoding="utf-8")

    assert 'probe_mifitness.py --user-id "<userId>" --pass-token' not in readme
    assert 'uv run python probe_mifitness.py --user-id "<userId>"' in readme
    assert "--pass-token-stdin" in readme


def test_probe_reads_token_from_environment_and_masks_user_id(monkeypatch, capsys):
    secret = "secret-pass-token"
    fake_probe = _FakeProbe()
    monkeypatch.setenv("MI_FITNESS_USER_ID", "account-12345678")
    monkeypatch.setenv("MI_FITNESS_PASS_TOKEN", secret)
    monkeypatch.setattr(probe_module, "MiFitnessProbe", lambda: fake_probe)

    probe_module.run_probe(_probe_args())

    output = capsys.readouterr().out
    assert fake_probe.token_login == ("account-12345678", secret)
    assert secret not in output
    assert "account-12345678" not in output
    assert "************5678" in output


def test_probe_reads_pass_token_from_stdin_before_environment(monkeypatch):
    fake_probe = _FakeProbe()
    monkeypatch.setenv("MI_FITNESS_PASS_TOKEN", "env-token")
    monkeypatch.setattr(probe_module.sys.stdin, "readline", lambda: "stdin-token\n")
    monkeypatch.setattr(probe_module, "MiFitnessProbe", lambda: fake_probe)

    probe_module.run_probe(
        _probe_args(user_id="account-12345678", pass_token_stdin=True)
    )

    assert fake_probe.token_login == ("account-12345678", "stdin-token")


def test_probe_prompts_hidden_for_missing_pass_token(monkeypatch):
    fake_probe = _FakeProbe()
    monkeypatch.delenv("MI_FITNESS_PASS_TOKEN", raising=False)
    monkeypatch.setattr(probe_module.getpass, "getpass", lambda prompt: "prompt-token")
    monkeypatch.setattr(probe_module, "MiFitnessProbe", lambda: fake_probe)

    probe_module.run_probe(_probe_args(user_id="account-12345678"))

    assert fake_probe.token_login == ("account-12345678", "prompt-token")


@pytest.mark.parametrize("region", ["attacker.example/", "https://attacker.example", "../evil", "de:443"])
def test_probe_rejects_regions_that_are_not_hostname_labels(region):
    with pytest.raises(ValueError, match="hostname label"):
        probe_module.region_base(region)


@pytest.mark.parametrize("region", ["", "cn", "de", "i2", "us-west"])
def test_probe_accepts_safe_region_labels(region):
    assert probe_module.region_base(region).startswith("https://")
