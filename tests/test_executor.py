import asyncio
import fcntl
import json
import os
import shutil
import subprocess
import sys
import time

import pytest

from litefunc import executor as executor_module
from litefunc import sandbox
from litefunc.environments import prepare
from litefunc.executor import ADAPTER, Executor, FunctionRequest
from litefunc.functions import EngineError, Settings, read_settings
from litefunc.places import Places


@pytest.fixture
def run(make, environments, tmp_path):
    def _run(code, body=b"", yaml="", requirements="", env=None, attachments=(), executor=None, **fields):
        folder = make("f", code, yaml, requirements)
        exchange = tmp_path / "exchange"
        shutil.rmtree(exchange, ignore_errors=True)
        exchange.mkdir()
        (exchange / "body").write_bytes(body)
        (exchange / "files").mkdir()
        for number, content in enumerate(attachments):
            (exchange / "files" / str(number)).write_bytes(content)
        request = FunctionRequest(**{"method": "POST", "path": "", "params": {}, "headers": {}, "files": {}} | fields)
        return asyncio.run(
            (executor or Executor(environments, Places(1, 0))).run(folder, read_settings(folder), env or {}, request, exchange)
        )

    return _run


def counts(executor):
    """How many run, and how many wait."""
    return executor.places.running.total(), len(executor.places.queue)


def test_counters_after_a_cancel(make, environments, tmp_path):
    folder = make("f", "import time\ndef handler(event, context): time.sleep(30)")
    executor = Executor(environments, Places(1, 0))

    async def call(name):
        exchange = tmp_path / name
        exchange.mkdir()
        (exchange / "body").write_bytes(b"")
        request = FunctionRequest("POST", "", {}, {}, {})
        await executor.run(folder, read_settings(folder), {}, request, exchange)

    async def scenario():
        first, second = asyncio.create_task(call("a")), asyncio.create_task(call("b"))
        while counts(executor) != (1, 1):
            await asyncio.sleep(0.01)
        second.cancel()
        await asyncio.gather(second, return_exceptions=True)
        assert counts(executor) == (1, 0)
        first.cancel()
        await asyncio.gather(first, return_exceptions=True)
        assert counts(executor) == (0, 0)

    asyncio.run(asyncio.wait_for(scenario(), 60))


def test_dict_becomes_json(run):
    e = run("def handler(event, context): return {'città': 'Forlì'}")
    assert (e.status, e.type, e.body) == (200, "application/json", '{"città": "Forlì"}'.encode())
    assert e.error is None and e.duration_ms >= 0


@pytest.mark.parametrize(
    "value, status, type, body",
    [
        ("'ciao è'", 200, "text/plain; charset=utf-8", "ciao è".encode()),
        ("b'\\x00\\xff'", 200, "application/octet-stream", b"\x00\xff"),
        ("5", 200, "application/json", b"5"),
        ("[]", 200, "application/json", b"[]"),
        ("None", 204, None, b""),
    ],
)
def test_results(run, value, status, type, body):
    e = run(f"def handler(event, context): return {value}")
    assert (e.status, e.type, e.body) == (status, type, body)


def test_response_controls_every_detail(run):
    e = run("""
        from litefunc import Response
        def handler(event, context):
            return Response("<a/>", "application/xml", 201, {"X-Test": "1"})
    """)
    assert (e.status, e.type, e.headers, e.body) == (201, "application/xml", {"X-Test": "1"}, b"<a/>")


def test_stop_is_a_response(run):
    e = run("""
        from litefunc import Stop
        def handler(event, context): return Stop("x", "text/csv", 201, {"X-Test": "1"})
    """)
    assert (e.status, e.type, e.headers, e.body, e.stop) == (201, "text/csv; charset=utf-8", {"X-Test": "1"}, b"x", True)
    assert not run("def handler(event, context): return 1").stop


def test_response_defaults(run):
    e = run("""
        from litefunc import Response
        def handler(event, context): return Response({"a": 1}, status=404)
    """)
    assert (e.status, e.type, e.body) == (404, "application/json", b'{"a": 1}')


def test_text_with_type_declares_charset(run):
    e = run("""
        from litefunc import Response
        def handler(event, context): return Response("è", "text/html")
    """)
    assert e.type == "text/html; charset=utf-8"


def test_bytes_with_type_stay_as_declared(run):
    e = run("""
        from litefunc import Response
        def handler(event, context): return Response(b"x", "text/html")
    """)
    assert e.type == "text/html"


@pytest.mark.parametrize("status", ["'200'", "99", "1000", "True"])
def test_response_with_invalid_status(run, status):
    e = run(f"""
        from litefunc import Response
        def handler(event, context): return Response("x", status={status})
    """)
    assert e.status == 500 and "stato" in e.error


def test_event(run):
    body = '{"a": "è"}'.encode() + b"\r\n"
    e = run(
        """
        def handler(event, context):
            f = event.files["doc"]
            return [event.method, event.path, event.params, event.headers["x-a"],
                    list(event.body), event.text, event.json(),
                    f.name, f.type, open(f.path, "rb").read().decode(), [x.name for x in event.files["two"]]]
        """,
        body,
        method="PUT",
        path="/a/b",
        params={"p": ["1", "2"]},
        headers={"x-a": "v"},
        files={
            "doc": {"path": "files/0", "name": "d.txt", "type": "text/plain"},
            "two": [{"path": "files/0", "name": n, "type": None} for n in "xy"],
        },
        attachments=[b"data"],
    )
    import json

    assert e.error is None, e.log
    assert json.loads(e.body) == [
        "PUT", "/a/b", {"p": ["1", "2"]}, "v", list(body), body.decode(), {"a": "è"},
        "d.txt", "text/plain", "data", ["x", "y"],
    ]  # fmt: skip


@pytest.mark.parametrize("arguments, params, expected", [
    ("'a'", {"a": "x"}, "x"),
    ("'a', int", {"a": "3"}, 3),
    ("'a', int", {"a": " 3"}, 3),  # ?a=+3
    ("'a', float", {"a": "2.5"}, 2.5),
    ("'a', bool", {"a": "False"}, False),
    ("'a', date", {"a": "2026-12-27"}, "date 2026-12-27"),
    ("'a', int, 1", {}, 1),
    ("'a', int, 1", {"a": ""}, 1),
    ("'a', str, None", {}, None),
    ("'a', int", {"a": ["", "3"]}, 3),
    ("'a'", {"a": ["x"]}, "x"),
])  # fmt: skip
def test_param(run, arguments, params, expected):
    e = run(f"""
        from datetime import date
        def handler(event, context):
            value = event.param({arguments})
            return [f"date {{value}}" if isinstance(value, date) else value]
    """, params=params)  # fmt: skip
    assert e.body == json.dumps([expected]).encode(), e.log


@pytest.mark.parametrize("arguments, params, message", [
    ("'a'", {}, "manca il parametro «a»"),
    ("'a'", {"a": ["", ""]}, "manca il parametro «a»"),
    ("'a', str, 'x'", {"a": ["1", "2"]}, "il parametro «a» è ripetuto"),
    ("'a', int", {"a": "3.5"}, "il parametro «a» deve essere un numero intero"),
    ("'a', int, 1", {"a": "x"}, "il parametro «a» deve essere un numero intero"),
    ("'a', int", {"a": "12_3"}, "il parametro «a» deve essere un numero intero"),
    ("'a', float", {"a": "1_0.5"}, "il parametro «a» deve essere un numero"),
    ("'a', float", {"a": "nan"}, "il parametro «a» deve essere un numero"),
    ("'a', float", {"a": "1e999"}, "il parametro «a» deve essere un numero"),
    ("'a', bool", {"a": "1"}, "il parametro «a» deve essere true o false"),
    *(("'a', date", {"a": day}, "il parametro «a» deve essere una data come 2026-12-27")
      for day in ("27/12/2026", "2026-02-30", "20261227", "2026-W52-7", "2026-12-27T09:30")),
])  # fmt: skip
def test_param_rejects(run, arguments, params, message):
    e = run(f"from datetime import date\ndef handler(event, context): return event.param({arguments})", params=params)
    assert (e.status, e.error) == (422, message)


@pytest.mark.parametrize("kind", ["int", "float", "bool", "date"])
def test_a_rejected_value_is_not_in_the_log(run, kind):
    e = run(f"from datetime import date\ndef handler(event, context): return event.param('a', {kind})", params={"a": "topsecret"})
    assert e.status == 422 and "topsecret" not in e.error + e.log


@pytest.mark.parametrize("fields, body", [
    ("name=str", {"name": "Anna", "age": 30}),
    ("a=int, b=float, c=float, d=bool, e=list, f=dict", {"a": 1, "b": 2, "c": 2.5, "d": True, "e": [], "f": {}}),
    ("a=float", {"a": 10**400}),
    ("**{'self': str, 'fields': int, 'first-name': str}", {"self": "x", "fields": 1, "first-name": "y"}),
    ("", [1]),
])  # fmt: skip
def test_json_fields(run, fields, body):
    assert json.loads(run(f"def handler(event, context): return event.json({fields})", json.dumps(body).encode()).body) == body


@pytest.mark.parametrize("fields, body, message", [
    ("a=str", ["a"], "il corpo deve essere un oggetto JSON"),
    ("a=str, b=str", {"a": "x"}, "nel JSON manca il campo «b»"),
    ("a=str", {"a": 5}, "nel JSON il campo «a» deve essere un testo"),
    ("a=str", {"a": None}, "nel JSON il campo «a» deve essere un testo"),
    ("a=int", {"a": "3"}, "nel JSON il campo «a» deve essere un numero intero"),
    ("a=int", {"a": True}, "nel JSON il campo «a» deve essere un numero intero"),
    ("a=float", {"a": True}, "nel JSON il campo «a» deve essere un numero"),
    ("a=float", {"a": float("nan")}, "nel JSON il campo «a» deve essere un numero"),
    ("a=float", {"a": float("inf")}, "nel JSON il campo «a» deve essere un numero"),
    ("a=bool", {"a": 1}, "nel JSON il campo «a» deve essere true o false"),
    ("a=list", {"a": {}}, "nel JSON il campo «a» deve essere un elenco"),
    ("a=dict", {"a": []}, "nel JSON il campo «a» deve essere un oggetto"),
])  # fmt: skip
def test_json_rejects(run, fields, body, message):
    e = run(f"def handler(event, context): return event.json({fields})", json.dumps(body).encode())
    assert (e.status, e.error) == (422, message)


@pytest.mark.parametrize("reading", ["param('a', list)", "param('a', [int])", "json(a=date)", "json(a=None)", "json(a=[str])"])
def test_type_not_allowed(run, reading):
    e = run(f"from datetime import date\ndef handler(event, context): return event.{reading}", b"{}")
    assert e.status == 500 and "tipo non ammesso" in e.error and e.error.endswith("(handler.py, riga 2)")


ONE, UNNAMED = {"path": "/x", "name": "a.txt", "type": None}, {"path": "/y", "name": "", "type": None}


@pytest.mark.parametrize("files, status, result", [
    ({"doc": ONE}, 200, "a.txt"),
    ({"doc": [UNNAMED, ONE]}, 200, "a.txt"),
    ({}, 422, "manca il file nel campo «doc»"),
    ({"doc": UNNAMED}, 422, "manca il file nel campo «doc»"),
    ({"doc": [ONE, ONE]}, 422, "serve un solo file nel campo «doc»"),
])  # fmt: skip
def test_file(run, files, status, result):
    e = run("def handler(event, context): return event.file('doc').name", files=files)
    assert (e.status, e.error or e.body.decode()) == (status, result)


def test_text_uses_declared_charset(run):
    e = run(
        "def handler(event, context): return event.text",
        "è".encode("latin-1"),
        headers={"content-type": "text/plain; charset=ISO-8859-1"},
    )
    assert e.body.decode() == "è"


def test_context(run):
    e = run(
        """
        import os
        def handler(event, context):
            context.log.info("note è")
            print("printed")
            return [str(context.folder) == os.getcwd(), context.env["A"], os.environ["A"], context.env.get("PATH")]
        """,
        env={"A": "1"},
    )
    assert e.body == b'[true, "1", "1", null]'
    assert "note è" in e.log and "printed" in e.log


def test_context_can_be_made_from_the_first_three_values(run):
    """As before the others were added: a function may do it to try its own code."""
    e = run("""
        from litefunc import Context
        def handler(event, context):
            mine = Context(context.folder, {}, context.log)
            return [mine.test, mine.attempt, mine.schedule, mine.due, mine.previous, mine.last_attempt]
    """)
    assert e.body == b"[false, 1, null, null, null, true]", e.error


def test_a_star_import_brings_only_what_is_meant_to_be_used(run):
    e = run("""
        import datetime as date
        from litefunc import *
        def handler(event, context):
            date.timedelta()
            return [name for name in ("Response", "InvalidData", "Failure", "Stop", "Event", "Context", "File") if name not in globals()]
    """)
    assert e.body == b"[]", e.error


def test_dates_become_text(run):
    e = run("""
        from datetime import date, datetime
        from zoneinfo import ZoneInfo
        def handler(event, context):
            day = date(2026, 12, 30)
            return {"day": day, "at": datetime(2026, 12, 30, 7, tzinfo=ZoneInfo("Europe/Rome")), "days": [day]}
    """)
    assert e.error is None and json.loads(e.body) == {"day": "2026-12-30", "at": "2026-12-30T07:00:00+01:00", "days": ["2026-12-30"]}
    alone = run("import datetime\ndef handler(event, context): return datetime.date(2026, 12, 30)")
    assert (alone.type, alone.body) == ("application/json", b'"2026-12-30"')


@pytest.mark.parametrize("value, reason", [
    ("{1}", "Object of type set is not JSON serializable"),
    ("[object()]", "Object of type object is not JSON serializable"),
    ("{__import__('datetime').date(2026, 12, 30): 1}", "keys must be str, int, float, bool or None, not date"),
])  # fmt: skip
def test_what_is_not_json_is_still_an_error(run, value, reason):
    e = run(f"def handler(event, context): return {value}")
    assert e.status == 500 and reason in e.error


def test_modules_next_to_handler(run, make):
    (make("f") / "helper.py").write_text("V = 7")
    assert run("import helper\ndef handler(event, context): return helper.V").body == b"7"


def test_engine_environment_is_hidden(run, monkeypatch):
    monkeypatch.setenv("ENGINE_SECRET", "x")
    e = run("import os\ndef handler(event, context): return 'ENGINE_SECRET' in os.environ")
    assert e.body == b"false"


def test_engine_libraries_are_hidden(run):
    e = run("import starlette\ndef handler(event, context): return 1")
    assert e.status == 500 and "ModuleNotFoundError" in e.error


def test_error_with_line(run):
    e = run("def handler(event, context):\n    raise ValueError('no')\n")
    assert (e.status, e.error) == (500, "ValueError: no (handler.py, riga 2)")
    assert "Traceback" in e.log


def test_error_inside_a_library_points_to_the_function_line(run):
    e = run("import json\ndef handler(event, context):\n    return json.loads('{')\n")
    assert e.error.endswith("(handler.py, riga 3)")


def test_syntax_error(run):
    e = run("def handler(event, context):\n    return (\n")
    assert e.status == 500 and "SyntaxError" in e.error and "handler.py, riga 2" in e.error


def test_missing_handler(run):
    e = run("x = 1")
    assert e.status == 500 and "handler" in e.error


def test_sys_exit_is_an_error(run):
    e = run("import sys\ndef handler(event, context): sys.exit(0)")
    assert e.status == 500 and "SystemExit" in e.error


def test_invalid_data(run):
    e = run("""
        from litefunc import InvalidData
        def handler(event, context): raise InvalidData("missing a")
    """)
    assert (e.status, e.error) == (422, "missing a")


@pytest.mark.parametrize("arguments, status", [
    ("'gone', 404", 404), ("'gone'", 500), ("'gone', None", 500), ("'gone', status=599", 599), ("'gone', HTTPStatus.NOT_FOUND", 404),
])
def test_failure(run, arguments, status):
    e = run(f"from http import HTTPStatus\nfrom litefunc import Failure\ndef handler(event, context): raise Failure({arguments})")
    assert (e.status, e.error) == (status, "gone") and "Traceback" in e.log


def test_failure_of_ones_own(run):
    e = run("""
        from litefunc import Failure
        class NoStock(Failure):
            def __init__(self, item): self.item = item
        def handler(event, context): raise NoStock("apples")
    """)
    assert (e.status, e.error) == (500, "apples")


def test_a_kind_of_failure_can_have_its_status(run):
    code = "from litefunc import Failure\nclass NotFound(Failure): status = 404\ndef handler(event, context): raise NotFound('gone'{})"
    assert run(code.format("")).status == 404 and run(code.format(", 410")).status == 410


@pytest.mark.parametrize("status", ["399", "600", "200", "'404'", "True"])
def test_failure_with_invalid_status(run, status):
    e = run(f"from litefunc import Failure\ndef handler(event, context): raise Failure('gone', {status})")
    assert e.status == 500 and "da 400 a 599" in e.error and "gone" in e.log


@pytest.mark.parametrize("reading, body", [("json()", b"{"), ("json()", b"\xff"), ("text", b"\xff")])
def test_unreadable_body(run, reading, body):
    assert run(f"def handler(event, context): return event.{reading}", body).status == 422


@pytest.mark.parametrize("value", ["object()", "float('nan')", "{1, 2}"])
def test_result_not_json(run, value):
    e = run(f"def handler(event, context): return {value}")
    assert e.status == 500 and "JSON" in e.error


def test_timeout(run):
    start = time.monotonic()
    e = run(
        "import time\ndef handler(event, context):\n    print('before')\n    time.sleep(60)", yaml="timeout: 1"
    )
    assert time.monotonic() - start < 5
    assert e.status == 504 and "1 s" in e.error and "before" in e.log


def test_exit_without_result(run):
    e = run("import os\ndef handler(event, context): os._exit(3)")
    assert e.status == 500 and "3" in e.error


def test_child_left_running(run, tmp_path):
    start = time.monotonic()
    # the child keeps a lock while it lives: in the sandbox its number means nothing outside
    e = run("""
        import fcntl, os, subprocess, sys
        def handler(event, context):
            alive = os.open(os.path.join(sys.argv[1], "alive"), os.O_CREAT | os.O_RDWR)
            fcntl.flock(alive, fcntl.LOCK_EX)
            subprocess.Popen(["sleep", "60"], pass_fds=[alive])
    """)
    assert e.status == 204 and time.monotonic() - start < 5, e.error
    with (tmp_path / "exchange/alive").open() as alive:
        for _ in range(50):  # the kill is asynchronous
            try:
                fcntl.flock(alive, fcntl.LOCK_EX | fcntl.LOCK_NB)
                return
            except BlockingIOError:
                time.sleep(0.05)
    pytest.fail("il processo figlio è ancora attivo")


@pytest.mark.parametrize(
    "launch",
    [
        "threading.Thread(target=time.sleep, args=(60,)).start()",
        "multiprocessing.get_context('fork').Process(target=time.sleep, args=(60,)).start()",
        "multiprocessing.get_context('spawn').Process(target=time.sleep, args=(60,)).start()",
    ],
)
def test_pending_work_does_not_hold_the_response(run, launch):
    e = run(
        f"""
        import multiprocessing, threading, time
        def handler(event, context):
            {launch}
            print("last row", end="")
            return 1
        """,
        yaml="timeout: 5",
    )
    assert (e.status, e.body) == (200, b"1"), e.error
    assert e.duration_ms < 4000 and "last row" in e.log


def test_multiprocessing_spawn_does_not_rerun_the_function(run):
    e = run("""
        import multiprocessing
        from concurrent.futures import ProcessPoolExecutor
        def handler(event, context):
            print("executed")
            with ProcessPoolExecutor(1, mp_context=multiprocessing.get_context("spawn")) as p:
                return p.submit(abs, -7).result()
    """)
    assert e.body == b"7", e.log
    assert e.log.count("executed") == 1


def test_temporary_files_do_not_mix_with_the_exchange(run):
    e = run("""
        import os, tempfile
        def handler(event, context):
            for folder in (tempfile.gettempdir(), os.path.expanduser("~")):
                for name in ("error.json", "risultato", "body", "log.txt"):
                    with open(os.path.join(folder, name), "w") as f:
                        f.write("mio")
            return event.text
    """, b"original")
    assert (e.status, e.body) == (200, b"original"), e.error


def test_message_with_unencodable_characters(run):
    e = run("""
        from litefunc import InvalidData
        def handler(event, context): raise InvalidData("name " + event.json())
    """, b'"\\ud83d"')
    assert (e.status, e.error) == (422, "name ?")


def test_response_with_invalid_type(run):
    e = run("""
        from litefunc import Response
        def handler(event, context): return Response(b"x", 200)
    """)
    assert e.status == 500 and "tipo" in e.error


def test_huge_log_is_truncated(run):
    e = run("def handler(event, context): print('x' * 2_000_000); return 1")
    assert e.body == b"1" and len(e.log) < 300_000


def test_separate_libraries(make, environments):
    async def versions():
        one = make("one", requirements="six==1.16.0")
        two = make("two", requirements="six==1.17.0")
        return await asyncio.gather(prepare(environments, one), prepare(environments, two), prepare(environments, one))

    one, two, again = asyncio.run(versions())
    assert one == again != two
    assert list(one.parent.parent.glob("lib/python*/site-packages/six-1.16.0*"))
    assert list(two.parent.parent.glob("lib/python*/site-packages/six-1.17.0*"))


def test_a_project_can_be_a_link(data, project, make, tmp_path):
    """For example to another disk: its libraries are under the name that it has here."""
    make("f")
    (data / "projects/q").symlink_to(project.rename(tmp_path / "elsewhere"))
    folder, exchange = data / "projects/q/functions/f/draft", tmp_path / "exchange"
    (exchange / "files").mkdir(parents=True)
    (exchange / "body").touch()
    executor = Executor(tmp_path / "env", Places(1, 0))
    e = asyncio.run(executor.run(folder, read_settings(folder), {}, FunctionRequest("POST", "", {}, {}, {}), exchange))
    assert e.body == b"1" and os.listdir(tmp_path / "env") == ["q"]


def test_missing_requirement(make, environments):
    draft = make("f", requirements="six==0.0.0.1")
    for _ in range(2):  # the second attempt must not find a half-built environment
        with pytest.raises(EngineError, match="six") as e:
            asyncio.run(prepare(environments, draft))
        assert e.value.code == 500


@pytest.mark.skipif(not shutil.which("prlimit"), reason="the memory limit only exists on Linux")
def test_memory(run):
    e = run("def handler(event, context): return len(bytearray(300 << 20))", yaml="memory: 128")
    assert e.status == 500 and "MemoryError" in e.error


def test_unreadable_request_is_reported(tmp_path):
    """It can happen when memory runs out while reading a large form."""
    (tmp_path / "request.json").write_text("{")
    subprocess.run([sys.executable, str(ADAPTER), str(tmp_path), str(tmp_path)], check=False, capture_output=True)
    assert "JSONDecodeError" in json.loads((tmp_path / "error.json").read_text())["message"]


BURN = "end = time.process_time() + 0.3\n    while time.process_time() < end: pass\n"


def test_cpu_and_memory_of_the_call(run):
    e = run("def handler(event, context): return 1")
    small = e.memory
    assert 0 < e.cpu_ms < 5000 and 1_000_000 < small < 100_000_000
    e = run(f"import time\ndef handler(event, context):\n    data = b'x' * 150_000_000\n    {BURN}")
    assert e.cpu_ms >= 300 and small + 140_000_000 < e.memory < small + 200_000_000
    e = run("import time\ndef handler(event, context): time.sleep(0.5)")
    assert e.duration_ms >= 500 > e.cpu_ms  # waiting is not work
    e = run("def handler(event, context): return 1 / 0")
    assert e.status == 500 and e.cpu_ms > 0 and e.memory > 0


def test_memory_of_the_service_is_not_counted(run):
    ballast = b"x" * 300_000_000  # Linux would give a new process the peak of the one that starts it
    assert run("def handler(event, context): return 1").memory < 100_000_000 < len(ballast)


def test_cpu_and_memory_include_the_children(run):
    code = "import time; x = b'x' * 150_000_000; end = time.process_time() + 0.3\nwhile time.process_time() < end: pass"
    e = run(f"import subprocess, sys\ndef handler(event, context): subprocess.run([sys.executable, '-c', {code!r}], check=True)")
    assert e.status == 204 and e.cpu_ms >= 300 and e.memory > 150_000_000


@pytest.mark.skipif("resource" in sys.builtin_module_names, reason="built into this Python: no file can replace it")
def test_function_with_a_module_called_resource(run, make):
    (make("f") / "resource.py").write_text("name = 'mine'")
    assert run("import resource\ndef handler(event, context): return resource.name").body == b"mine"


@pytest.mark.skipif(sys.platform != "linux", reason="read from /proc")
def test_cpu_and_memory_after_a_timeout(run):
    e = run("def handler(event, context):\n    data = b'x' * 150_000_000\n    while True: pass", yaml="timeout: 1")
    assert e.status == 504 and 500 < e.cpu_ms < 3000 and e.memory > 150_000_000


# the function chooses the names of its processes, which Linux cuts at 15 bytes, also in the middle of a letter
@pytest.mark.skipif(sys.platform != "linux", reason="read from /proc")
@pytest.mark.parametrize("name", ["elaborazione-pù", ") 1 (\nx", "\rVmHWM:", "\rVmHWM: 9999999"])
def test_a_name_of_a_process_does_not_spoil_a_timeout(run, name):
    e = run(f"""
        import os, subprocess, tempfile
        def handler(event, context):
            program = os.path.join(tempfile.gettempdir(), {name!r})
            os.symlink("/bin/sleep", program)
            subprocess.run([program, "60"])
    """, yaml="timeout: 1")
    assert e.status == 504 and e.cpu_ms > 0 and 0 < e.memory < 1 << 30, e


def test_unknown_cpu_and_memory(run):
    e = run("import os\ndef handler(event, context): os._exit(3)")
    assert (e.status, e.cpu_ms, e.memory) == (500, None, None)


# ---------- the sandbox ----------


def test_other_projects_are_not_there(run, data, sandboxed):
    others = data / "projects/q/variables/v.env", data / "tokens.json", data / "projects/q"
    others[0].parent.mkdir(parents=True)
    for file in others[:2]:
        file.write_text("KEY=fake")
    e = run(f"""
        import os
        def handler(event, context):
            found = []
            for path in {[str(path) for path in others]!r}:
                try:
                    os.stat(path)
                except FileNotFoundError:
                    continue
                found.append(path)
            return [found, os.listdir({str(data / "projects")!r})]  # what leads to its own code is there, and nothing else
    """)
    assert json.loads(e.body) == [[], ["p"]], e.error


def test_a_version_cannot_change_itself(run, sandboxed):
    e = run("def handler(event, context): open(__file__, 'a')")
    assert e.status == 500 and "Read-only file system" in e.error, e.log


def test_other_libraries_cannot_be_changed(run, sandboxed):
    e = run("import os, sys\ndef handler(event, context): open(os.path.join(sys.prefix, 'x'), 'w')")
    assert e.status == 500 and "Read-only file system" in e.error, e.log


def test_temporary_files(run):
    code = """
        import os, tempfile
        def handler(event, context):
            folders = [tempfile.gettempdir(), os.environ["HOME"], *(["/tmp"] if event.text else [])]
            files = [os.path.join(folder, "x") for folder in folders]
            found = [file for file in files if os.path.exists(file)]
            for file in files:
                open(file, "w").close()
            return found
    """
    body = b"/tmp too" if os.environ.get("LITEFUNC_FILTERS") else b""  # outside the sandbox /tmp is that of the computer
    for _ in range(2):
        e = run(code, body)
        assert (e.status, e.body) == (200, b"[]"), e.error


def test_variables_reach_only_the_function(run, sandboxed):
    e = run("""
        import os
        from pathlib import Path
        def handler(event, context):
            lines = []
            for file in Path("/proc").glob("[0-9]*/cmdline"):
                try:
                    lines.append(file.read_bytes())
                except OSError:  # ended meanwhile
                    pass
            return [os.environ["KEY"], any(b"bwrap" in line for line in lines), any(b"the value" in line for line in lines)]
    """, env={"KEY": "the value"})
    assert json.loads(e.body) == ["the value", True, False], e.error


def test_null_character_in_a_variable(run, environments, outside):
    executor = Executor(environments, Places(1, 0))
    code = f"def handler(event, context): return {outside.ask("'ran'")}"
    with pytest.raises(ValueError):
        run(code, env={"A": "x\0--bind\0/\0/all"}, executor=executor)
    assert outside.messages == [] and counts(executor) == (0, 0)


def test_sandbox_that_does_not_start(run, environments, outside, monkeypatch, tmp_path, sandboxed):
    executor = Executor(environments, Places(1, 0))
    code = f"def handler(event, context): return {outside.ask("'ran'")}"
    (tmp_path / "function.bpf").write_bytes(b"x")
    with monkeypatch.context() as patch:  # after the check of `sandboxed`, which stays kept
        patch.setattr(sandbox, "FILTERS", tmp_path)
        e = run(code, executor=executor)
    assert e.status == 500 and "bwrap" in e.log and outside.messages == [], e
    assert counts(executor) == (0, 0)
    e = run(code, executor=executor)
    assert (e.status, e.body) == (200, b"1"), e.error


# ---------- what the function leaves in the exchange folder ----------

TAMPERED = "la funzione ha lasciato un risultato che non si può leggere"

# what the adapter would have written, then what the test puts in its place
BY_HAND = """
import os, sys
def handler(event, context):
    os.chdir(sys.argv[1])
    with open("result", "w") as f:
        f.write("x")
    with open("result.json", "w") as f:
        f.write('{{"status": 200, "type": null, "headers": {{}}, "stop": false}}')
    {change}
    os._exit(0)
"""


@pytest.fixture
def secret(tmp_path):
    file = tmp_path / "secret.env"
    file.write_text("KEY=fake")
    return file


@pytest.mark.parametrize("name", ["result", "result.json", "error.json", "usage.json"])
@pytest.mark.parametrize("trick", ["link", "fifo", "huge"])
def test_answer_that_is_not_a_plain_file(run, secret, name, trick):
    change = {
        "link": f"os.symlink({str(secret)!r}, {name!r})",
        "fifo": f"os.mkfifo({name!r})",
        "huge": f"open({name!r}, 'w').close(); os.truncate({name!r}, 1 << 40)",
    }[trick]
    e = run(BY_HAND.format(change=f"if os.path.exists({name!r}): os.remove({name!r})\n    {change}"))
    assert (e.status, e.error) == (500, TAMPERED), e.log
    assert b"fake" not in e.body


@pytest.mark.parametrize("name, text", [
    *(("result.json", text) for text in (
        '[]', '{}', '{"status": "200"}', '{"status": 200, "type": 5, "headers": {}, "stop": false}', '[' * 100_000, 'x',
        '{"status": 99, "type": null, "headers": {}, "stop": false}',
        '{"status": 200, "type": null, "headers": {"a": 1}, "stop": false}',
        '{"status": 200, "type": null, "headers": {}, "stop": 0}',
        '{"status": 200, "type": null, "headers": {}, "stop": false, "log": ""}',
        '{"status": ' + "9" * 5000 + '}',
    )),
    ("error.json", '{"status": true, "message": "m", "chosen": false}'),
    ("error.json", '{"status": 200, "message": "m", "chosen": false}'),
    ("error.json", '{"status": 500, "message": null, "chosen": false}'),
    ("usage.json", '{"cpu_ms": "1", "memory": 1}'),
    ("usage.json", '{"cpu_ms": 1, "memory": 9223372036854775808}'),
    ("usage.json", '{}'),
    ("usage.json", f'{{"cpu_ms": {2**40 + 1}, "memory": 1}}'),
    ("usage.json", f'{{"cpu_ms": 1, "memory": {2**40 + 1}}}'),
])  # fmt: skip
def test_answer_written_by_hand(run, name, text):
    e = run(BY_HAND.format(change=f"with open({name!r}, 'w') as f:\n        f.write({text!r})"))
    assert (e.status, e.error) == (500, TAMPERED), e.log


@pytest.mark.parametrize("change", ["os.remove('result')", "open('result.json', 'wb').write(b'\\xff')"])
def test_answer_half_written(run, change):
    e = run(BY_HAND.format(change=change))
    assert (e.status, e.error) == (500, TAMPERED), e.log


# the author of the function writes its settings: a large memory must not raise what the service reads
@pytest.mark.parametrize("memory, size", [(4096, (512 << 20) + 1), (128, (128 << 20) + 1)])
def test_result_too_big(run, memory, size):
    e = run(BY_HAND.format(change=f"os.truncate('result', {size})"), yaml=f"memory: {memory}")
    assert (e.status, e.error) == (500, TAMPERED), e.log


def test_big_honest_result(run):
    e = run("def handler(event, context): return b'x' * 10_000_000")
    assert (e.status, len(e.body)) == (200, 10_000_000), e.error


def test_log_replaced_by_a_link(run, secret):
    e = run(f"""
        import os, sys
        def handler(event, context):
            print("printed before")
            log = os.path.join(sys.argv[1], "log.txt")
            os.remove(log)
            os.symlink({str(secret)!r}, log)
            return 1
    """)
    assert (e.status, e.body) == (200, b"1"), e.error
    assert "printed before" in e.log and "fake" not in e.log


# ---------- how many run together ----------


def watch(executor, monkeypatch):
    """Replaces the functions with waits. Returns what is running, in the order of arrival, and how to end one."""
    running, ends = [], {}

    async def _start(python, folder, settings, env, exchange, log):
        name = exchange.name
        running.append(name)
        ends[name] = asyncio.Event()
        await ends[name].wait()
        running.remove(name)
        return 0, {}

    async def prepare(environments, folder):
        return folder

    monkeypatch.setattr(executor, "_start", _start)
    monkeypatch.setattr(executor_module, "prepare", prepare)
    return running, ends


async def settle():
    for _ in range(20):
        await asyncio.sleep(0)


@pytest.fixture
def together(tmp_path, monkeypatch):
    """Runs a scenario with an executor for 4 functions together and a way to launch more of them."""

    def _together(scenario):
        async def run():
            executor = Executor(tmp_path, Places(4, 0))
            running, ends = watch(executor, monkeypatch)
            tasks = []

            async def launch(*names):
                for name in names:
                    exchange = tmp_path / name
                    exchange.mkdir()
                    tasks.append(asyncio.create_task(executor.run(tmp_path, Settings(), {}, FunctionRequest("GET", "", {}, {}, {}), exchange)))
                await settle()

            async def end(name):
                ends[name].set()
                await settle()

            await scenario(executor, running, launch, end)
            while running:
                await end(running[0])
            assert [task.done() for task in tasks] == [True] * len(tasks)
            assert counts(executor) == (0, 0)

        asyncio.run(run())

    return _together


def test_a_lower_limit_waits_for_those_that_run(together):
    async def scenario(executor, running, launch, end):
        await launch(*"abcdefg")
        assert running == list("abcd")
        executor.places.limit(1, 0)
        await settle()
        assert running == list("abcd")  # none is interrupted
        for name in "abc":
            await end(name)
        assert running == ["d"]
        await end("d")
        assert running == ["e"]  # one at a time, in the order of arrival
        executor.places.limit(4, 0)
        await settle()
        assert running == ["e", "f", "g"]

    together(scenario)


def test_a_lower_limit_while_nothing_runs(together):
    async def scenario(executor, running, launch, end):
        executor.places.limit(1, 0)
        await launch(*"abc")
        assert running == ["a"]
        await end("a")
        assert running == ["b"]
        executor.places.limit(2, 0)
        await settle()
        assert running == ["b", "c"]

    together(scenario)


def test_a_lower_limit_keeps_the_order(together):
    async def scenario(executor, running, launch, end):
        await launch(*"abcdefg")
        executor.places.limit(3, 0)
        await end("a")
        assert running == ["b", "c", "d"]
        await end("b")
        assert running == ["c", "d", "e"]

    together(scenario)


def test_the_limit_goes_up_and_down(together):
    async def scenario(executor, running, launch, end):
        for limit in (1, 64, 2, 5, 3):
            executor.places.limit(limit, 0)
        await launch(*"abcde")
        assert running == list("abc")

    together(scenario)


def test_who_gives_up_waiting_takes_no_place(together):
    async def scenario(executor, running, launch, end):
        executor.places.limit(1, 0)
        await launch("a")
        exchange = executor.environments / "z"
        exchange.mkdir()
        given_up = asyncio.create_task(executor.run(exchange, Settings(), {}, FunctionRequest("GET", "", {}, {}, {}), exchange))
        await settle()
        given_up.cancel()
        await settle()
        await launch("b", "c")
        await end("a")
        assert running == ["b"]

    together(scenario)
