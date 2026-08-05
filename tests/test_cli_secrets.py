import argparse
from types import SimpleNamespace

from mi_fitness_mcp import main as cli
from mi_fitness_mcp.auth import mask_account_id, sanitize_diagnostic


def _setup_args(**overrides):
    values = {
        "mode": "mi_fitness_cloud",
        "user_id": None,
        "pass_token": None,
        "pass_token_stdin": False,
        "region": "ru",
    }
    values.update(overrides)
    return argparse.Namespace(**values)


def test_interactive_setup_uses_hidden_token_prompt_and_masks_user_id(monkeypatch, capsys):
    secret = "secret-pass-token"
    saved = []
    prompts = iter(["account-12345678"])
    monkeypatch.delenv("MI_FITNESS_USER_ID", raising=False)
    monkeypatch.delenv("MI_FITNESS_PASS_TOKEN", raising=False)
    monkeypatch.setattr("builtins.input", lambda prompt: next(prompts))
    monkeypatch.setattr(cli.getpass, "getpass", lambda prompt: secret)
    monkeypatch.setattr(
        cli,
        "save_mi_fitness_token",
        lambda user_id, pass_token: saved.append((user_id, pass_token)),
    )
    monkeypatch.setattr(cli, "save_config", lambda config: None)

    cli.cmd_setup(_setup_args())

    output = capsys.readouterr()
    assert saved == [("account-12345678", secret)]
    assert secret not in output.out
    assert secret not in output.err
    assert "account-12345678" not in output.out
    assert "************5678" in output.out


def test_setup_secret_precedence_prefers_legacy_cli_then_stdin_then_environment(
    monkeypatch, capsys
):
    saved = []
    monkeypatch.setenv("MI_FITNESS_PASS_TOKEN", "env-token")
    monkeypatch.setattr(cli.sys.stdin, "readline", lambda: "stdin-token\n")
    monkeypatch.setattr(
        cli,
        "save_mi_fitness_token",
        lambda user_id, pass_token: saved.append(pass_token),
    )
    monkeypatch.setattr(cli, "save_config", lambda config: None)

    cli.cmd_setup(
        _setup_args(
            user_id="account-12345678",
            pass_token="cli-token",
            pass_token_stdin=True,
        )
    )
    cli.cmd_setup(_setup_args(user_id="account-12345678", pass_token_stdin=True))
    cli.cmd_setup(_setup_args(user_id="account-12345678"))

    output = capsys.readouterr()
    assert saved == ["cli-token", "stdin-token", "env-token"]
    assert "deprecated" in output.err
    assert all(token not in output.out + output.err for token in saved)


def test_mask_and_sanitizer_never_return_raw_account_or_token():
    user_id = "account-12345678"
    pass_token = "secret-token"

    assert mask_account_id(user_id) == "************5678"
    diagnostic = sanitize_diagnostic(
        f"request failed userId={user_id}; passToken={pass_token}",
        user_id=user_id,
        pass_token=pass_token,
    )

    assert user_id not in diagnostic
    assert pass_token not in diagnostic
    assert "5678" in diagnostic
    assert "[REDACTED]" in diagnostic


def test_doctor_masks_stored_user_id_and_never_prints_token(monkeypatch, capsys, tmp_path):
    user_id = "account-12345678"
    pass_token = "secret-token"
    config = cli.Config(mode="mi_fitness_cloud", database_path=tmp_path / "missing.db")
    config_path = tmp_path / "config.json"
    config_path.touch()
    monkeypatch.setattr(cli, "get_config_path", lambda: config_path)
    monkeypatch.setattr(cli, "load_config", lambda: config)
    monkeypatch.setattr(cli, "load_mi_fitness_token", lambda: (user_id, pass_token))
    adapter = SimpleNamespace(
        is_connected=lambda: False,
        last_error={"category": "authentication"},
    )
    runtime = SimpleNamespace(adapter=adapter, close=_close_runtime)

    async def create_runtime(config, credentials):
        assert credentials == (user_id, pass_token)
        return runtime

    monkeypatch.setattr(cli, "create_runtime", create_runtime)

    cli.cmd_doctor(argparse.Namespace())

    output = capsys.readouterr().out
    assert user_id not in output
    assert pass_token not in output
    assert "************5678" in output


async def _close_runtime():
    return None
