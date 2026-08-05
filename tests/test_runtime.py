from typing import Any, cast

import pytest

from mi_fitness_mcp.adapters.mi_fitness_cloud import MiFitnessCloudAdapter
from mi_fitness_mcp.config import Config
from mi_fitness_mcp.runtime import RuntimeContext
from mi_fitness_mcp.services.query_service import QueryService
from mi_fitness_mcp.storage import Database


class _Client:
    def __init__(self):
        self.closed = False

    async def aclose(self):
        self.closed = True


@pytest.mark.asyncio
async def test_runtime_close_closes_adapter_client(tmp_path):
    client = _Client()
    adapter = MiFitnessCloudAdapter(user_id="account-1234", pass_token="secret")
    adapter._client = cast(Any, client)
    adapter._connected = True
    config = Config(mode="mi_fitness_cloud", database_path=tmp_path / "runtime.db")
    db = Database(config.database_path)
    runtime = RuntimeContext(
        config=config,
        db=db,
        adapter=adapter,
        sync_service=None,
        query_service=QueryService(db, "account-1234"),
    )

    await runtime.close()

    assert client.closed is True
    assert adapter.is_connected() is False
