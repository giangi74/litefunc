import asyncio
import html
import importlib.util
import json
import re
import sys
from dataclasses import fields
from pathlib import Path

import httpx2
import pytest
import yaml
from conftest import Caller, call_token, create_app
from starlette.routing import Match
from starlette.testclient import TestClient

import litefunc
from litefunc import drafts, i18n, main, recordings
from litefunc.i18n import DEFAULT, LANGUAGES, choose_language, language, t
from litefunc.tokens import PERMISSIONS, TOKEN_HEADER

BASE = "http://localhost:8080"
PACKAGE = Path(litefunc.__file__).parent
ROOT = Path(__file__).parent.parent
# the pages of the repository, by language: README.md and docs/nomad.md, README.it.md and docs/nomad.it.md
PAGES = {code: {p.name.split(".")[0]: p for p in (*ROOT.glob("README*.md"), *ROOT.glob("docs/*.md")) if p.name.endswith(".it.md") == (code == "it")}
         for code in ("it", "en")}
EN = {"accept-language": "en-GB,en;q=0.9,it;q=0.5"}


def placeholders(text):
    return sorted(re.findall(r"\{\w+\}", text))


def test_languages_have_the_same_texts():
    assert {"it", "en"} <= set(LANGUAGES)
    for code, texts in LANGUAGES.items():
        assert set(texts) == set(LANGUAGES["it"]), code
        for key, text in texts.items():
            assert text.strip() and placeholders(text) == placeholders(LANGUAGES["it"][key]), (code, key)


def test_every_language_marks_the_place_of_an_error():
    """The page finds the file and the line to open in this text."""
    for texts in LANGUAGES.values():
        assert re.search(r"\(\{file\}, \S+ \{line\}\)$", texts["adapter.place"])


def test_texts_used_by_the_code():
    files = [f for f in PACKAGE.rglob("*") if f.suffix in (".py", ".js", ".html") and "monaco" not in f.parts]
    source = "\n".join(f.read_text() for f in files)
    known = set(LANGUAGES["it"])
    used = set(re.findall(r"""\bt\(\s*["']([^"']+)["']""", source))
    used |= set(re.findall(r'data-(?:text|placeholder|label|tip|keys)="([^"]+)"', source))
    used |= set(re.findall(r"@@([\w.]+)@@", source))
    codes = {f"activity.{code}" for code in re.findall(r'\baction="(\w+\.\w+)"', source)}  # the page Activity puts the two parts together
    codes |= {key for key in known if key.startswith("suggest.")}  # the editor takes them by what comes before
    used |= codes
    assert used - known == set()
    assert {k for k in known - codes if not re.search(rf"""["'@]{re.escape(k)}["'@]""", source)} == set()


def test_no_italian_left_in_the_code():
    for file in PACKAGE.rglob("*"):
        if file.suffix in (".py", ".js", ".html") and not {"monaco", "guide"} & set(file.parts):
            assert not re.search(r"[àèéìòù]|\b(della|sono|deve|serve un|errore|funzione|catena)\b", file.read_text()), file


@pytest.mark.parametrize("accepted, expected", [
    ("", "it"), ("en", "en"), ("en-US,en;q=0.9", "en"), ("xx-XX, en;q=0.5", "en"), ("xx", "it"), ("*", "it"),
    ("IT-it", "it"), ("it_IT.UTF-8", "it"), ("en_US.UTF-8", "en"), ("C.UTF-8", "it"),
])  # fmt: skip
def test_choose_language(accepted, expected):
    assert choose_language(accepted) == expected


def test_english_where_nobody_has_chosen(monkeypatch, data, environments):
    monkeypatch.setattr(i18n, "DEFAULT", DEFAULT)  # the tests have another one
    assert [choose_language(accepted) for accepted in ("", "fr", "C.UTF-8", "it")] == ["en", "en", "en", "it"]
    client = Caller(create_app(data, environments), data, base_url=BASE, headers={"accept-language": ""})
    assert message(client.get("/missing/f")).startswith("the deployment")
    client.log_in()
    assert client.get("/api/settings").json()["values"]["language"] == "en"


def test_the_editor_suggests_the_whole_module(monkeypatch):
    """What a function finds in `event` and in `context`, and what it can import."""
    spec = importlib.util.spec_from_file_location("module", PACKAGE / "adapters/python/litefunc.py")
    module = importlib.util.module_from_spec(spec)
    monkeypatch.setitem(sys.modules, "module", module)  # the dataclasses look for it
    spec.loader.exec_module(module)
    given = {"method": "", "path": "", "params": {}, "headers": {}, "files": {}, "messages": {}}
    event = {name for name in dir(module.Event(given, Path())) if not name.startswith("_")}
    names = {name for name, kind in vars(module).items() if isinstance(kind, type) and kind.__module__ == module.__name__}
    expected = {"event": event, "context": {field.name for field in fields(module.Context)}, "litefunc": names}
    assert {"Response", "File"} <= names and "json" in event
    for texts in LANGUAGES.values():
        assert {key.removeprefix("suggest.") for key in texts if key.startswith("suggest.")} == {
            f"{owner}.{name}" for owner, found in expected.items() for name in found
        }


def test_regional_language(monkeypatch):
    monkeypatch.setitem(LANGUAGES, "xx-yy", {})
    assert choose_language("xx-YY,xx;q=0.9") == "xx-yy"


def test_file_names_are_lowercase():
    """The browser asks for pt-br.json, and names are case-sensitive on Linux."""
    assert [code for code in LANGUAGES if code != code.lower()] == []


def test_user_text_is_not_a_template():
    assert t("adapter.place", message="KeyError: '{line}'", file="a.py", line=3) == "KeyError: '{line}' (a.py, riga 3)"


@pytest.fixture
def client(data, environments):
    c = Caller(create_app(data, environments), data, base_url=BASE, headers=EN)
    c.log_in()
    return c


def message(response):
    return response.json()["error"]["message"]


def test_languages_are_listed_before_login(data, environments):
    anonymous = TestClient(create_app(data, environments), base_url=BASE)
    assert anonymous.get("/api/languages").json().items() >= {"en": "English", "it": "Italiano"}.items()
    assert anonymous.get("/console/locales/en.json").json()["language.name"] == "English"


def test_errors_in_the_language_of_the_caller(client, deploy, write_chain, project):
    assert message(client.get("/missing/f")).startswith("the deployment “missing” does not exist")
    assert message(client.get("/missing/f", headers={"accept-language": "it"})).startswith("il deployment «missing» non esiste")
    assert message(client.get("/api/projects/p/functions/missing")) == "the function “missing” does not exist"
    deploy("f", "def handler(event, context):\n    return event.json()\n")
    assert message(client.post("/d/f", content="x")).startswith("the body is not valid JSON: ")
    deploy("g", "def handler(event, context):\n    return 1 / 0\n")
    assert message(client.get("/d/g")) == "ZeroDivisionError: division by zero (handler.py, line 2)"
    deploy("h", "def handler(event, context):\n    return event.param('n', int)\n")
    assert message(client.get("/d/h?n=x")) == "the parameter “n” must be a whole number"
    write_chain("c", text="steps: [{function: f}, x]")
    assert message(client.post("/api/projects/p/chains/c/run")).startswith("step 2: ")


def test_languages_do_not_mix(data, environments, deploy):
    deploy("f", "import time\ndef handler(event, context):\n    time.sleep(0.3)\n    return event.json()\n")

    async def call_all():
        transport = httpx2.ASGITransport(create_app(data, environments))
        async with httpx2.AsyncClient(transport=transport, base_url=BASE, timeout=30, headers={TOKEN_HEADER: call_token(data)}) as c:
            return await asyncio.gather(*(c.post("/d/f", content="x", headers={"accept-language": l}) for l in ("it", "en") * 3))

    for wanted, r in zip(("il corpo", "the body") * 3, asyncio.run(call_all()), strict=True):
        assert message(r).startswith(wanted)


@pytest.mark.parametrize("code", LANGUAGES)
def test_templates_in_every_language(data, project, code):
    language.set(code)
    for template in drafts.BUILT_IN:
        drafts.create(data, project, template, template)
        text = (project / "functions" / template / "draft/handler.py").read_text()
        compile(text, template, "exec")
        assert "@@" not in text
    greeting = {"it": "Ciao", "en": "Hello"}.get(code)
    assert greeting is None or greeting in (project / "functions/json/draft/handler.py").read_text()


def test_command_line(monkeypatch, data, project):
    monkeypatch.setenv("LITEFUNC_DATA", str(data))
    monkeypatch.setenv("LANG", "en_US.UTF-8")
    with pytest.raises(SystemExit, match="p/missing not published: the function “missing” does not exist"):
        main(["publish", "p/missing"])


def test_files_are_readable_by_translators():
    for file in (PACKAGE / "static/locales").glob("*.json"):
        text = file.read_text(encoding="utf-8")
        assert text == json.dumps(json.loads(text), ensure_ascii=False, indent=2) + "\n", file.name


def guide(code, prefix):
    return (PACKAGE / "static/guide" / (prefix + LANGUAGES[code]["guide.file"])).read_text(encoding="utf-8")


@pytest.mark.parametrize("prefix", ["", "module-"])
@pytest.mark.parametrize("code", LANGUAGES)
def test_guide(code, prefix):
    text = guide(code, prefix)
    owner = LANGUAGES[code]["guide.file"].removesuffix(".html")  # a new language can start with the English guide
    ids = re.findall(r'\bid="([^"]+)"', text)
    assert ids == re.findall(r'\bid="([^"]+)"', guide("it", prefix)) and len(ids) == len(set(ids)) > 5
    assert re.findall(r'href="#([^"]+)"', text) == ids  # the index lists every section, in order
    assert {html.unescape(b) for b in re.findall(r"<b>(.*?)</b>", text)} <= set(LANGUAGES[owner].values())  # labels of the console
    examples = re.findall(r'<code class="python">(.*?)</code>', text, re.DOTALL)
    assert examples
    for example in examples:
        compile(html.unescape(example), "guide", "exec")


@pytest.mark.parametrize("code", LANGUAGES)
def test_the_module_guide_names_everything(code):
    text = guide(code, "module-")
    names = ["Response(", "InvalidData(", "Failure(", "Stop(", "event.param(", "event.json(", "event.file(", "import Context, Event"]
    names += [f"context.{n}" for n in ("folder", "env", "log", "call", "function", "version", "deployment", "test", "attempt", "schedule")]
    assert [n for n in names if n not in text] == []


def guide_section(code, id):
    return re.search(rf'<h2 id="{id}">(.*?)(?=<h2 |</body>)', guide(code, ""), re.DOTALL)[1]


@pytest.mark.parametrize("code", LANGUAGES)
def test_the_guide_explains_the_tokens(code):
    text = guide_section(code, "tokens")
    assert [p for p in PERMISSIONS if f"<tr><td><code>{p}</code></td>" not in text] == []
    for id in ("call", "api"):
        assert "X-LiteFunc-Token" in guide_section(code, id)


@pytest.mark.parametrize("code", LANGUAGES)
def test_the_guide_explains_the_activity(code):
    """How to filter the log of the actions, how long it lasts, where it is, and the signs next to the names of the variables."""
    ids = re.findall(r'<h2 id="([^"]+)"', guide(code, ""))
    assert ids[ids.index("tokens") + 1] == "activity"
    text, texts = html.unescape(guide_section(code, "activity")), LANGUAGES[code]
    names = [f"<b>{texts[key]}</b>" for key in ("activity.kind", "project.title", "login.token", "activity.minor", "activity.more")]
    names += ["data/actions", "12 mesi" if code == "it" else "12 months", *(f"<code>{sign}</code>" for sign in "+~-?=;&")]
    assert [n for n in names if n not in text] == []
    row = ("time", "token", "name", "action", "project", "target", "detail", "status")
    [fields] = [point for point in guide_section(code, "api").split("<li>") if "<code>damaged</code>" in point]
    assert [n for n in (*row, "projects") if f"<code>{n}</code>" not in fields] == []


@pytest.mark.parametrize("code", LANGUAGES)
def test_the_guide_explains_the_debug(code):
    """Its buttons and limits, what stays hidden, where the recordings are, and that a backup contains them."""
    ids = re.findall(r'<h2 id="([^"]+)"', guide(code, ""))
    assert ids[ids.index("log") + 1] == "debug"
    text, texts, hours = html.unescape(guide_section(code, "debug")), LANGUAGES[code], "ore" if code == "it" else "hours"
    buttons = ("title", "start", "stop_short", "messages", "request", "response", "save_test", "delete")
    names = [f"<b>{texts[f'debug.{key}']}</b>" for key in buttons] + [f"<code>{name.title()}</code>" for name in recordings.HIDDEN]
    names += [f"{recordings.MAX_MINUTES // 60} {hours}", str(recordings.MAX_CALLS), f"{recordings.LIMIT // 1024} KB", f"{recordings.KEPT // 3600} {hours}"]
    assert [n for n in (*names, "data/engines/main/debug", "context.log") if n not in text] == []
    for id in ("log", "tokens", "activity", "backup", "api"):
        assert '#debug"' in guide_section(code, id), id
    for id in ("debug", "backup"):  # in a busy deployment it is the only way to a recording, and to delete them
        assert f"<b>{texts['log.only_recorded']}</b>" in guide_section(code, id), id
    assert "?recorded=1" in guide_section(code, "api")
    [fields] = [point for point in guide_section(code, "api").split("<li>") if "<code>cut</code>" in point]
    shape = ("version", "request", "response", "error", "method", "path", "params", "headers", "files", "field", "name", "body", "size", "status", "type")
    assert [n for n in shape if f"<code>{n}</code>" not in fields] == []


@pytest.mark.parametrize("code", LANGUAGES)
def test_the_guide_explains_the_isolation(code):
    """The Monitor leads here: how to tell whether it is active, what remains possible, how a function writes a file."""
    text = guide(code, "")
    ids = re.findall(r'<h2 id="([^"]+)"', text)
    assert ids[ids.index("monitor") + 1] == "isolation" and 'href="#isolation"' in text
    names = ["security_opt", "kernel.apparmor_restrict_unprivileged_userns=0", "Content-Security-Policy", "tempfile"]
    assert [n for n in names if n not in guide_section(code, "isolation")] == []


@pytest.mark.parametrize("code", LANGUAGES)
def test_the_guide_explains_the_files(code):
    """How a function reads them, what the window does and what it refuses."""
    ids = re.findall(r'<h2 id="([^"]+)"', guide(code, ""))
    assert ids[ids.index("libraries") - 1] == "files" and 'href="#files"' in guide(code, "")
    text, texts = html.unescape(guide_section(code, "files")), LANGUAGES[code]
    buttons = ["files.new", "files.new_folder", "files.upload", "files.upload_folder", "files.open_selected", "files.download", "files.rename", "files.move", "action.delete"]
    names = [f"<b>{name}</b>" for name in [texts["files.open"].split(" (")[0], *(texts[key] for key in buttons)]]
    names += ["context.folder", f"{drafts.MAX_FILE_MB} MB", f"{drafts.MAX_DRAFT_MB} MB", str(drafts.MAX_DRAFT_FILES), f"«{texts['files.fixed']}»" if code == "it" else f"“{texts['files.fixed']}”"]
    assert [n for n in names if n not in text] == []


@pytest.mark.parametrize("code", LANGUAGES)
def test_the_guide_lists_the_templates(code):
    text = guide_section(code, "templates")
    titles = [LANGUAGES[code][title] for title, _ in drafts.BUILT_IN.values()]
    assert [title for title in titles if f"<b>{title}</b>" not in html.unescape(text)] == []
    assert [name for name in drafts.BUILT_IN if f"<code>{name}</code>" not in guide_section(code, "api")] == []


@pytest.mark.parametrize("code", LANGUAGES)
def test_the_guide_connects_zabbix(code, data, environments):
    """The template can be downloaded, and every alert and macro of the file is explained."""
    text = html.unescape(guide_section(code, "zabbix"))
    link = re.search(r'<a href="(/console/guide/zabbix\.yaml)" download>', text)
    assert link
    response = TestClient(create_app(data, environments), base_url=BASE).get(link[1])
    assert response.status_code == 200
    [template] = yaml.safe_load(response.text)["zabbix_export"]["templates"]
    triggers = [t for item in template["items"] for t in item.get("triggers", [])]
    triggers += [t for rule in template["discovery_rules"] for item in rule["item_prototypes"] for t in item.get("trigger_prototypes", [])]
    names = [t["name"] for t in triggers]
    for macro, example in {"DEPLOYMENT": "live", "NAME": "orders", "NUMBER": "1", "DISK": "data"}.items():
        names = [name.replace(f"{{#{macro}}}", example) for name in names]
    assert len(names) == 10
    assert [n for n in names + [m["macro"] for m in template["macros"]] if n not in text] == []


@pytest.mark.parametrize("code", LANGUAGES)
def test_operations_of_the_guide(code, data, environments):
    """Programs rely on them: each one exists, and asks for the permission that the guide says."""
    routes = create_app(data, environments).routes
    rows = re.findall(r"<tr><td>(.*?)</td><td>.*?</td><td>(.*?)</td></tr>", guide_section(code, "api").replace("<wbr>", ""))
    found = []
    for operations, needed in rows:
        permission = re.search(r"<code>(\w+)</code>", needed)
        for method, path in re.findall(r"<code>([A-Z]+) (/api[^<?]*)", operations):
            route = next(r for r in routes if r.matches({"type": "http", "method": method, "path": path})[0] is Match.FULL)
            asked = {"publish": "deploy", "token": None, "management": None}.get(route.endpoint.needs, route.endpoint.needs)
            assert asked == (permission and permission[1]), (method, path)
            found.append(f"{method} {route.path}")
    assert len(found) == len(set(found)) == 55


@pytest.mark.parametrize("code", LANGUAGES)
def test_nothing_says_that_only_this_computer_can_call(code):
    for text in (guide(code, ""), *(page.read_text(encoding="utf-8") for page in PAGES[code].values())):
        assert not re.search("solo da questo computer|only from this computer|solo dalla console|only from the console", text)


def test_the_proxies_are_the_same_in_both_languages():
    blocks, others = (re.findall(r"```(caddyfile|nginx|apache)\n(.*?)```", PAGES[code]["proxy"].read_text(encoding="utf-8"), re.DOTALL) for code in ("it", "en"))
    assert blocks == others and [proxy for proxy, _ in blocks] == ["caddyfile", "caddyfile", "nginx", "apache"]
    italian = blocks[0][1]
    assert "header X-LiteFunc-Token *" in italian
    assert italian.startswith("{\n\tlog {") and "request>headers>X-Litefunc-Token delete" in italian  # or Caddy writes the tokens in clear


def test_the_pages_are_the_same_in_both_languages():
    """The same pages, with as many titles, points, steps and blocks of code in each."""
    def outline(page):
        return re.findall(r"^ *(#+ |- |\d+\. |\||```\w*)", page.read_text(encoding="utf-8"), re.M)

    assert PAGES["it"].keys() == PAGES["en"].keys() and len(PAGES["it"]) > 5
    for name, page in PAGES["it"].items():
        assert outline(page) == outline(PAGES["en"][name]), name


def test_the_links_between_the_pages_lead_somewhere():
    def anchors(page):  # as GitHub makes them
        return {re.sub(r"[^\w -]", "", title).lower().replace(" ", "-") for title in re.findall(r"^#+ (.+)", page.read_text(encoding="utf-8"), re.M)}

    for page in (*PAGES["it"].values(), *PAGES["en"].values(), ROOT / "CHANGELOG.md"):
        for link in re.findall(r'\]\((?!http)([^)]+)\)|<img src="([^"]+)"', page.read_text(encoding="utf-8")):
            path, _, anchor = "".join(link).partition("#")
            target = page.parent / path if path else page
            assert target.exists(), (page.name, path)
            assert not anchor or anchor in anchors(target), (page.name, anchor)


def test_guide_is_readable_before_login(data, environments):
    anonymous = TestClient(create_app(data, environments), base_url=BASE)
    for texts in LANGUAGES.values():
        r = anonymous.get(f"/console/guide/{texts['guide.file']}")
        assert r.status_code == 200 and r.headers["content-type"].startswith("text/html")
        module = f"/console/guide/module-{texts['guide.file']}"
        assert f'href="{module}"' in r.text and anonymous.get(module).status_code == 200


def test_release_notes_in_both_languages():
    """The same releases, and as many things to know in each."""
    italian, english = re.split(r"^## English$", (ROOT / "CHANGELOG.md").read_text(encoding="utf-8"), flags=re.M)

    def outline(text):
        parts = re.split(r"^### ", text, flags=re.M)[1:]
        return [(re.findall(r"^\d+\.\d+\.\d+", part), len(re.findall(r"^(?:-|\d+\.) ", part, flags=re.M))) for part in parts]

    assert outline(italian) == outline(english) and len(outline(italian)) > 10


@pytest.mark.parametrize("code", LANGUAGES)
def test_guide_knows_the_two_programs(code):
    text = guide(code, "")
    assert "localhost:8081/console" in text and "data/engines" in text
    assert "compose exec litefunc litefunc" not in text  # the engine cannot write the tokens
