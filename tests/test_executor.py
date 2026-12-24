import asyncio
import json
import os
import shutil
import subprocess
import sys
import time

import pytest

from openlambda.environments import prepare
from openlambda.executor import ADAPTER, Executor, FunctionRequest
from openlambda.functions import EngineError, read_settings


@pytest.fixture
def run(make, environments, tmp_path):
    def _run(code, body=b"", yaml="", requirements="", env=None, **fields):
        folder = make("f", code, yaml, requirements)
        exchange = tmp_path / "exchange"
        shutil.rmtree(exchange, ignore_errors=True)
        exchange.mkdir()
        (exchange / "body").write_bytes(body)
        request = FunctionRequest(**{"method": "POST", "path": "", "params": {}, "headers": {}, "files": {}} | fields)
        return asyncio.run(
            Executor(environments).run(folder, read_settings(folder), env or {}, request, exchange)
        )

    return _run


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
        from openlambda import Response
        def handler(event, context):
            return Response("<a/>", "application/xml", 201, {"X-Test": "1"})
    """)
    assert (e.status, e.type, e.headers, e.body) == (201, "application/xml", {"X-Test": "1"}, b"<a/>")


def test_response_defaults(run):
    e = run("""
        from openlambda import Response
        def handler(event, context): return Response({"a": 1}, status=404)
    """)
    assert (e.status, e.type, e.body) == (404, "application/json", b'{"a": 1}')


def test_text_with_type_declares_charset(run):
    e = run("""
        from openlambda import Response
        def handler(event, context): return Response("è", "text/html")
    """)
    assert e.type == "text/html; charset=utf-8"


def test_bytes_with_type_stay_as_declared(run):
    e = run("""
        from openlambda import Response
        def handler(event, context): return Response(b"x", "text/html")
    """)
    assert e.type == "text/html"


@pytest.mark.parametrize("status", ["'200'", "99", "1000", "True"])
def test_response_with_invalid_status(run, status):
    e = run(f"""
        from openlambda import Response
        def handler(event, context): return Response("x", status={status})
    """)
    assert e.status == 500 and "stato" in e.error


def test_event(run, tmp_path):
    attachment = tmp_path / "attachment"
    attachment.write_bytes(b"data")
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
            "doc": {"path": str(attachment), "name": "d.txt", "type": "text/plain"},
            "two": [{"path": str(attachment), "name": n, "type": None} for n in "xy"],
        },
    )
    import json

    assert e.error is None, e.log
    assert json.loads(e.body) == [
        "PUT", "/a/b", {"p": ["1", "2"]}, "v", list(body), body.decode(), {"a": "è"},
        "d.txt", "text/plain", "data", ["x", "y"],
    ]  # fmt: skip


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
        from openlambda import InvalidData
        def handler(event, context): raise InvalidData("missing a")
    """)
    assert (e.status, e.error) == (422, "missing a")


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


def test_child_left_running(run):
    start = time.monotonic()
    e = run("""
        import subprocess
        def handler(event, context): return subprocess.Popen(["sleep", "60"]).pid
    """)
    assert e.status == 200 and time.monotonic() - start < 5
    pid = int(e.body)
    for _ in range(50):  # the kill is asynchronous
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return
        time.sleep(0.05)
    pytest.fail("il processo figlio è again attivo")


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
        from openlambda import InvalidData
        def handler(event, context): raise InvalidData("name " + event.json())
    """, b'"\\ud83d"')
    assert (e.status, e.error) == (422, "name ?")


def test_response_with_invalid_type(run):
    e = run("""
        from openlambda import Response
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


def test_unknown_cpu_and_memory(run):
    e = run("import os\ndef handler(event, context): os._exit(3)")
    assert (e.status, e.cpu_ms, e.memory) == (500, None, None)
