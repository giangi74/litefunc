import argparse
import asyncio
import os
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

from litefunc.i18n import choose_language, language, t
from litefunc.sandbox import confine


def main(arguments: list[str] | None = None) -> None:
    system = os.environ.get("LC_ALL") or os.environ.get("LC_MESSAGES") or os.environ.get("LANG") or ""
    language.set(choose_language(system))
    confine()  # before any thread starts: a filter holds only for the thread that sets it, and for what that starts
    parser = argparse.ArgumentParser(prog="litefunc", description=t("cli.description"))
    commands = parser.add_subparsers(dest="command", required=True, metavar="{serve,console,publish,token}")
    commands.add_parser("serve", help=t("cli.serve"))
    commands.add_parser("console", help=t("cli.console"))
    commands.add_parser("publish", help=t("cli.publish")).add_argument("name", metavar=t("cli.name_shape"))
    actions = commands.add_parser("token", help=t("cli.token")).add_subparsers(dest="action", required=True, metavar="{create}")
    actions.add_parser("create", help=t("cli.token_create")).add_argument("name", metavar=t("cli.token_name"))
    choice = parser.parse_args(arguments)

    data = Path(os.environ.get("LITEFUNC_DATA", "data"))
    environments = Path(os.environ.get("LITEFUNC_ENVIRONMENTS", data / ".environments"))

    if choice.command in ("serve", "console"):
        import uvicorn

        from litefunc.sandbox import isolation

        serving = choice.command == "serve"
        for old in (data / "functions", data / "chains"):
            if old.exists():
                print(t("cli.old_folder", folder=old), file=sys.stderr)
        host = os.environ.get("LITEFUNC_HOST", "127.0.0.1")
        port = int(os.environ.get("LITEFUNC_PORT") or (8080 if serving else 8081))
        # access_log would write the call params; outcomes and durations are already in the call log
        # Docker kills the service ten seconds after asking it to stop: the calls get half of them, then the schedules are
        # interrupted and say so in the log
        if serving:
            from litefunc.server import create_engine
            from litefunc.state import hold

            lock = hold(data)  # noqa: F841  (it lasts as long as this variable)
            app = create_engine(data, environments)
        else:
            from litefunc.console import create_console

            app = create_console(data, environments, os.environ.get("LITEFUNC_FUNCTIONS_URL") or None)  # only shown: it decides nothing
        found = isolation()  # the check now: no call has to wait for it
        if not found.active:
            detail = " ".join(found.detail.split())  # what bwrap says can take more lines
            reason = t(f"isolation.{found.reason}") + (f" ({detail})" if detail else "")
            print(t("cli.not_isolated", reason=reason), file=sys.stderr)
        uvicorn.run(app, host=host, port=port, access_log=False, timeout_graceful_shutdown=5)
        return

    from litefunc.actions import add, described
    from litefunc.functions import EngineError

    if choice.command == "token":
        from litefunc.tokens import Tokens

        expires = (datetime.now(UTC) + timedelta(days=90)).isoformat()
        try:
            token, secret = Tokens(data).create(choice.name, "management", {}, expires)
        except EngineError as e:
            raise SystemExit(str(e)) from None
        add(data, "token.create", 201, detail=described(token))
        # the secret alone on stdout, so that a script can collect it
        print(t("cli.token_created", id=token.id, name=token.name, expires=token.expires), file=sys.stderr)
        print(secret)
        return

    from litefunc.environments import publish_draft
    from litefunc.projects import project_folder

    project, _, name = choice.name.partition("/")
    try:
        if not project or not name:
            raise ValueError(t("cli.name"))
        version, created = asyncio.run(publish_draft(environments, project_folder(data, project), name))
    except (EngineError, ValueError) as e:
        raise SystemExit(t("cli.not_published", name=choice.name, reason=e)) from None
    if created:
        add(data, "function.publish", 200, project=project, target=name, detail=f"v{version}")
    else:
        print(t("publish.same", name=choice.name, version=version), file=sys.stderr)
    print(choice.name, version)
