from dataclasses import dataclass

from mi_fitness_mcp.adapters.mi_fitness_cloud import MiFitnessCloudAdapter
from mi_fitness_mcp.auth import save_mi_fitness_token
from mi_fitness_mcp.config import Config, save_config
from mi_fitness_mcp.services.query_service import QueryService
from mi_fitness_mcp.services.sync_service import SyncService
from mi_fitness_mcp.storage import Database

Credentials = tuple[str | None, str | None]


@dataclass(slots=True)
class RuntimeContext:
    config: Config
    db: Database
    adapter: MiFitnessCloudAdapter | None
    sync_service: SyncService | None
    query_service: QueryService

    async def close(self) -> None:
        if self.adapter:
            await self.adapter.close()


async def create_runtime(config: Config, credentials: Credentials) -> RuntimeContext:
    db = Database(config.database_path, busy_timeout=config.busy_timeout)
    adapter: MiFitnessCloudAdapter | None = None
    user_id, pass_token = credentials

    try:
        if config.mode == "mi_fitness_cloud" and user_id and pass_token:
            adapter = MiFitnessCloudAdapter(
                user_id=user_id,
                pass_token=pass_token,
                region=config.region,
                timezone=config.timezone,
                persist_region=lambda region: save_config(
                    config.model_copy(update={"region": region})
                ),
            )
            connected = await adapter.connect()
            if connected and adapter.pass_token and adapter.pass_token != pass_token:
                save_mi_fitness_token(adapter.get_user_id() or user_id, adapter.pass_token)

        runtime_user_id = adapter.get_user_id() if adapter else None
        sync_service = SyncService(adapter, db) if adapter else None
        query_service = QueryService(db, runtime_user_id or "unknown")
        return RuntimeContext(
            config=config,
            db=db,
            adapter=adapter,
            sync_service=sync_service,
            query_service=query_service,
        )
    except Exception:
        if adapter:
            await adapter.close()
        raise
