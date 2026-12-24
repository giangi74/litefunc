import argparse
import asyncio
import os
from pathlib import Path

from openlambda.i18n import choose_language, language, t


def main(arguments: list[str] | None = None) -> None:
    system = os.environ.get("LC_ALL") or os.environ.get("LC_MESSAGES") or os.environ.get("LANG") or ""
    language.set(choose_language(system))
    parser = argparse.ArgumentParser(prog="openlambda", description=t("cli.description"))
    commands = parser.add_subparsers(dest="command", required=True, metavar="{serve,publish}")
    commands.add_parser("serve", help=t("cli.serve"))
    commands.add_parser("publish", help=t("cli.publish")).add_argument("name")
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
        raise SystemExit(t("cli.not_published", name=choice.name, reason=e)) from None
