"""CLI for Mi Fitness MCP."""

import argparse
import asyncio
import getpass
import os
import sys

from mi_fitness_mcp.auth import (
    load_mi_fitness_token,
    mask_account_id,
    sanitize_diagnostic,
    save_mi_fitness_token,
)
from mi_fitness_mcp.config import Config, get_config_path, load_config, save_config
from mi_fitness_mcp.runtime import create_runtime
from mi_fitness_mcp.server import main as server_main

PROGRAM_NAME = "mi-fitness-mcp"


def cmd_setup(args):
    print(f"{PROGRAM_NAME} - Setup Wizard")
    print("=" * 50)
    print()
    user_id = args.user_id or os.getenv("MI_FITNESS_USER_ID")
    if not user_id:
        user_id = input("Mi Fitness user_id: ").strip()

    pass_token = args.pass_token
    if pass_token:
        print(
            "⚠️  --pass-token is deprecated because command-line arguments may be visible; "
            "use --pass-token-stdin, MI_FITNESS_PASS_TOKEN, or the hidden prompt.",
            file=sys.stderr,
        )
    elif args.pass_token_stdin:
        pass_token = sys.stdin.readline().strip()
    else:
        pass_token = os.getenv("MI_FITNESS_PASS_TOKEN")
    if not pass_token:
        pass_token = getpass.getpass("Mi Fitness passToken: ").strip()

    region = args.region or os.getenv("MI_FITNESS_REGION")
    if not region:
        region = input("Region [ru]: ").strip() or "ru"
    if not user_id or not pass_token:
        print("❌ Требуются user_id и passToken")
        sys.exit(1)
    save_mi_fitness_token(user_id, pass_token)
    config = Config(mode="mi_fitness_cloud", region=region)
    save_config(config)
    print("✅ Mi Fitness конфигурация сохранена!")
    print(f"   User ID: {mask_account_id(user_id)}")
    print(f"   Region: {config.region}")


async def cmd_doctor_async(args):
    print(f"{PROGRAM_NAME} - Doctor")
    print("=" * 50)
    print()
    config_path = get_config_path()
    print(f"Конфигурация: {config_path}")

    if not config_path.exists():
        print("❌ Конфигурация не найдена")
        print(f"   Запустите: {PROGRAM_NAME} setup")
        sys.exit(1)

    try:
        config = load_config()
        print("✅ Конфигурация загружена")
        print(f"   Режим: {config.mode}")
        credentials = load_mi_fitness_token()
        user_id, pass_token = credentials
        if user_id and pass_token:
            print("✅ Mi Fitness credentials найдены")
            print(f"   User ID: {mask_account_id(user_id)}")
            print(f"   Region: {config.region}")
        else:
            print("❌ Mi Fitness credentials не найдены")
            print(f"   Запустите: {PROGRAM_NAME} setup")

        database_existed = config.database_path.exists()
        runtime = await create_runtime(config, credentials)
        try:
            adapter = runtime.adapter
            if user_id and pass_token and adapter:
                connected = adapter.is_connected()
                print(f"   Подключение: {'✅' if connected else '❌'}")
                if connected:
                    print(f"   Определённый регион: {adapter.region}")
                    print(f"   Типы данных: {', '.join(adapter.get_available_data_types())}")
                elif adapter.last_error:
                    print(f"   Категория ошибки: {adapter.last_error['category']}")

            print()
            print(f"База данных: {config.database_path}")
            if database_existed:
                print("✅ База данных доступна")
            else:
                print("ℹ️  База данных создана")
        finally:
            await runtime.close()
    except Exception:
        print("❌ Ошибка загрузки конфигурации или диагностики")
        sys.exit(1)


def cmd_doctor(args):
    asyncio.run(cmd_doctor_async(args))


async def cmd_sync_async(args):
    print(f"{PROGRAM_NAME} - Sync")
    print("=" * 50)
    print()

    try:
        config = load_config()
    except Exception:
        print("❌ Ошибка загрузки конфигурации")
        sys.exit(1)

    if config.mode == "not_configured":
        print("❌ Сервер не настроен")
        print(f"   Запустите: {PROGRAM_NAME} setup")
        sys.exit(1)

    user_id, pass_token = load_mi_fitness_token()
    if not user_id or not pass_token:
        print("❌ Mi Fitness credentials не найдены")
        print(f"   Запустите: {PROGRAM_NAME} setup")
        sys.exit(1)

    runtime = await create_runtime(config, (user_id, pass_token))
    try:
        adapter = runtime.adapter
        sync_service = runtime.sync_service
        if not adapter or not adapter.is_connected() or not sync_service:
            print("❌ Не удалось подключиться к Mi Fitness API")
            sys.exit(1)

        data_types = [args.type] if args.type else adapter.get_available_data_types()
        print(f"Синхронизация {len(data_types)} типов данных...")
        print()
        for data_type in data_types:
            try:
                result = await sync_service.sync_data_type(
                    data_type=data_type,
                    start_date=args.start_date,
                    end_date=args.end_date,
                )
                print(
                    f"✅ {data_type}: {result['added']} добавлено, "
                    f"{result['updated']} обновлено"
                )
            except Exception as e:
                error = sanitize_diagnostic(e, user_id=user_id, pass_token=pass_token)
                print(f"❌ {data_type}: {error}")

        print()
        print("Синхронизация завершена!")
    finally:
        await runtime.close()


def cmd_sync(args):
    asyncio.run(cmd_sync_async(args))


def main():
    parser = argparse.ArgumentParser(
        prog=PROGRAM_NAME, description="MCP server for Mi Fitness data"
    )
    subparsers = parser.add_subparsers(dest="command", help="Available commands")
    subparsers.add_parser("serve", help="Run MCP server")

    setup_parser = subparsers.add_parser("setup", help="Configure the server")
    setup_parser.add_argument("--mode", choices=["mi_fitness_cloud"], help="Setup mode")
    setup_parser.add_argument("--user-id", help="Mi Fitness user ID")
    setup_parser.add_argument(
        "--pass-token",
        help="Deprecated/insecure: Mi Fitness passToken in command-line arguments",
    )
    setup_parser.add_argument(
        "--pass-token-stdin",
        action="store_true",
        help="Read Mi Fitness passToken from standard input",
    )
    setup_parser.add_argument("--region", help="Cloud region")

    subparsers.add_parser("doctor", help="Check configuration and diagnose issues")

    sync_parser = subparsers.add_parser("sync", help="Sync data from source")
    sync_parser.add_argument(
        "--type",
        choices=["daily_activity", "body_measurements", "heart_rate", "workouts"],
        help="Type of data to sync",
    )
    sync_parser.add_argument("--start-date", help="Start date (YYYY-MM-DD)")
    sync_parser.add_argument("--end-date", help="End date (YYYY-MM-DD)")

    args = parser.parse_args()
    if args.command == "serve" or args.command is None:
        asyncio.run(server_main())
    elif args.command == "setup":
        cmd_setup(args)
    elif args.command == "doctor":
        cmd_doctor(args)
    elif args.command == "sync":
        cmd_sync(args)
    else:
        parser.print_help()
        sys.exit(1)


if __name__ == "__main__":
    main()
