import argparse
import asyncio
import os
from pathlib import Path


def main(arguments: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="openlambda", description="Piattaforma locale di funzioni")
    commands = parser.add_subparsers(dest="command", required=True, metavar="{serve,publish}")
    commands.add_parser("serve", help="avvia il servizio sulla porta 8080")
    commands.add_parser("publish", help="pubblica la bozza di una funzione").add_argument("name")
    choice = parser.parse_args(arguments)

    data = Path(os.environ.get("OPENLAMBDA_DATA", "data"))
    environments = Path(os.environ.get("OPENLAMBDA_ENVIRONMENTS", data / ".environments"))

    if choice.command == "serve":
        import uvicorn

        from openlambda.server import create_app

        host = os.environ.get("OPENLAMBDA_HOST", "127.0.0.1")
        port = int(os.environ.get("OPENLAMBDA_PORT", "8080"))
        # access_log would write the call params; outcomes and durations are already in the call log
        uvicorn.run(create_app(data, environments), host=host, port=port, access_log=False)
        return

    from openlambda.environments import prepare
    from openlambda.functions import EngineError, function_folder, publish

    try:
        asyncio.run(prepare(environments, function_folder(data, choice.name) / "draft"))
        print(choice.name, publish(data, choice.name))
    except (EngineError, ValueError) as e:
        raise SystemExit(f"{choice.name} non pubblicata: {e}") from None
