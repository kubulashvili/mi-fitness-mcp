import base64
import importlib
import json
from typing import Any, cast

import httpx
import pytest

from mi_fitness_mcp import auth
from mi_fitness_mcp import runtime as runtime_module
from mi_fitness_mcp.adapters.mi_fitness_cloud import LOGIN_PREFIX, MiFitnessCloudAdapter
from mi_fitness_mcp.config import Config

errors = cast(Any, importlib.import_module("mi_fitness_mcp.errors"))
AuthenticationError = errors.AuthenticationError
ProtocolError = errors.ProtocolError


class FakeHeaders:
    def __init__(self, cookies: list[str]):
        self.cookies = cookies

    def get_list(self, name: str) -> list[str]:
        return self.cookies if name.lower() == "set-cookie" else []


class FakeResponse:
    def __init__(self, text: str = "", cookies: list[str] | None = None):
        self.text = text
        self.headers = FakeHeaders(cookies or [])

    def raise_for_status(self) -> None:
        return None


class FakeClient:
    def __init__(self, responses: list[FakeResponse]):
        self.responses = responses
        self.closed = False
        self.requests: list[str] = []

    async def get(self, url: str, **kwargs: Any) -> FakeResponse:
        self.requests.append(url)
        return self.responses.pop(0)

    async def aclose(self) -> None:
        self.closed = True


def _login_response(payload: Any) -> FakeResponse:
    return FakeResponse((LOGIN_PREFIX + json.dumps(payload).encode()).decode())


def _valid_payload(pass_token: str = "refreshed") -> dict[str, Any]:
    return {
        "passToken": pass_token,
        "userId": 12345,
        "ssecurity": base64.b64encode(b"security").decode(),
        "location": "https://account.xiaomi.com/redirect",
    }


@pytest.mark.asyncio
async def test_login_with_token_validates_then_updates_state():
    adapter = MiFitnessCloudAdapter(user_id="old-user", pass_token="old-token")
    client = FakeClient(
        [_login_response(_valid_payload()), FakeResponse(cookies=["serviceToken=abc; Path=/"])]
    )
    cast(Any, adapter)._client = client

    await adapter._login_with_token("old-user", "old-token")

    assert adapter.user_id == "12345"
    assert adapter.pass_token == "refreshed"
    assert cast(Any, adapter)._ssecurity == b"security"
    assert cast(Any, adapter)._cookies == "serviceToken=abc"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "response",
    [
        FakeResponse("not-prefixed"),
        FakeResponse((LOGIN_PREFIX + b"not-json").decode()),
    ],
)
async def test_login_rejects_malformed_payload_without_mutating_state(response):
    adapter = MiFitnessCloudAdapter(user_id="old-user", pass_token="old-token")
    cast(Any, adapter)._client = FakeClient([response])

    with pytest.raises(ProtocolError):
        await adapter._login_with_token("old-user", "old-token")

    assert adapter.user_id == "old-user"
    assert adapter.pass_token == "old-token"
    assert cast(Any, adapter)._ssecurity == b""


@pytest.mark.asyncio
async def test_login_rejects_missing_fields_without_mutating_state():
    adapter = MiFitnessCloudAdapter(user_id="old-user", pass_token="old-token")
    cast(Any, adapter)._client = FakeClient([_login_response({"userId": 12345})])

    with pytest.raises(AuthenticationError):
        await adapter._login_with_token("old-user", "old-token")

    assert adapter.user_id == "old-user"
    assert adapter.pass_token == "old-token"


@pytest.mark.asyncio
async def test_login_rejects_invalid_base64_without_mutating_state():
    payload = _valid_payload()
    payload["ssecurity"] = "%%%invalid%%%"
    adapter = MiFitnessCloudAdapter(user_id="old-user", pass_token="old-token")
    cast(Any, adapter)._client = FakeClient([_login_response(payload)])

    with pytest.raises(ProtocolError):
        await adapter._login_with_token("old-user", "old-token")

    assert adapter.user_id == "old-user"
    assert adapter.pass_token == "old-token"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("failure", "category"),
    [
        (AuthenticationError("token rejected"), "authentication"),
        (httpx.ConnectError("network down"), "network"),
    ],
)
async def test_failed_connect_closes_client_and_exposes_sanitized_diagnostic(
    monkeypatch, failure, category
):
    client = FakeClient([])
    adapter = cast(Any, MiFitnessCloudAdapter)(
        user_id="user-123",
        pass_token="secret-token",
        client_factory=lambda: client,
    )

    async def fail_login(user_id, pass_token):
        raise failure

    monkeypatch.setattr(adapter, "_login_with_token", fail_login)

    assert await adapter.connect() is False
    assert client.closed is True
    assert cast(Any, adapter)._client is None
    assert adapter.last_error is not None
    assert adapter.last_error["category"] == category
    assert "secret-token" not in json.dumps(adapter.last_error)
    assert "token rejected" not in json.dumps(adapter.last_error)


@pytest.mark.asyncio
async def test_runtime_persists_refreshed_token_and_closes_adapter(monkeypatch, tmp_path):
    saved = []

    class Adapter:
        user_id = "user-1"
        pass_token = "new-token"
        region = "ru"
        last_error = None
        closed = False

        async def connect(self):
            return True

        def get_user_id(self):
            return self.user_id

        def get_available_data_types(self):
            return ["daily_activity"]

        async def close(self):
            self.closed = True

    adapter = Adapter()
    monkeypatch.setattr(
        runtime_module,
        "MiFitnessCloudAdapter",
        lambda **kwargs: adapter,
    )
    monkeypatch.setattr(
        runtime_module,
        "save_mi_fitness_token",
        lambda user_id, pass_token: saved.append((user_id, pass_token)),
    )

    runtime = await runtime_module.create_runtime(
        Config(mode="mi_fitness_cloud", database_path=tmp_path / "runtime.db"),
        ("user-1", "old-token"),
    )
    await runtime.close()

    assert saved == [("user-1", "new-token")]
    assert adapter.closed is True


def test_credential_store_migrates_legacy_entries(monkeypatch):
    auth_module = cast(Any, auth)
    passwords = {
        (auth.SERVICE_NAME, auth_module.LEGACY_USER_ACCOUNT): "legacy-user",
        (auth.SERVICE_NAME, auth_module.LEGACY_TOKEN_ACCOUNT): "legacy-token",
    }

    monkeypatch.setattr(
        auth.keyring,
        "get_password",
        lambda service, account: passwords.get((service, account)),
    )
    monkeypatch.setattr(
        auth.keyring,
        "set_password",
        lambda service, account, value: passwords.__setitem__((service, account), value),
    )
    monkeypatch.setattr(
        auth.keyring,
        "delete_password",
        lambda service, account: passwords.pop((service, account)),
    )

    assert auth.load_mi_fitness_token() == ("legacy-user", "legacy-token")
    stored = json.loads(passwords[(auth.SERVICE_NAME, auth.ACCOUNT_NAME)])
    assert stored == {"user_id": "legacy-user", "pass_token": "legacy-token", "version": 1}
    assert (auth.SERVICE_NAME, auth_module.LEGACY_USER_ACCOUNT) not in passwords
    assert (auth.SERVICE_NAME, auth_module.LEGACY_TOKEN_ACCOUNT) not in passwords
