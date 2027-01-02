"""The console page in a real browser: needs Google Chrome and the Monaco editor (see docs/development.md)."""

import asyncio
import html
import http.client
import json
import os
import pathlib
import random
import re
import shutil
import socket
import subprocess
import threading
import time
import unicodedata
import zipfile
from datetime import date, datetime, timedelta
from urllib.parse import quote

import pytest
import uvicorn
import yaml
from conftest import call_token, create_app, management_token, tick

from litefunc import actions, main, monitor, recordings, sandbox
from litefunc.call_log import CallLog
from litefunc.chains import Step, read_chain
from litefunc.console import STATIC
from litefunc.deployments import activate, active_version, create_deployment, create_version, delete_deployment, pause, read_release
from litefunc.drafts import TEMPLATES, save_template, translate
from litefunc.executor import Outcome
from litefunc.functions import Required, parse_variables, publish, read_settings
from litefunc.i18n import t
from litefunc.projects import create_group, create_variables, members, variables_file
from litefunc.sandbox import Isolation
from litefunc.schedules import Retry, Time, next_run
from litefunc.state import engine_folder
from litefunc.tokens import PERMISSIONS, TOKEN_HEADER, Tokens

sync_api = pytest.importorskip("playwright.sync_api")
expect = sync_api.expect
if not (STATIC / "monaco").exists():
    pytest.skip("the Monaco editor is not installed", allow_module_level=True)

MODULES = ("console.js", "deployments.js", "overview.js", "activation.js", "compose.js", "variables-page.js", "group.js", "variables.js", "schedule.js", "suggestions.js", "tokens.js", "activity.js", "templates.js", "settings.js", "files.js", "theme.js")
SCRIPTS = "\n".join((STATIC / name).read_text(encoding="utf-8") for name in MODULES)


@pytest.fixture(scope="module")
def browser():
    with sync_api.sync_playwright() as p:
        try:
            chrome = p.chromium.launch(channel="chrome", args=["--host-resolver-rules=MAP *.test 127.0.0.1"])
        except sync_api.Error:
            pytest.skip("Google Chrome is not installed")
        yield chrome
        chrome.close()


@pytest.fixture
def service(browser, data, project, environments, make):
    """Starts the console on a function called alfa and returns a page that has it open at the given host name."""
    make("alfa", "def handler(event, context):\n    return 'ciao'\n", "timeout: 30\nmemory: 512\n", "# librerie\n")
    started = []

    def start(host="localhost", locale="it-IT", functions_url=""):
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            port = s.getsockname()[1]
        # here the functions answer at the same address
        app = create_app(data, environments, functions_url=f"http://{host}:{port}" if functions_url == "" else functions_url)
        server = uvicorn.Server(uvicorn.Config(app, port=port, log_level="error"))
        thread = threading.Thread(target=server.run)
        thread.start()
        while thread.is_alive() and not server.started:  # a busy machine takes its time
            time.sleep(0.01)
        context = browser.new_context(locale=locale)
        page = context.new_page()
        errors = []
        started.append((context, server, thread, errors))
        page.on("pageerror", lambda e: errors.append(str(e)))
        # for example something forbidden by the content security policy
        page.on("console", lambda m: errors.append(m.text) if "Content Security Policy" in m.text or "web worker" in m.text else None)
        page.sent, page.data, page.app = [], data, app
        page.on("request", page.sent.append)
        page.on("requestfailed", lambda r: print(r.url, r.failure))  # with a test that fails: a fault of the computer, or of the code?
        page.set_default_timeout(8000)
        page.base = f"http://{host}:{port}"
        page.goto(f"{page.base}/console#/p/functions/alfa/code")
        return page

    yield start
    for context, server, thread, errors in started:
        context.close()
        server.should_exit = True
        thread.join()
        assert errors == []


def log_in(page):
    enter(page, management_token(page.data))
    page.wait_for_selector(".view-line")


def expire(page):
    """The token of the page is not valid any more, and the page does not know yet."""
    for token in Tokens(page.data).list():
        if token.name == "console":
            Tokens(page.data).revoke(token.id)


def log_in_again(page):
    """After the token has expired: what was open comes back, and it is not always the editor."""
    enter(page, management_token(page.data))


@pytest.fixture
def console(service, request):
    """Opens the console, logged in, on a function called alfa."""
    page = service(locale=getattr(request, "param", "it-IT"))
    log_in(page)
    return page


@pytest.fixture
def outside(service):
    """The console as another computer sees it: at a name that is not this computer's, before logging in."""
    return service(host="litefunc.test")


@pytest.fixture
def calls(browser, data):
    """Calls the functions as another program does: with a token of its own."""
    context = browser.new_context(extra_http_headers={TOKEN_HEADER: call_token(data)})
    yield context.request
    context.close()


def section(page, name):
    page.click(f"#tabs >> text={name}")


def edit(page, path, text):
    """Replaces the content of a file in the code editor and saves it."""
    section(page, "Codice")
    page.click(f"#files >> text={path}")
    page.click("#editor .view-lines")
    page.keyboard.press("ControlOrMeta+a")
    page.keyboard.press("Backspace")
    page.keyboard.insert_text(text)
    page.click("#save")
    expect(page.locator("#toast")).to_have_text(re.compile("^Bozza salvata"))
    expect(page.locator("#files .unsaved")).to_have_count(0)


def open_chain(page, name):
    """Until it is open, the buttons are still the ones of what was open before."""
    page.click(f"#chains >> text={name}")
    expect(page.locator("#title")).to_have_text(name)


MORE = ("#duplicate", "#save-template", "#download", "#delete")


def more(page, command):
    """Chooses one of the commands that are in the menu of the header."""
    page.click("#more")
    page.click(command)


def save_settings(page):
    page.click("#save")
    expect(page.locator("#toast")).to_have_text("Bozza salvata")


def draft(project, path, function="alfa"):
    return (project / "functions" / function / "draft" / path)


def test_run_publish_and_error_line(console, project):
    console.click("#run")
    expect(console.locator("#outcome")).to_contain_text("OK 200")
    expect(console.locator("#result-body")).to_contain_text("ciao")
    console.click("#publish")
    expect(console.locator("#latest")).to_have_text("ultima versione v1")
    expect(console.locator("#toast")).to_contain_text("creata la versione 1. Per usarla, aggiungila a un deployment")
    edit(console, "handler.py", "def handler(event, context): return 1 / 0")
    console.keyboard.press("ControlOrMeta+Enter")
    expect(console.locator("#outcome")).to_contain_text("Errore 500")
    expect(console.locator("#result-body")).to_contain_text("Vai a handler.py, riga 1")


def test_the_details_are_of_the_latest_run(console):
    for status in (201, 202):
        edit(console, "handler.py", f"from litefunc import Response\ndef handler(event, context): return print('run {status}') or Response('', status={status})")
        console.click("#run")
        expect(console.locator("#outcome")).to_contain_text(f"OK {status}")
        console.click("#result-tabs >> text=Log")
        expect(console.locator("#result-body")).to_contain_text(f"run {status}")
        console.click("#result-tabs >> text=Risultato")


def test_refused_publication_stays_on_the_page(console, project, add_wheel):
    """The error has the lines to copy: a message that goes away is not enough."""
    add_wheel(draft(project, ""), "mylib")
    add_wheel(draft(project, ""), "mydep")
    section(console, "Impostazioni")
    console.fill("#requirements", "--no-index\n--find-links wheels\nmylib\nmydep")
    console.click("#publish")
    expect(console.locator("#outcome")).to_have_text("Errore")
    expect(console.locator("#result-body pre")).to_be_visible()
    lines = console.locator("#result-body pre").inner_text().splitlines()
    assert lines[1:] == ["mylib → mylib==1.0", "mydep → mydep==1.0"]
    expect(console.locator("#latest")).to_have_text("mai pubblicata")


def test_settings_keep_what_was_saved_in_the_code_tab(console, project):
    edit(console, "requirements.txt", "six==1.17.0")
    edit(console, "function.yaml", "timeout: 30\nmemory: 1024")
    section(console, "Impostazioni")
    expect(console.locator("#memory")).to_have_value("1024")
    expect(console.locator("#requirements")).to_have_value("six==1.17.0")
    console.fill("#timeout", "7")
    save_settings(console)
    assert draft(project, "requirements.txt").read_text() == "six==1.17.0"
    assert draft(project, "function.yaml").read_text() == "timeout: 7\nmemory: 1024"


def test_settings_accept_numbers_as_the_browser_does(console, project):
    section(console, "Impostazioni")
    console.fill("#timeout", "05")
    console.fill("#memory", "0256")
    save_settings(console)
    settings = read_settings(draft(project, ""))
    assert (settings.timeout, settings.memory) == (5, 256)


@pytest.mark.parametrize("refocus", [True, False])
def test_settings_keep_changes_made_by_another_editor(console, project, refocus):
    section(console, "Impostazioni")
    console.fill("#timeout", "7")
    draft(project, "requirements.txt").write_text("six==1.17.0")
    draft(project, "function.yaml").write_text("timeout: 30\nmemory: 1024\n")
    if refocus:
        console.evaluate("window.dispatchEvent(new Event('focus'))")
        expect(console.locator("#memory")).to_have_value("1024")
        expect(console.locator("#timeout")).to_have_value("7")
    console.click("#run")
    expect(console.locator("#outcome")).to_contain_text("OK 200")
    assert draft(project, "requirements.txt").read_text() == "six==1.17.0"
    assert draft(project, "function.yaml").read_text() == "timeout: 7\nmemory: 1024\n"


@pytest.mark.parametrize("field, path, mine, theirs, kept", [
    ("#timeout", "draft/function.yaml", "7", "timeout: 9\nmemory: 512\n", "timeout: 9\nmemory: 512\n"),
    ("#requirements", "draft/requirements.txt", "six==1.16.0", "six==1.17.0", "six==1.17.0"),
])  # fmt: skip
@pytest.mark.parametrize("refocus", [True, False])
def test_same_setting_changed_on_both_sides_asks(console, project, refocus, field, path, mine, theirs, kept):
    section(console, "Impostazioni")
    console.fill(field, mine)
    file = project / "functions/alfa" / path
    file.write_text(theirs)
    if refocus:
        with console.expect_response(re.compile("/functions/alfa$")):
            console.evaluate("window.dispatchEvent(new Event('focus'))")
    asked_on_focus = refocus and field == "#requirements"  # like every open file
    if not asked_on_focus:
        console.click("#save")
    expect(console.locator("#dialog-title")).to_have_text("Quale copia tenere?")
    assert file.read_text() == theirs
    console.click("text=Usa quella su disco")
    if not asked_on_focus:
        expect(console.locator("#toast")).to_have_text("Bozza salvata")
    assert file.read_text() == kept
    expect(console.locator(field)).to_have_value("9" if field == "#timeout" else theirs)


def test_repaired_settings_are_not_undone(console, project):
    edit(console, "function.yaml", "timeout: zero")
    section(console, "Impostazioni")
    expect(console.locator("#settings-error")).to_contain_text("timeout deve essere")
    edit(console, "function.yaml", "timeout: 77")
    section(console, "Impostazioni")
    expect(console.locator("#settings-error")).to_have_text("")
    console.fill("#requirements", "six==1.17.0")
    save_settings(console)
    assert draft(project, "function.yaml").read_text() == "timeout: 77"
    assert draft(project, "requirements.txt").read_text() == "six==1.17.0"


def test_refused_settings_say_why_in_their_tab(console, project):
    section(console, "Impostazioni")
    console.fill("#tags", "x" * 40)
    console.click("#save")
    error = console.locator("#settings-error")
    expect(error).to_contain_text("ogni tag ha al massimo 30 caratteri")
    section(console, "Codice")
    section(console, "Impostazioni")
    expect(error).to_contain_text("ogni tag ha al massimo 30 caratteri")  # still true: it was not saved
    expect(console.locator("#tags")).to_have_value("x" * 40)
    console.fill("#tags", "email")
    expect(error).to_be_empty()
    console.click("#save")
    expect(console.locator("#toast")).to_have_text("Bozza salvata")
    expect(error).to_be_empty()
    assert "email" in draft(project, "function.yaml").read_text()

    console.fill("#timeout", "7")
    console.route("**/alfa/settings", lambda route: route.fulfill(status=503, json={"error": {"message": "più tardi"}}))
    console.click("#save")
    expect(error).to_have_text("più tardi")
    console.unroute("**/alfa/settings")
    save_settings(console)  # nothing has been written in the form in the meantime
    expect(error).to_be_empty()


def test_a_refused_time_goes_away_with_its_refusal(console, project):
    row = choose_schedule(console).first
    save_settings(console)
    console.click("#add-time")
    last = console.locator("#times .time").last
    last.get_by_label("Cron").check()
    last.get_by_label("Espressione").fill("99 99 * * *")
    console.click("#save")
    error = console.locator("#settings-error")
    expect(error).to_contain_text("99 99 * * *")
    last.locator(".remove").click()
    expect(row.locator(".remove")).to_be_hidden()
    save_settings(console)
    expect(error).to_be_empty()
    assert [time.cron for time in read_settings(draft(project, "")).schedule.times] == ["0 7 * * *"]


def test_required_variables_in_the_settings(console, project):
    section(console, "Impostazioni")
    expect(console.locator("#strict")).to_be_disabled()  # nothing to be strict about
    console.fill("#required", "SMTP_HOST\n\n  NO \n")
    console.check("#strict")
    save_settings(console)
    assert read_settings(draft(project, "")).variables == Required(("SMTP_HOST", "NO"), True)
    console.reload()
    expect(console.locator("#required")).to_have_value("SMTP_HOST\nNO")
    expect(console.locator("#strict")).to_be_checked()
    console.fill("#required", "SMTP_HOST\nSMTP_HOST")
    console.click("#save")
    expect(console.locator("#settings-error")).to_contain_text("senza ripetizioni")
    console.fill("#required", "")
    expect(console.locator("#strict")).to_be_disabled()
    save_settings(console)
    expect(console.locator("#settings-error")).to_be_empty()
    assert "variables" not in draft(project, "function.yaml").read_text()


def test_a_trial_names_the_missing_variables(console, project, make):
    make("alfa", yaml="variables: { names: [KEY, SERVE], strict: true }")
    create_variables(project, "prod")
    variables_file(project, "prod").write_text("KEY=valore")
    console.reload()
    console.wait_for_selector(".view-line")
    console.select_option("#variables-choice", "prod")
    console.click("#run")
    expect(console.locator("#outcome")).to_have_text(re.compile(r"^OK 200, \d+ ms · variabili che mancano: SERVE$"))
    variables_file(project, "prod").write_text("KEY=valore\nSERVE=1")
    console.click("#run")
    expect(console.locator("#outcome")).to_have_text(re.compile(r"^OK 200, \d+ ms$"))


def test_a_refused_rewriting_says_why(console, project):
    edit(console, "function.yaml", "timeout: zero")
    section(console, "Impostazioni")
    console.fill("#tags", "x" * 40)
    console.click("#rewrite-settings")
    error = console.locator("#settings-error")
    expect(error).to_contain_text("ogni tag ha al massimo 30 caratteri")
    expect(error).to_contain_text("timeout deve essere")  # and this is still true
    expect(console.locator("#rewrite-settings")).to_be_focused()
    assert draft(project, "function.yaml").read_text() == "timeout: zero"
    console.fill("#tags", "email")
    expect(error).not_to_contain_text("30 caratteri")
    expect(error).to_contain_text("timeout deve essere")
    console.click("#rewrite-settings")
    expect(error).to_be_empty()
    assert read_settings(draft(project, "")).tags == ("email",)


@pytest.mark.parametrize("text, reason", [("memory: 512\npps:\n", "impostazioni sconosciute in function.yaml: pps"), ("timeout: zero", "timeout deve essere un numero")])
def test_saving_wrong_settings_says_so(console, project, text, reason):
    toast = console.locator("#toast")
    edit(console, "function.yaml", text)
    expect(toast).to_contain_text(f"Bozza salvata con un errore: {reason}")
    expect(toast).to_have_class("note")
    expect(console.locator("#editor .squiggly-error")).to_be_visible()
    assert draft(project, "function.yaml").read_text() == text

    edit(console, "function.yaml", "timeout: 5")
    expect(toast).to_have_text("Bozza salvata")
    expect(toast).to_have_class("done")
    expect(console.locator("#editor .squiggly-error")).to_have_count(0)


def test_only_an_error_waits_to_be_closed(console, project):
    console.clock.install()
    toast = console.locator("#toast")
    console.click("#save")
    expect(toast).to_have_text("Bozza salvata")
    assert toast.bounding_box()["y"] < 20
    console.clock.run_for(6000)
    expect(toast).to_be_empty()
    (project / "functions/alfa/draft/handler.py").unlink()
    console.click("#publish")
    expect(toast).to_have_class("error")
    console.clock.run_for(60_000)
    expect(toast).to_contain_text("handler.py")
    console.set_viewport_size({"width": 700, "height": 700})  # here it is over the buttons of the page, which still work
    console.click("#more")
    console.keyboard.press("Escape")
    toast.get_by_role("button", name="Chiudi").click()
    expect(toast).to_be_empty()


def test_the_name_of_a_field_is_bold_and_its_hint_is_not(console):
    section(console, "Impostazioni")
    weight = "e => Number(getComputedStyle(e).fontWeight)"
    label = console.locator("label:has(#tags)")
    expect(label).to_contain_text("Tag, separati da virgole")
    assert label.evaluate(weight) >= 600
    for lighter in (label.locator(".hint"), console.locator("#tags"), console.locator("label:has(#access-token)")):
        assert lighter.evaluate(weight) == 400


def test_settings_form_repairs_a_broken_file(console, project):
    edit(console, "function.yaml", "timeout: zero")
    section(console, "Impostazioni")
    console.click("#rewrite-settings")
    expect(console.locator("#toast")).to_have_text("Impostazioni salvate")
    assert "timeout: 30" in draft(project, "function.yaml").read_text()


def test_running_does_not_rewrite_a_broken_file(console, project):
    section(console, "Impostazioni")
    console.fill("#timeout", "7")
    draft(project, "function.yaml").write_text("timeout: zero # da finire\n")
    console.click("#run")
    expect(console.locator("#toast")).to_contain_text("function.yaml contiene un errore")
    assert draft(project, "function.yaml").read_text() == "timeout: zero # da finire\n"


def test_deleted_requirements_stay_deleted(console, project):
    section(console, "Codice")
    open_files(console)
    pick(console, "requirements.txt")
    window(console, "Elimina")
    console.click("#dialog-buttons >> text=Elimina")
    expect(console.locator("#files-message")).to_contain_text("1 file")
    console.click("#close-files")
    expect(console.locator("#files")).not_to_contain_text("requirements.txt")
    section(console, "Impostazioni")
    console.fill("#timeout", "7")
    save_settings(console)
    assert not draft(project, "requirements.txt").exists()


def test_invalid_setting_is_explained(console):
    section(console, "Impostazioni")
    console.fill("#timeout", "0")
    section(console, "Codice")
    console.click("#run")
    expect(console.locator("#tab-settings")).to_be_visible()
    expect(console.locator("#timeout")).to_be_focused()


def change_everything(page, code="handler = None", timeout="7", body="ecco"):
    """A file, a setting and a test, none of them saved."""
    section(page, "Codice")
    page.click("#editor .view-lines")
    page.keyboard.press("ControlOrMeta+a")
    page.keyboard.insert_text(code)
    section(page, "Impostazioni")
    page.fill("#timeout", timeout)
    section(page, "Test")
    page.fill("#test-name", "uno")
    page.fill("#test-body", body)


def expect_marks(page, *tabs):
    """What has something to save: the tabs, and the button that saves it all."""
    expect(page.locator("#tabs .unsaved")).to_have_text(list(tabs))
    save = page.locator("#save")
    expect(save).to_have_class("unsaved" if tabs else "")
    expect(save).to_have_accessible_name("Salva, ci sono modifiche non salvate" if tabs else "Salva")


def saved_test(project, name="uno"):
    return json.loads((project / f"functions/alfa/tests/{name}.json").read_text())


@pytest.mark.parametrize("tab", ["Codice", "Test", "Impostazioni"])
def test_one_save_for_everything(console, project, tab):
    for i, press in enumerate((lambda: console.click("#save"), lambda: console.keyboard.press("ControlOrMeta+s"))):
        change_everything(console, f"handler = {i}", str(7 + i), f"corpo {i}")
        section(console, tab)
        expect_marks(console, "Codice", "Test", "Impostazioni")
        press()
        expect_marks(console)
        expect(console.locator("#toast")).to_have_text("Bozza e test «uno» salvati")
        expect(console.locator("#tabs [aria-selected=true]")).to_have_text(tab)
        assert draft(project, "handler.py").read_text() == f"handler = {i}"
        assert draft(project, "function.yaml").read_text() == f"timeout: {7 + i}\nmemory: 512\n"
        assert saved_test(project)["body"] == f"corpo {i}"


def test_what_is_unsaved_is_marked(console):
    def keep():
        console.evaluate("for (const tab of document.querySelector('#tabs').children) tab.kept = true")

    def expect_kept():
        """A button made again while it is pressed loses the click."""
        assert console.evaluate("[...document.querySelector('#tabs').children].every((tab) => tab.kept)")

    expect_marks(console)
    console.click("#editor .view-lines")
    keep()
    console.keyboard.insert_text("x")
    expect_marks(console, "Codice")
    console.keyboard.press("ControlOrMeta+z")
    expect_marks(console)
    expect_kept()

    section(console, "Impostazioni")
    keep()
    console.fill("#timeout", "7")
    expect_marks(console, "Impostazioni")
    console.fill("#timeout", "30")
    expect_marks(console)
    console.fill("#requirements", "# altre")  # the field of a file
    expect_marks(console, "Codice", "Impostazioni")
    console.check("#launch-schedule")
    save_settings(console)
    expect_marks(console)
    every = console.locator("#times .time").first.get_by_label("Ogni")
    for change, undo in (
        (lambda: every.select_option("hour"), lambda: every.select_option("day")),
        (lambda: console.click("#add-time"), lambda: console.click("#times .remove >> nth=1")),
    ):  # fmt: skip
        change()
        expect_marks(console, "Impostazioni")
        undo()
        expect_marks(console)
    expect_kept()

    section(console, "Test")
    keep()
    console.select_option("#test-type", "multipart/form-data")
    console.click("#save")
    expect_marks(console)
    console.set_input_files("#test-file", {"name": "a.txt", "mimeType": "text/plain", "buffer": b"x"})
    expect_marks(console, "Test")
    console.click("#run")  # it does not save the test
    expect(console.locator("#outcome")).to_contain_text("OK 200")
    expect_marks(console, "Test")
    console.click("#save")
    expect_marks(console)
    expect_kept()


def test_a_refused_setting_does_not_stop_the_test(console, project):
    save_settings(console)
    toast = console.locator("#toast")
    for field, value in (("#timeout", "0"), ("#tags", "x" * 40)):  # refused by the browser, and by the service
        change_everything(console, body=field)
        section(console, "Impostazioni")
        console.fill(field, value)
        section(console, "Codice")
        console.click("#save")
        expect_marks(console, "Impostazioni")
        if field == "#timeout":
            expect(console.locator(field)).to_be_focused()
            expect(toast).to_be_empty(timeout=1000)  # not even the "saved" of the time before
        else:
            expect(toast).to_contain_text("ogni tag ha al massimo 30 caratteri")
        assert saved_test(project)["body"] == field
        assert draft(project, "handler.py").read_text() == "handler = None"
        assert draft(project, "function.yaml").read_text() == "timeout: 30\nmemory: 512\n"
        section(console, "Impostazioni")
        expect(console.locator(field)).to_have_value(value)


def test_a_broken_file_is_rewritten_only_on_request(console, project):
    rewrite = console.locator("#rewrite-settings")
    section(console, "Impostazioni")
    expect(rewrite).to_be_hidden()
    draft(project, "function.yaml").write_text("timeout: zero # da finire\n")
    console.reload()
    expect(rewrite).to_have_text("Riscrivi function.yaml")
    expect(rewrite.locator(".icon")).to_be_visible()
    expect(console.locator("#settings-error")).to_contain_text("Correggi il file nella scheda Codice")
    console.focus("#tags")
    console.keyboard.press("Enter")  # it is not the button of the form
    edit(console, "handler.py", "handler = 1")  # and what is not in the form can be saved
    change_everything(console)
    console.click("#save")
    expect(console.locator("#toast")).to_contain_text("function.yaml contiene un errore")
    expect_marks(console, "Impostazioni")
    assert draft(project, "function.yaml").read_text() == "timeout: zero # da finire\n"
    assert draft(project, "handler.py").read_text() == "handler = None"
    assert saved_test(project)["body"] == "ecco"

    section(console, "Impostazioni")
    rewrite.press("Enter")
    expect(console.locator("#toast")).to_have_text("Impostazioni salvate")
    expect(rewrite).to_be_hidden()
    expect(console.locator("#timeout")).to_be_focused()
    expect_marks(console)
    assert read_settings(draft(project, "")).timeout == 7


def test_an_untouched_test_is_not_saved(console, project):
    create_variables(project, "prod")
    console.reload()
    console.wait_for_selector(".view-line")
    section(console, "Test")
    console.select_option("#variables-choice", "prod")  # without a saved test it is only for the trials
    expect_marks(console)
    edit(console, "handler.py", "handler = 1")
    assert not (project / "functions/alfa/tests").exists()


def test_what_is_written_while_saving_a_test_stays(console, project):
    section(console, "Test")
    console.fill("#test-name", "uno")
    console.click("#test-params")
    console.keyboard.insert_text("a=1\n")
    waiting = []
    console.route("**/tests/uno", waiting.append)
    with console.expect_request("**/tests/uno"):
        console.keyboard.press("ControlOrMeta+s")
    console.keyboard.insert_text("b=2")
    waiting[0].continue_()
    expect(console.locator("#toast")).to_have_text("Bozza e test «uno» salvati")
    expect(console.locator("#test-params")).to_have_value("a=1\nb=2")
    expect(console.locator("#test-choice")).to_have_value("uno")
    expect_marks(console, "Test")
    assert saved_test(project)["params"] == [["a", "1"]]
    console.unroute("**/tests/uno")
    console.keyboard.press("ControlOrMeta+s")
    expect_marks(console)
    assert saved_test(project)["params"] == [["a", "1"], ["b", "2"]]


@pytest.mark.parametrize("answer", ["Usa quella su disco", "Tieni la mia", "Accetta la cancellazione", "Annulla"])
def test_a_test_changed_elsewhere_is_not_lost(console, project, answer):
    change_everything(console)
    console.click("#save")
    expect_marks(console)
    file = project / "functions/alfa/tests/uno.json"
    theirs = file.read_text().replace("ecco", "loro")
    file.unlink() if answer == "Accetta la cancellazione" else file.write_text(theirs)
    change_everything(console, "handler = 2", "8", "mio")
    console.click("#save")
    expect(console.locator("#dialog-title")).to_have_text("Quale copia tenere?")
    console.click(f"#dialog-buttons >> text={answer}")
    expect_marks(console, *(["Test", "Impostazioni"] if answer == "Annulla" else []))
    message = {"Annulla": "", "Accetta la cancellazione": "Bozza salvata"}.get(answer, "Bozza e test «uno» salvati")
    expect(console.locator("#toast")).to_have_text(message)
    assert draft(project, "handler.py").read_text() == "handler = 2"
    assert draft(project, "function.yaml").read_text() == f"timeout: {7 if answer == 'Annulla' else 8}\nmemory: 512\n"
    if answer == "Accetta la cancellazione":
        assert not file.exists()
        expect(console.locator("#test-choice option")).to_have_text(["(senza nome)"])
    else:
        assert saved_test(project)["body"] == ("mio" if answer == "Tieni la mia" else "loro")
        expect(console.locator("#test-body")).to_have_value("loro" if answer == "Usa quella su disco" else "mio")


def test_nothing_unsaved_is_lost_with_the_session(console, project):
    change_everything(console)
    expire(console)
    console.click("#save")
    log_in_again(console)
    expect_marks(console, "Codice", "Test", "Impostazioni")
    expect(console.locator("#toast")).to_be_empty()
    console.click("#save")
    expect_marks(console)
    expect(console.locator("#toast")).to_have_text("Bozza e test «uno» salvati")
    assert saved_test(project)["body"] == "ecco"


def test_result_stays_with_its_function(console, make):
    make("beta", "def handler(event, context):\n    return 'beta'\n")
    make("alfa", "import time\ndef handler(event, context):\n    time.sleep(1.5)\n    return 1 / 0\n")
    console.reload()
    console.wait_for_selector(".view-line")
    console.click("#run")
    expect(console.locator("#outcome")).to_have_text("In corso…")
    console.click("#functions >> text=beta")
    expect(console.locator("#title")).to_have_text("beta")
    expect(console.locator("#toast")).to_contain_text("«alfa»: Errore 500, 1")  # it really waited
    expect(console.locator("#outcome")).to_have_text("")
    expect(console.locator("#result-body")).not_to_contain_text("ZeroDivisionError")
    console.click("#run")
    expect(console.locator("#result-body")).to_contain_text("beta")


def test_cancel_while_saving_a_test_keeps_it(console, project, make):
    make("beta")
    tests = project / "functions/alfa/tests"
    tests.mkdir()
    (tests / "uno.json").write_text("{}")
    (tests / "zeta.json").write_text("{}")
    console.reload()
    console.wait_for_selector(".view-line")
    section(console, "Test")
    console.fill("#test-name", "zeta")
    console.fill("#test-path", "/mio")
    console.click("#functions >> text=beta")
    console.click("#dialog-buttons >> text=Salva")
    expect(console.locator("#dialog-title")).to_have_text("Sostituire il test?")
    expect(console.locator("#dialog-buttons .primary")).to_have_css("background-color", "rgb(179, 38, 30)")  # something is lost
    console.click("#dialog-buttons >> text=Annulla")
    time.sleep(0.3)
    expect(console.locator("#title")).to_have_text("alfa")
    expect(console.locator("#test-path")).to_have_value("/mio")


@pytest.mark.parametrize("content", ['{"params": {"a": "1"}, "body": {"x": 1}, "type": "application/json"}', "null", "[1]", '{"params": 5}', "\ufffd{"])
def test_handwritten_tests_do_not_block_the_function(console, project, content):
    tests = project / "functions/alfa/tests"
    tests.mkdir()
    (tests / "uno.json").write_text(content)
    console.reload()
    console.wait_for_selector(".view-line")
    section(console, "Test")
    if '"a"' in content:
        expect(console.locator("#test-params")).to_have_value("a=1")
        assert json.loads(console.input_value("#test-body")) == {"x": 1}


def test_file_changed_outside_asks_only_with_unsaved_edits(console, project):
    draft(project, "handler.py").write_text("NUOVO = 1")
    console.evaluate("window.dispatchEvent(new Event('focus'))")
    expect(console.locator("#editor .view-lines")).to_contain_text("NUOVO = 1")
    console.click("#editor .view-lines")
    console.keyboard.insert_text("mia")
    draft(project, "handler.py").write_text("ALTRO = 2")
    console.click("#save")
    expect(console.locator("#dialog-title")).to_have_text("Quale copia tenere?")
    assert draft(project, "handler.py").read_text() == "ALTRO = 2"
    console.click("text=Tieni la mia")
    expect(console.locator("#toast")).to_have_text("Bozza salvata")
    assert "mia" in draft(project, "handler.py").read_text()


@pytest.fixture
def chain(console, project, make):
    """Opens a chain with two steps, the first of which is alfa."""
    make("beta", "def handler(event, context):\n    return event.text + '!'\n")
    publish(project, "alfa")
    publish(project, "beta")
    console.reload()
    console.wait_for_selector(".view-line")
    console.click("#new-chain")
    console.fill("#dialog-content input", "festa")
    console.click("#dialog-buttons >> text=Crea")
    expect(console.locator("#title")).to_have_text("festa")
    return console


def edit_chain(page, text):
    page.click("#editor .view-lines")
    page.keyboard.press("ControlOrMeta+a")
    page.keyboard.press("Backspace")
    page.keyboard.insert_text(text)


def test_chain_is_created_run_and_saved(chain, project):
    for hidden in ("#publish", "#open-files"):
        expect(chain.locator(hidden)).to_be_hidden()
    expect(chain.locator("#tabs")).to_have_text("CodiceTestLog")
    edit_chain(chain, "steps:\n- function: alfa\n- function: beta")
    chain.click("#run")
    expect(chain.locator("#outcome")).to_contain_text("OK 200")
    expect(chain.locator("#result-body")).to_contain_text("ciao!")
    assert read_chain(project, "festa") == [Step("alfa"), Step("beta")]
    section(chain, "Log")
    expect(chain.locator("#calls")).to_contain_text("bozza, bozza")
    expect(chain.locator("#calls tr:first-child td:nth-child(6)")).to_have_text(re.compile(r"^\d+ ms$"))  # CPU
    expect(chain.locator("#calls tr:first-child td:nth-child(7)")).to_have_text(re.compile(r"^\d+(,\d)? MB$"))
    chain.reload()  # the address keeps the chain open
    expect(chain.locator("#title")).to_have_text("festa")
    expect(chain.locator("#tab-log")).to_be_visible()


def test_chain_error_names_the_step(chain, project, make):
    make("beta", "def handler(event, context):\n    return 1 / 0\n")
    edit_chain(chain, "steps:\n- function: alfa\n- function: beta")
    chain.click("#run")
    expect(chain.locator("#outcome")).to_contain_text("Errore 500")
    expect(chain.locator("#result-body")).to_contain_text("Passo 2, «beta»: ZeroDivisionError")


def test_wrong_chain_is_not_saved(chain, project):
    before = (project / "chains/festa.yaml").read_text()
    edit_chain(chain, "steps:\n- function: gamma")
    chain.click("#save")
    expect(chain.locator("#toast")).to_contain_text("passo 1: la funzione «gamma» non esiste")
    assert (project / "chains/festa.yaml").read_text() == before
    expect(chain.locator("#files .unsaved")).to_have_count(1)


def test_rejected_run_replaces_the_previous_result(chain):
    edit_chain(chain, "steps:\n- function: alfa")
    chain.click("#run")
    expect(chain.locator("#outcome")).to_contain_text("OK 200")
    edit_chain(chain, "steps:\n- function: gamma")
    chain.click("#run")
    expect(chain.locator("#outcome")).to_have_text("Errore")
    expect(chain.locator("#result-body")).to_contain_text("passo 1: la funzione «gamma» non esiste")
    chain.click("#result-tabs >> text=Risultato")
    expect(chain.locator("#result-body")).not_to_contain_text("ciao")


def test_from_chain_to_function_and_back(chain, project):
    section(chain, "Test")
    chain.fill("#test-body", "mio")
    chain.fill("#test-name", "uno")
    chain.click("#save")
    expect(chain.locator("#toast")).to_have_text("Catena e test «uno» salvati")
    chain.click("#functions >> text=alfa")
    expect(chain.locator("#title")).to_have_text("alfa")
    expect(chain.locator("#publish")).to_be_visible()
    section(chain, "Impostazioni")
    expect(chain.locator("#timeout")).to_have_value("30")
    chain.click("#chains >> text=festa")
    expect(chain.locator("#title")).to_have_text("festa")
    expect(chain.locator("#tab-code")).to_be_visible()  # a chain has no settings
    section(chain, "Test")
    expect(chain.locator("#test-body")).to_have_value("mio")
    expect(chain.locator("#test-path")).to_be_hidden()


def test_delete_function_and_chain(chain, project):
    chain.click("#functions >> text=alfa")
    expect(chain.locator("#title")).to_have_text("alfa")
    more(chain, "#delete")
    expect(chain.locator("#dialog-content")).to_contain_text("«alfa»")
    chain.click("#dialog-buttons >> text=Annulla")
    more(chain, "#delete")
    chain.click("#dialog-buttons .primary")
    expect(chain.locator("#toast")).to_contain_text("festa")  # the chain that uses it
    assert (project / "functions/alfa").exists()

    chain.click("#chains >> text=festa")
    expect(chain.locator("#title")).to_have_text("festa")
    more(chain, "#delete")
    expect(chain.locator("#dialog-buttons button")).to_have_text(["Annulla", "Elimina"])  # chains have no zip
    chain.click("#dialog-buttons .primary")
    expect(chain.locator("#project-page")).to_be_visible()
    expect(chain.locator("#chains li")).to_have_count(0)

    chain.click("#functions >> text=alfa")
    section(chain, "Impostazioni")
    chain.fill("#timeout", "7")  # unsaved edits must not stop the page from leaving the function
    more(chain, "#delete")
    chain.click("#dialog-buttons >> text=Scarica zip")
    expect(chain.locator("#dialog-title")).to_have_text("Modifiche non salvate")
    chain.click("#dialog-buttons >> text=Annulla")
    more(chain, "#delete")
    chain.click("#dialog-buttons .primary")
    expect(chain.locator("#project-page")).to_be_visible()
    expect(chain.locator("#functions li")).to_have_text(["beta"])
    assert not (project / "functions/alfa").exists()


def test_duplicate_function_and_chain(chain, project):
    more(chain, "#duplicate")
    chain.fill("#dialog-content input", "festa-2")
    chain.click("#dialog-buttons .primary")
    expect(chain.locator("#title")).to_have_text("festa-2")
    assert read_chain(project, "festa-2") == read_chain(project, "festa")

    chain.click("#functions >> text=alfa")
    section(chain, "Impostazioni")
    chain.fill("#timeout", "7")
    more(chain, "#duplicate")
    expect(chain.locator("#dialog-title")).to_have_text("Modifiche non salvate")
    chain.click("#dialog-buttons .primary")
    expect(chain.locator("#dialog-title")).to_have_text("Duplicare «alfa»?")
    chain.fill("#dialog-content input", "gamma")
    chain.click("#dialog-buttons .primary")
    expect(chain.locator("#title")).to_have_text("gamma")
    expect(chain.locator("#latest")).to_have_text("mai pubblicata")
    assert "timeout: 7" in draft(project, "function.yaml", "gamma").read_text()


def test_busy_function_cannot_be_deleted(console, project):
    edit(console, "handler.py", "import time; handler = lambda event, context: time.sleep(1) or 'fatto'")
    console.click("#run")
    console.click("#more")
    expect(console.locator("#delete")).to_be_visible()
    expect(console.locator("#delete")).to_be_disabled()
    expect(console.locator("#result-body")).to_contain_text("fatto")
    expect(console.locator("#delete")).to_be_enabled()


# ---------- the header of a function and of a chain ----------


@pytest.mark.parametrize("scheme", ["light", "dark"])
def test_the_header_shows_only_the_main_commands(console, write_chain, scheme):
    write_chain("festa", "alfa")
    console.emulate_media(color_scheme=scheme)
    console.reload()
    console.wait_for_selector(".view-line")
    shown, items = console.locator("#work-title :is(button, select):visible"), console.locator("#more-menu button:visible")
    expect(shown).to_have_text(["Altro", "Salva", "Prova", "Pubblica"])
    console.click("#more")
    expect(items).to_have_text(["Duplica", "Salva come modello", "Scarica zip", "Elimina"])
    expect(items.locator(".icon")).to_have_count(4)
    expect(console.locator("#more-menu")).to_have_attribute("style", re.compile("top"))  # it is in its place
    line, delete = (console.locator(which).bounding_box()["y"] for which in ("#more-menu hr", "#delete"))
    assert console.locator("#download").bounding_box()["y"] < line < delete
    expect(console.locator("#delete")).to_have_css("color", "rgb(179, 38, 30)" if scheme == "light" else "rgb(255, 138, 128)")
    console.hover("#delete")
    assert contrast(console, "#delete", "color", "backgroundColor", under="#more-menu") >= 4.5
    console.mouse.click(700, 500)
    expect(items).to_have_count(0)
    open_chain(console, "festa")
    expect(shown).to_have_text(["Altro", "Salva", "Prova"])
    console.click("#more")
    expect(items).to_have_text(["Duplica", "Elimina"])


def test_more_from_the_keyboard(console, project):
    def press(*keys):
        for key in keys:
            console.keyboard.press(key)

    button, menu, focused = console.locator("#more"), console.locator("#more-menu"), console.locator(":focus")
    button.focus()
    press("Enter")
    expect(menu).to_be_visible()
    for name in ("Duplica", "Salva come modello", "Scarica zip", "Elimina"):
        press("Tab")
        expect(focused).to_have_text(name)
    press("Escape")
    expect(menu).to_be_hidden()
    expect(button).to_be_focused()
    for steps, title in enumerate(("Duplicare «alfa»?", "Salva come modello", "Scarica zip", "Eliminare definitivamente?"), 1):
        press("Enter", *["Tab"] * steps, "Enter")
        expect(console.locator("#dialog-title")).to_have_text(title)
        expect(menu).to_be_hidden()
        press("Escape")
        expect(console.locator("#dialog")).to_be_hidden()
        expect(button).to_be_focused()
    section(console, "Impostazioni")
    console.fill("#timeout", "7")
    more(console, "#duplicate")
    expect(console.locator("#dialog-title")).to_have_text("Modifiche non salvate")
    console.click("#dialog-buttons >> text=Annulla")
    expect(button).to_be_focused()
    more(console, "#duplicate")
    console.click("#dialog-buttons .primary")  # saved: now it asks the name
    expect(console.locator("#dialog-title")).to_have_text("Duplicare «alfa»?")
    press("Escape")
    expect(button).to_be_focused()
    section(console, "Codice")
    button.focus()
    press("Enter", "Tab", "Tab", "Tab", "Tab", "ControlOrMeta+Enter")  # meanwhile the item that has the focus is disabled
    expect(menu).to_be_hidden()
    expect(button).to_be_focused()
    expect(console.locator("#outcome")).to_contain_text("OK 200")
    expect(button).to_be_focused()


@pytest.mark.parametrize("console, words", [("it-IT", ["Altro", "Salva", "Prova", "Pubblica"]), ("en-US", ["More", "Save", "Run", "Publish"])], indirect=["console"])
def test_the_header_wraps_together(console, project, make, write_chain, words):
    make("w" * 63)
    write_chain("f" * 63, "alfa")
    commands = console.locator("#work-title button:visible")
    for width, height in ((800, 600), (1280, 800)):
        console.set_viewport_size({"width": width, "height": height})
        for id, names in ((f"functions/{'w' * 63}", words), ("functions/alfa", words), (f"chains/{'f' * 63}", words[:3])):
            console.goto(f"{console.base}/console#/p/{id}/code")
            console.reload()
            console.wait_for_selector(".view-line")
            expect(commands).to_have_text(names)
            boxes = [command.bounding_box() for command in commands.all()]
            assert len({box["y"] for box in boxes}) == 1, (width, id)
            assert width - 20 <= boxes[-1]["x"] + boxes[-1]["width"] <= width, (width, id)  # on the right, on their own line too
            title = console.locator("#title").bounding_box()
            assert title["x"] + title["width"] <= boxes[0]["x"] or title["y"] + title["height"] <= boxes[0]["y"], (width, id)
            assert console.evaluate("['work', 'work-title'].every((id) => { const e = document.getElementById(id); return e.scrollWidth <= e.clientWidth })")
            console.click("#more")
            expect(console.locator("#more-menu")).to_have_attribute("style", re.compile("top"))
            menu = console.locator("#more-menu").bounding_box()
            assert menu["x"] >= 0 and menu["x"] + menu["width"] <= width and menu["y"] + menu["height"] <= height


@pytest.mark.parametrize("console", ["it-IT", "en-US"], indirect=True)
def test_the_header_stays_still_during_a_run(console):
    """The text of the button gets longer: the commands must not go to another line, and back."""
    console.set_viewport_size({"width": 800, "height": 600})
    held = []
    console.route("**/functions/alfa/run", held.append)
    header, run = console.locator("#work-title"), console.locator("#run")
    before = header.bounding_box(), run.inner_text()
    run.click()
    expect(run).to_be_disabled()
    expect(run).not_to_have_text(before[1])
    assert header.bounding_box() == before[0]
    expect(console.locator("#outcome")).not_to_be_empty()
    held[0].continue_()
    expect(console.locator("#outcome")).to_contain_text("OK 200")


def test_the_editor_has_the_room_it_had(console, project, make, write_chain):
    """The heights are those of when every command was in the header."""
    make("w" * 63)
    write_chain("festa", "alfa")
    write_chain("f" * 63, "alfa")
    publish(project, "alfa")
    console.set_viewport_size({"width": 1280, "height": 800})
    for id, height in (("functions/alfa", 392), ("chains/festa", 392), (f"functions/{'w' * 63}", 324), (f"chains/{'f' * 63}", 350)):
        console.goto(f"{console.base}/console#/p/{id}/code")
        console.reload()
        console.wait_for_selector(".view-line")
        assert round(console.locator("#editor").bounding_box()["height"]) >= height, id


def test_the_variables_of_the_trials_are_next_to_the_test(console, project, make):
    long = "g" * 63
    open_with_tests(console, project, make, **{"t" * 60: {"variables": long}})
    create_variables(project, long)
    console.reload()
    console.wait_for_selector(".view-line")
    choice = console.get_by_role("combobox", name="con le variabili:")
    expect(choice).to_have_value(long)
    for width, height in ((800, 600), (1280, 800)):
        console.set_viewport_size({"width": width, "height": height})
        console.click("#run")
        expect(console.locator("#outcome")).to_contain_text("OK 200")
        boxes = [console.locator(which).bounding_box() for which in ("#test-choice", "#variables-choice", "#outcome", "#result-tabs")]
        for box, after in zip(boxes, boxes[1:]):
            assert box["x"] + box["width"] <= after["x"] or box["y"] + box["height"] <= after["y"] + 1, width
        assert all(box["x"] + box["width"] <= width for box in boxes)
        assert console.evaluate("(() => { const e = document.querySelector('#result .bar'); return e.scrollWidth <= e.clientWidth })()")
        assert console.locator("#result-body").bounding_box()["height"] >= 120
    section(console, "Log")
    expect(choice).to_be_hidden()


@pytest.mark.parametrize("scheme", ["light", "dark"])
def test_the_state_has_a_sign(console, data, project, write_chain, scheme):
    """A circle, full if something answers: the text says it too."""
    console.emulate_media(color_scheme=scheme)

    def expect_sign(text, full):
        state = console.locator("#status .state")
        expect(state).to_have_text(text)
        fill, border = state.evaluate("e => { const s = getComputedStyle(e, '::before'); return [s.backgroundColor, s.borderTopColor] }")
        assert (fill == border) is full and (full or fill == "rgba(0, 0, 0, 0)"), text

    expect_sign("mai pubblicata", False)
    console.click("#publish")
    expect(console.locator("#latest")).to_have_text("ultima versione v1")
    expect_sign("non online", False)
    write_chain("festa", "alfa")
    parts = {"functions": {"alfa": "1"}, "chains": {"festa": (project / "chains/festa.yaml").read_text()}, "variables": None}
    console.reload()
    open_chain(console, "festa")
    expect_sign("catena: per usarla, includila in un deployment", False)
    create_deployment(data, "p", "negozio", parts)
    activate(data, "negozio", "1")
    console.reload()
    expect_sign("Online:", True)
    console.click("#functions >> text=alfa")
    expect(console.locator("#title")).to_have_text("alfa")
    expect_sign("Online:", True)
    shutil.rmtree(project / "functions/alfa/versions/1")
    console.reload()
    expect(uses(console)).to_contain_text("negozio non risponde")
    expect_sign("non online", False)


@pytest.mark.parametrize("console", ["en-US"], indirect=True)
def test_english_browser(console):
    assert console.get_attribute("html", "lang") == "en"
    expect(console.locator("#tabs")).to_have_text("CodeTestSettingsLogVersions")
    expect(console.locator("#publish")).to_have_text("Publish")
    expect(console.locator("#sidebar")).to_have_attribute("aria-label", "Project contents")
    console.click("#editor .view-lines")
    console.keyboard.press("ControlOrMeta+a")
    console.keyboard.insert_text("def handler(event, context): return 1 / 0")
    console.click("#run")
    expect(console.locator("#outcome")).to_contain_text("Error 500")
    expect(console.locator("#result-body")).to_contain_text("(handler.py, line 1)")
    console.click("#result-body >> text=Go to handler.py, line 1")
    section(console, "Settings")
    console.fill("#requirements", "x")
    console.click("#tabs >> text=Test")
    expect(console.locator("#test-params")).to_be_visible()
    # the editor too
    assert console.evaluate("globalThis._VSCODE_NLS_LANGUAGE ?? 'en'") == "en"


def test_language_is_changed_and_remembered(console):
    assert console.evaluate("globalThis._VSCODE_NLS_LANGUAGE") == "it"
    picker = console.locator("#sidebar select.language")
    console.click("#editor .view-lines")
    console.keyboard.insert_text("mia")
    picker.select_option("English")
    expect(console.locator("#dialog-title")).to_have_text("Modifiche non salvate")
    console.click("#dialog-buttons >> text=Annulla")
    expect(picker).to_have_value("it")
    expect(console.locator("#editor .view-lines")).to_contain_text("mia")
    picker.select_option("English")
    console.click("#dialog-buttons >> text=Scarta")
    expect(console.locator("#publish")).to_have_text("Publish")
    console.reload()
    expect(console.locator("#publish")).to_have_text("Publish")
    expect(console.locator("#title")).to_have_text("alfa")
    section(console, "Log")
    console.click("#logout")
    expect(console.locator("#login-form button")).to_have_text("Log in")
    enter(console, "sbagliato")
    expect(console.locator("#login-error")).to_have_text("unknown or revoked token")
    console.select_option("#login select.language", "it")
    expect(console.locator("#login-form button")).to_have_text("Entra")


# ---------- theme ----------

LIGHT, DARK = "rgb(251, 251, 250)", "rgb(30, 31, 34)"  # --bg


def expect_theme(page, background):
    """Page and editor together."""
    expect(page.locator("body")).to_have_css("background-color", background)
    expect(page.locator("#editor .monaco-editor").first).to_have_class(re.compile(r"\bvs-dark\b" if background == DARK else r"\bvs\b"))


def test_theme_button(console):
    console.emulate_media(color_scheme="light")
    button = console.locator("#sidebar footer #theme")
    expect(button).to_have_accessible_name("Passa al tema scuro")
    button.click()
    expect_theme(console, DARK)
    expect(button).to_have_accessible_name("Passa al tema chiaro")
    expect(console.locator("#toast")).to_be_hidden()
    console.reload()
    console.wait_for_selector(".view-line")
    expect_theme(console, DARK)
    console.click("#toggle-sidebar")  # reduced to its icons
    button.click()
    expect_theme(console, LIGHT)
    console.emulate_media(color_scheme="dark")  # back to the theme of the system: from now on it follows it again
    expect_theme(console, DARK)
    expect(button).to_have_accessible_name("Passa al tema chiaro")
    button.click()
    expect_theme(console, LIGHT)
    console.click("#logout")
    expect(console.locator("#login")).to_be_visible()
    expect(console.locator("body")).to_have_css("background-color", LIGHT)


def test_theme_in_the_settings(console):
    """In this browser only: nothing is sent, and there is nothing to save."""
    console.emulate_media(color_scheme="light")
    open_settings(console)
    choice, sent = console.locator("#theme-choice"), len(console.sent)
    expect(choice.locator("option")).to_have_text(["Come il sistema", "Chiaro", "Scuro"])
    expect(choice).to_have_value("")
    choice.select_option("Scuro")
    expect(console.locator("body")).to_have_css("background-color", DARK)
    console.click("#theme")
    expect(choice).to_have_value("")
    console.click("#theme")
    expect(choice).to_have_value("dark")
    choice.select_option("Chiaro")
    console.emulate_media(color_scheme="dark")
    expect(console.locator("body")).to_have_css("background-color", LIGHT)  # chosen: it does not follow the system
    choice.select_option("Come il sistema")
    expect(console.locator("body")).to_have_css("background-color", DARK)
    assert [r.url for r in console.sent[sent:] if "/api/" in r.url] == []
    console.click("#open-home")
    expect(console.locator("#home-page")).to_be_visible()  # it did not ask to save


def test_theme_in_the_other_tabs(console):
    """The guide and another tab of the console change too, at once."""
    console.emulate_media(color_scheme="light")
    with console.expect_popup() as opened:
        console.click("#sidebar .guide")
    guide, other = opened.value, console.context.new_page()
    other.data = console.data
    other.goto(f"{console.base}/console#/p/functions/alfa/code")
    log_in(other)
    for page in (guide, other):
        page.emulate_media(color_scheme="light")
    console.click("#theme")
    expect(guide.locator("body")).to_have_css("background-color", DARK)
    expect_theme(other, DARK)
    expect(other.locator("#theme")).to_have_accessible_name("Passa al tema chiaro")
    guide.reload()
    expect(guide.locator("body")).to_have_css("background-color", DARK)


@pytest.mark.parametrize("name", ["index.html", "guide/it.html", "guide/en.html", "guide/module-it.html", "guide/module-en.html"])
def test_theme_is_ready_before_the_page_is_drawn(name):
    """Otherwise the page appears for a moment with the other colours: a module, or a script at the end, runs too late."""
    head = (STATIC / name).read_text(encoding="utf-8").split("</head>")[0]
    assert '<script src="/console/theme.js"></script>' in head


def get_zip(page, *options):
    more(page, "#download")
    for option in options:
        page.check(f"#dialog-content label:has-text('{option}') input")
    with page.expect_download() as found:
        page.click("#dialog-buttons .primary")
    assert found.value.suggested_filename == "alfa.zip"
    return zipfile.ZipFile(found.value.path())


def test_function_is_downloaded_with_the_chosen_parts(console, project):
    console.click("#publish")
    expect(console.locator("#latest")).to_have_text("ultima versione v1")
    section(console, "Impostazioni")
    console.fill("#timeout", "7")
    more(console, "#download")
    expect(console.locator("#dialog-title")).to_have_text("Modifiche non salvate")
    console.click("#dialog-buttons .primary")
    expect(console.locator("#dialog-title")).to_have_text("Scarica zip")
    console.click("#dialog-buttons >> text=Annulla")
    z = get_zip(console)
    assert b"timeout: 7" in z.read("alfa/draft/function.yaml")
    assert "alfa/versions/1/handler.py" in z.namelist() and "alfa/logs/calls.csv" not in z.namelist()
    assert "alfa/logs/calls.csv" in get_zip(console, "Log di esecuzione", "Storico").namelist()


def test_zip_is_uploaded_after_a_preview(console, project, tmp_path):
    file = tmp_path / "pacchetto.zip"
    with zipfile.ZipFile(file, "w") as z:
        for path, text in {
            "alfa/draft/handler.py": "altro", "nuova/draft/handler.py": "def handler(e, c): return 'dallo zip'",
            "nuova/variables.env": "KEY=segreto\n", "nuova/versions/1/handler.py": "", "nuova/versions/2/handler.py": "", "Errata!/draft/handler.py": "",
        }.items():  # fmt: skip
            z.writestr(path, text)
    before = draft(project, "handler.py").read_text()
    console.click("#upload")
    console.set_input_files("#dialog-content input", file)
    console.click("#dialog-buttons .primary")
    expect(console.locator("#dialog-title")).to_have_text("pacchetto.zip")
    preview = console.locator("#dialog-content")
    for text in ("Esiste già una funzione o una catena", "da aggiungere a quelle del progetto: KEY", "Nome non valido", "versioni precedenti"):
        expect(preview).to_contain_text(text)
    expect(preview).not_to_contain_text("segreto")
    assert not (project / "functions/nuova").exists()
    console.click("#dialog-buttons >> text=Carica (1)")
    expect(console.locator("#title")).to_have_text("nuova")
    console.click("#run")
    expect(console.locator("#result-body")).to_contain_text("dallo zip")
    assert draft(project, "handler.py").read_text() == before


def test_template_and_wrong_file(console, tmp_path):
    console.click("#upload")
    with console.expect_download() as found:
        console.click("#dialog-content >> text=Scarica il modello")
    assert "LEGGIMI.txt" in zipfile.ZipFile(found.value.path()).namelist()
    (tmp_path / "x.zip").write_text("no")
    console.set_input_files("#dialog-content input", tmp_path / "x.zip")
    console.click("#dialog-buttons .primary")
    expect(console.locator("#toast")).to_contain_text("non è uno zip valido")


def test_dashboard(console, project, make, deploy, calls):
    make("dashboard")
    for name in ("alfa", "dashboard"):
        publish(project, name)
    deploy()
    for path in ("/d/alfa", "/d/alfa", "/d/dashboard"):
        assert calls.get(console.base + path).status == 200
    console.click("#run")
    expect(console.locator("#outcome")).to_contain_text("200")
    section(console, "Impostazioni")
    console.fill("#timeout", "12")

    console.click("#open-dashboard")
    expect(console.locator("#work")).to_be_hidden()
    expect(console.locator("#total-calls")).to_have_text("3")
    expect(console.locator("#stats-functions tr td:nth-child(-n+4)")).to_have_text(["alfa", "p", "d", "2", "dashboard", "p", "d", "1"])
    expect(console.locator("#chart .band")).to_have_count(24)
    console.keyboard.press("ControlOrMeta+s")  # nothing to save here
    console.check("#with-tests")
    expect(console.locator("#total-calls")).to_have_text("4")
    expect(console.locator("#stats-functions tr:has-text('prova')")).to_have_count(1)
    console.select_option("#period", "30")
    expect(console.locator("#chart .band")).to_have_count(30)
    console.locator("#chart .band").last.hover()
    expect(console.locator("#chart-detail")).to_contain_text("Chiamate 4")

    console.click("#functions >> text=alfa")  # the unsaved work is still there
    assert console.input_value("#timeout") == "12"
    assert "timeout: 30" in draft(project, "function.yaml").read_text()
    console.click("#open-dashboard")
    console.click("#stats-functions tr:has-text('dashboard') td:last-child")
    console.click("#dialog-buttons >> text=Annulla")
    expect(console.locator("#dashboard")).to_be_visible()
    console.click("#stats-functions tr:has-text('dashboard') a")
    console.click("#dialog-buttons >> text=Scarta")
    expect(console.locator("#title")).to_have_text("dashboard")
    expect(console.locator("#calls tr")).to_have_count(1)
    expect(console.locator("#calls td:nth-child(2)")).to_have_text("d v1 · caller")
    assert console.url.endswith("#/p/functions/dashboard/log")
    console.click("#open-dashboard")
    expect(console.locator("#dashboard")).to_be_visible()
    console.reload()
    expect(console.locator("#total-calls")).to_have_text("4")  # with the trials: the address keeps the choices
    expect(console.locator("#chart .band")).to_have_count(30)


@pytest.fixture
def cgroup(tmp_path, monkeypatch):
    """The counters of a container that uses 50 MB. To be requested before `console`, which starts the service."""
    folder = tmp_path / "cgroup"
    folder.mkdir()
    for name, text in {"cpu.stat": "usage_usec 0", "cpu.max": "400000 100000", "memory.current": str(50 * 1024**2),
                       "memory.stat": "inactive_file 0", "memory.max": str(2 * 1024**3)}.items():  # fmt: skip
        (folder / name).write_text(text)
    monkeypatch.setattr(monitor, "CGROUP", folder)
    monkeypatch.setattr(monitor, "EVERY", 0.2)
    return folder


def test_monitor(cgroup, console, project):
    section(console, "Impostazioni")
    console.fill("#timeout", "12")
    console.clock.install()
    console.click("#open-monitor")
    expect(console.locator("#work")).to_be_hidden()
    expect(console.locator("#open-monitor")).to_have_attribute("aria-current", "true")
    expect(console.locator("#memory-now")).to_have_text("50 MB")
    expect(console.locator("#memory-limit")).to_have_text("su 2 GB")
    expect(console.locator("#cpu-now")).to_have_text("0%")
    expect(console.locator("#cpu-limit")).to_have_text("su 4 core")
    expect(console.locator("#disk tr")).to_have_count(3)
    expect(console.locator("#disk")).to_contain_text("Librerie")
    expect(console.locator("#disk tr").first).to_contain_text(re.compile(r"[1-9]\d* KB"))  # small, but not nothing
    console.locator("#memory-chart").hover()
    expect(console.locator("#memory-detail")).to_contain_text("50 MB")

    (cgroup / "memory.current").write_text(str(80 * 1024**2))
    time.sleep(0.5)
    console.clock.fast_forward(10_000)  # the page refreshes by itself
    expect(console.locator("#memory-now")).to_have_text("80 MB")
    console.reload()
    expect(console.locator("#memory-now")).to_have_text("80 MB")
    console.click("#open-dashboard")
    expect(console.locator("#monitor")).to_be_hidden()
    console.click("#functions >> text=alfa")
    expect(console.locator("#title")).to_have_text("alfa")


def test_monitor_outside_a_container(console, monkeypatch):
    console.click("#open-monitor")
    expect(console.locator("#disk tr")).to_have_count(3)
    expect(console.locator("#monitor")).to_contain_text("solo nel container")
    expect(console.locator("#memory-chart")).to_be_hidden()


@pytest.mark.parametrize("found, state, shown", [
    (Isolation(True), "Attivo", "ogni funzione vede solo i suoi file"),
    (Isolation(False, "outside"), "Non attivo", "LiteFunc gira fuori da Docker."),
    (Isolation(False, "ubuntu", "bwrap: setting up uid map"), "Non attivo", "Ubuntu vieta i container annidati"),
    (Isolation(False, "refused", "bwrap: <b>no</b> " + "x" * 300), "Non attivo", "controlla security_opt"),
], ids=["active", "outside", "ubuntu", "refused"])  # fmt: skip
def test_monitor_says_whether_the_functions_are_isolated(console, monkeypatch, found, state, shown):
    monkeypatch.setattr(sandbox, "check", lambda: found)
    tick(console.app)
    console.set_viewport_size({"width": 520, "height": 800})
    console.goto(f"{console.base}/console#monitor")
    block = console.locator("#isolation")
    expect(console.locator("#disk tr")).to_have_count(3)  # the widest thing on the page
    expect(console.locator("#isolation-state")).to_have_text(state)  # visible also here, without cgroup
    expect(console.locator("#isolation-state use")).to_have_attribute("href", re.compile("#confirm" if found.active else "#warning"))
    expect(block).to_contain_text(shown)
    expect(block.get_by_text("Una funzione può leggere i segreti degli altri progetti.")).to_have_count(0 if found.active else 1)
    expect(block.get_by_role("link", name="Come si fa")).to_have_count(1 if found.reason == "ubuntu" else 0)
    said = console.locator("#isolation-said")
    if found.reason == "refused":
        expect(said).to_have_text(found.detail)  # as text, not as HTML
    else:
        expect(said).to_be_hidden()
    assert console.evaluate("[...document.querySelectorAll('#monitor .content, html')].every((n) => n.scrollWidth <= n.clientWidth)")


@pytest.mark.parametrize("found, shown", [
    (Isolation(True), None),
    (Isolation(False, "outside"), "LiteFunc gira fuori da Docker."),
    (Isolation(False, "ubuntu", "bwrap: setting up uid map"), "Ubuntu vieta i container annidati"),
    (Isolation(False, "refused", "bwrap: no"), "controlla security_opt"),
], ids=["active", "outside", "ubuntu", "refused"])  # fmt: skip
def test_home_warns_when_the_functions_are_not_isolated(console, monkeypatch, found, shown):
    monkeypatch.setattr(sandbox, "check", lambda: found)
    tick(console.app)
    console.set_viewport_size({"width": 520, "height": 800})
    console.click("#open-monitor")
    console.click("#open-home")
    expect(console.locator("#home-list")).to_be_visible()
    warning = console.get_by_role("note").filter(has_text="Le funzioni non sono isolate")
    if found.active:
        return expect(warning).to_have_count(0)
    expect(warning).to_contain_text("Una funzione può leggere i segreti degli altri progetti.")
    expect(warning).to_contain_text(shown)
    assert console.evaluate("[...document.querySelectorAll('#home-page .content, html')].every((n) => n.scrollWidth <= n.clientWidth)")
    warning.get_by_role("link", name="Monitor").click()
    expect(console.locator("#isolation-state")).to_have_text("Non attivo")


def test_a_stopped_engine_is_seen(cgroup, console, monkeypatch):
    """The console goes on without it: someone must say so."""
    engine, last = console.app.routes[-1].endpoint, time.time() - 90
    monkeypatch.setattr(type(engine), "tick", lambda self: asyncio.sleep(0))
    file = engine_folder(console.data) / "state.json"
    state = json.loads(file.read_bytes())
    file.write_text(json.dumps(state | {"time": last}))
    console.clock.install()
    console.click("#open-home")
    home = console.locator("#home-page").get_by_role("note").filter(has_text="Il motore non dà segni di vita")
    expect(home).to_contain_text(time.strftime("%H:%M", time.localtime(last)))
    expect(home).to_contain_text("Se invece rispondono")  # it answers also when it cannot write its state
    home.get_by_role("link", name="Monitor").click()
    notice = console.locator("#monitor").get_by_role("note").filter(has_text="Il motore non dà segni di vita")
    expect(notice).to_be_visible()
    expect(console.locator("#cpu-now")).to_have_text("–")  # never an old number as if it were of now
    file.unlink()
    console.clock.fast_forward(10_000)
    expect(notice).to_contain_text("Non è ancora partito")
    expect(console.locator("#monitor-unavailable")).to_be_hidden()
    file.write_text(json.dumps(state | {"time": time.time() + 3600}))
    console.clock.fast_forward(10_000)
    expect(notice).to_have_count(0)
    console.click("#functions >> text=alfa")  # the rest works
    expect(console.locator("#title")).to_have_text("alfa")
    console.click("#open-home")
    expect(console.locator("#home-list")).to_be_visible()
    expect(home).to_have_count(0)


def test_why_of_the_isolation(console, monkeypatch):
    monkeypatch.setattr(sandbox, "check", lambda: Isolation(True))
    tick(console.app)
    console.click("#open-monitor")
    why = console.locator("#isolation .why")
    expect(why).to_have_attribute("href", "/console/guide/it.html#isolation")
    expect(why).to_have_accessible_name(re.compile("^Ogni funzione gira in un piccolo container"))
    why.hover()
    expect(console.locator("#tooltip")).to_contain_text("non i segreti degli altri progetti")
    console.mouse.move(0, 0)
    console.locator("#refresh-monitor").focus()
    console.keyboard.press("Tab")
    expect(why).to_be_focused()
    expect(console.locator("#tooltip")).to_contain_text("non i segreti degli altri progetti")


def test_empty_dashboard(console):
    console.click("#open-dashboard")
    expect(console.locator("#total-calls")).to_have_text("0")
    expect(console.locator("#stats-functions")).to_contain_text("Nessuna chiamata")
    expect(console.locator("#chain-stats")).to_be_hidden()


@pytest.mark.parametrize("console, title", [("it-IT", "Guida"), ("en-GB", "Guide")], indirect=["console"])
def test_guide_opens_in_the_chosen_language(console, title):
    with console.expect_popup() as opened:
        console.click("#sidebar .guide")
    guide = opened.value
    expect(guide.locator("h1")).to_contain_text(title)
    problems = []
    guide.on("console", lambda m: problems.append(m.text) if m.type == "error" else None)
    guide.reload()
    guide.click("nav a >> nth=3")
    assert problems == [] and "#" in guide.url
    guide.close()


def test_save_from_the_dashboard_shows_what_is_wrong(console, make):
    make("beta")
    console.reload()
    console.wait_for_selector(".view-line")
    section(console, "Impostazioni")
    console.fill("#timeout", "")
    console.click("#open-dashboard")
    expect(console.locator("#dashboard")).to_be_visible()
    console.click("#functions >> text=beta")
    console.click("#dialog-buttons >> text=Salva")
    expect(console.locator("#timeout")).to_be_focused()
    expect(console.locator("#title")).to_have_text("alfa")
    assert console.url.endswith("#/p/functions/alfa/settings")


def test_tags_filter_the_functions(console, project, make):
    make("beta", yaml="tags: [report]")
    make("gamma")
    console.reload()
    console.wait_for_selector(".view-line")
    section(console, "Impostazioni")
    console.fill("#tags", "Email, report,")
    console.click("#save")
    expect(console.locator("#tag-filter button")).to_have_text(["email", "report"])  # without reloading
    expect(console.locator("#tags")).to_have_value("email, report")
    assert 'tags: ["email", "report"]' in draft(project, "function.yaml").read_text()

    console.click("#tag-filter >> text=report")
    expect(console.locator("#functions li")).to_have_text(["alfa", "beta"])
    expect(console.locator("#functions-count")).to_have_text("2/3")
    expect(console.locator("#tag-filter >> text=report")).to_be_focused()
    console.click("#tag-filter >> text=email")
    expect(console.locator("#functions li")).to_have_text(["alfa"])
    console.click("#tag-filter >> text=email")
    expect(console.locator("#functions li")).to_have_text(["alfa", "beta", "gamma"])


def test_new_function_is_not_hidden_by_the_filter(console, make):
    make("beta", yaml="tags: [report]")
    console.reload()
    console.wait_for_selector(".view-line")
    console.click("#tag-filter >> text=report")
    console.click("#new-function")
    console.fill("#dialog-content input", "gamma")
    console.click("#dialog-buttons .primary")
    expect(console.locator("#title")).to_have_text("gamma")
    expect(console.locator("#functions [aria-current=true]")).to_have_text("gamma")
    expect(console.locator("#tag-filter [aria-pressed=true]")).to_have_count(0)


def test_closed_section_is_remembered(console):
    console.click("#functions-toggle")
    expect(console.locator("#functions")).to_be_hidden()
    console.reload()
    console.wait_for_selector(".view-line")
    expect(console.locator("#functions")).to_be_hidden()
    expect(console.locator("#chains")).to_be_attached()
    console.click("#functions-toggle")
    expect(console.locator("#functions >> text=alfa")).to_be_visible()


def test_sidebar_is_reduced_to_icons(console):
    expect(console.locator("#version")).to_have_text(re.compile(r"v\d+\.\d+\.\d+"))
    console.click("#toggle-sidebar")
    expect(console.locator("#groups")).to_be_hidden()
    console.reload()
    console.wait_for_selector(".view-line")
    expect(console.locator("#groups")).to_be_hidden()
    console.click("#open-monitor")
    expect(console.locator("#monitor")).to_be_visible()
    console.click("#chains-shortcut")
    expect(console.locator("#functions >> text=alfa")).to_be_visible()
    expect(console.locator("#chains-toggle")).to_be_focused()


def test_the_menu_puts_the_server_last(console):
    toggle, monitor = console.locator("#server-toggle"), console.locator("#open-monitor")
    expect(toggle).to_have_text("Server")
    expect(toggle).to_have_attribute("aria-expanded", "true")
    console.focus("#toggle-sidebar")
    found = []
    while len(found) < 30 and "logout" not in found:
        console.keyboard.press("Tab")
        found.append(console.evaluate("(({ id, dataset, classList }) => id || dataset.id || classList[0])(document.activeElement)"))
    assert found == [
        "open-home", "open-dashboard", "open-project", "new-project", "project-choice",
        "deployments-toggle", "new-deployment", "functions-toggle", "upload", "new-function", "functions/alfa",
        "chains-toggle", "new-chain", "variables-toggle", "new-variables",
        "server-toggle", "open-monitor", "open-tokens", "open-activity", "open-templates", "open-settings", "guide", "language", "theme", "logout",
    ]  # fmt: skip
    line = "(({ borderTopWidth, borderTopStyle }) => [borderTopWidth, borderTopStyle])(getComputedStyle(document.querySelector('.group.server')))"
    assert console.evaluate(line) == ["1px", "solid"]

    def reload(address):
        console.goto(f"{console.base}/console{address}")
        console.reload()

    toggle.click()
    expect(monitor).to_be_hidden()
    reload("#/p/functions/alfa/code")
    expect(console.locator("#title")).to_have_text("alfa")
    expect(monitor).to_be_hidden()
    for address, page in {"#monitor": "monitor", "#tokens": "tokens", "#tokens/new": "new-token", "#activity": "activity", "#templates": "templates", "#settings": "settings"}.items():
        reload(address)  # a page of the section: it is seen open
        expect(console.locator(f"#{page}")).to_be_visible()
        expect(toggle).to_have_attribute("aria-expanded", "true")
        expect(console.locator(".server [aria-current=true]")).to_be_visible()
    reload("#monitor")
    expect(monitor).to_be_visible()
    toggle.click()  # it can be closed there too, and reading the page again leaves it so
    with console.expect_response("**/api/monitor*"):
        console.click("#refresh-monitor")
    expect(monitor).to_be_hidden()
    reload("#monitor")
    expect(monitor).to_be_visible()
    console.click("#open-home")
    expect(console.locator("#home-page")).to_be_visible()
    expect(monitor).to_be_hidden()  # it was open only for its page
    toggle.click()
    monitor.click()
    console.click("#open-home")
    expect(console.locator("#home-page")).to_be_visible()
    expect(monitor).to_be_visible()


@pytest.mark.parametrize("console", ["it-IT", "en-GB"], indirect=True)
def test_the_menu_leaves_room_for_the_project(console):
    console.set_viewport_size({"width": 1280, "height": 800})
    height = "document.querySelector('#groups').clientHeight"
    assert console.evaluate(height) >= 308
    console.click("#server-toggle")
    assert console.evaluate(height) >= 460


def test_the_narrow_menu_always_shows_the_server(console):
    console.click("#server-toggle")
    expect(console.locator("#open-monitor")).to_be_hidden()
    console.click("#toggle-sidebar")
    expect(console.locator("#server-toggle")).to_be_hidden()
    icons = "[...document.querySelectorAll('#sidebar .page')].filter((b) => b.checkVisibility()).sort((a, b) => a.getBoundingClientRect().top - b.getBoundingClientRect().top).map((b) => b.id)"
    assert console.evaluate(icons) == [
        "open-home", "open-dashboard", "open-project", "deployments-shortcut", "functions-shortcut", "chains-shortcut", "variables-shortcut",
        "open-monitor", "open-tokens", "open-activity", "open-templates", "open-settings",
    ]  # fmt: skip
    console.click("#toggle-sidebar")
    expect(console.locator("#open-monitor")).to_be_hidden()


def test_icons_have_a_name(console):
    """Every button without a text says what it does, to the eye and to a screen reader."""
    console.click("#toggle-sidebar")
    nameless = "[...document.querySelectorAll('#app button, #app a')].filter(b => b.checkVisibility() && !b.innerText.trim() && !b.ariaLabel)"
    assert console.evaluate(f"{nameless}.map(b => b.id)") == []
    tooltip = console.locator("#tooltip")
    console.hover("#open-monitor")  # the sidebar is narrow
    expect(tooltip).to_have_text("Monitor")
    console.hover("#save")
    expect(tooltip).to_have_text("Ctrl o Cmd + S")  # its name is already visible
    console.hover("#run")
    expect(tooltip).to_have_text("Ctrl o Cmd + Invio")
    console.hover("#publish")
    expect(tooltip).to_be_hidden()
    console.focus("#deployments-shortcut")
    for name in ("Funzioni", "Catene"):
        console.keyboard.press("Tab")
        expect(tooltip).to_have_text(name)
    console.keyboard.press("Escape")
    expect(tooltip).to_be_hidden()


def test_every_page_has_one_title(console, shop):
    for button, page in (
        ("#open-home", "home-page"), ("#open-project", "project-page"), ("#open-dashboard", "dashboard"), ("#open-monitor", "monitor"), ("#open-tokens", "tokens"),
        ("#add-token", "new-token"), ("#open-activity", "activity"), ("#open-templates", "templates"), ("#open-settings", "settings"), ("#variables >> text=prod", "variables-page"),
        ("#deployments >> text=shop", "deployment-page"), ("#deployment-versions >> text=Attiva", "activation-page"), ("#functions >> text=alfa", "work"),
    ):  # fmt: skip
        console.click(button)
        expect(console.locator("main:visible")).to_have_id(page)
        expect(console.get_by_role("heading", level=1)).to_have_count(1)
        expect(console.locator("main:visible").get_by_role("heading", level=1)).not_to_be_empty()
    expect(console.locator("#sidebar").get_by_role("heading", level=2)).to_have_count(5)


def test_skip_to_the_content(console):
    console.focus("#toggle-sidebar")  # it was the first
    console.keyboard.press("Shift+Tab")
    skip = console.get_by_role("button", name="Salta al contenuto")
    expect(skip).to_be_focused()
    expect(skip).to_be_in_viewport()
    address = console.url
    console.keyboard.press("Enter")
    expect(console.locator("#work")).to_be_focused()
    assert console.url == address  # the address says which page is open
    console.keyboard.press("Tab")
    assert console.evaluate("document.activeElement.closest('main')?.id") == "work"
    expect(skip).not_to_be_in_viewport()


def test_dialogs_columns_and_messages_have_a_name(console, shop):
    console.click("#new-chain")
    expect(console.get_by_role("dialog", name="Nuova catena")).to_be_visible()
    console.keyboard.press("Escape")
    empty = "[...document.querySelectorAll('th')].filter((th) => !th.textContent.trim() && !['activation-trials', 'deployment-differences'].includes(th.id)).length"
    assert console.evaluate(empty) == 0
    assert console.evaluate("getComputedStyle(document.getElementById('toast')).display") != "none"  # there before the message, or it is not announced
    expect(console.locator("#toast")).to_be_hidden()


def contrast(page, selector, front, back, under=None):
    """The WCAG ratio between two colours of an element. If the second one is transparent, below it is the background of `under`."""
    paint = """(e, [front, back, under]) => [[back], [back, front]].map((names) => {
        const pen = Object.assign(document.createElement("canvas"), { width: 1, height: 1 }).getContext("2d");
        const style = getComputedStyle(e);
        for (const colour of [under && getComputedStyle(document.querySelector(under)).backgroundColor, ...names.map((name) => style[name])]) {
            if (!colour) continue;
            pen.fillStyle = colour; // also color-mix, which is not given back as rgb()
            pen.fillRect(0, 0, 1, 1);
        }
        return [...pen.getImageData(0, 0, 1, 1).data];
    })"""

    def luminance(pixel):
        assert pixel[3] == 255, f"{selector}: what is below {back}?"
        linear = [c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4 for c in (value / 255 for value in pixel[:3])]
        return 0.2126 * linear[0] + 0.7152 * linear[1] + 0.0722 * linear[2]

    dark, light = sorted(luminance(pixel) for pixel in page.locator(selector).evaluate(paint, [front, back, under]))
    return (light + 0.05) / (dark + 0.05)


@pytest.mark.parametrize("scheme", ["light", "dark"])
def test_what_deletes_is_red(console, project, scheme):
    """The button that confirms: red if something is lost, as with the others if something is created."""
    console.emulate_media(color_scheme=scheme)
    red, green = ("rgb(179, 38, 30)", "rgb(11, 110, 95)") if scheme == "light" else ("rgb(255, 138, 128)", "rgb(76, 195, 174)")
    confirms = "#dialog-buttons .primary"
    for button, color in [("#delete", red), ("#new-function", green)]:
        more(console, button) if button in MORE else console.click(button)
        expect(console.locator(confirms)).to_have_css("background-color", color)
        assert contrast(console, confirms, "color", "backgroundColor") >= 4.5
        expect(console.locator("#dialog-buttons button").first).to_have_text("Annulla")
        console.keyboard.press("Escape")
        expect(console.locator("#dialog")).to_be_hidden()
    new_token(console, "ci")
    console.click("#open-home")
    expect(console.locator(confirms)).to_have_text("Scarta")
    expect(console.locator(confirms)).to_have_css("background-color", red)


@pytest.mark.parametrize("scheme", ["light", "dark"])
def test_what_opens_a_deletion_is_red_too(console, shop, scheme):
    """Written in red wherever it is; filled with red only when it confirms."""
    console.emulate_media(color_scheme=scheme)
    red = "rgb(179, 38, 30)" if scheme == "light" else "rgb(255, 138, 128)"
    new_token(console, "ci")
    grant(console, "read", "tutti i progetti").check()
    create_token(console)
    pages = {
        "/p": ["Elimina progetto"], "/p/deployments/shop/versions": ["Elimina", "Elimina"], "/p/variables/prod": ["Elimina", "", ""],
        "tokens": ["Revoca", "Revoca"],
    }
    for address, names in pages.items():
        console.evaluate("a => { location.hash = a }", address)
        buttons = console.locator("button:visible:has(use[href$='#delete'])")
        expect(buttons).to_have_text(names)
        for i in range(len(names)):
            button = f"button:visible:has(use[href$='#delete']) >> nth={i}"
            expect(console.locator(button)).to_have_css("color", red)
            expect(console.locator(button)).to_have_css("border-top-color", red)
            if console.locator(button).is_enabled():
                console.hover(button)
            assert contrast(console, button, "color", "backgroundColor", under="body") >= 4.5, (address, i)
    console.goto(f"{console.base}/console#/p/functions/alfa/code")
    open_files(console)
    pick(console, "requirements.txt")
    expect(console.locator("#files-actions >> text=Elimina")).to_have_css("color", red)


@pytest.mark.parametrize("scheme", ["light", "dark"])
def test_fields_and_counts_have_enough_contrast(console, project, make, scheme):
    make("alfa", yaml="tags: [email]\n")
    console.emulate_media(color_scheme=scheme)
    console.reload()
    console.wait_for_selector(".view-line")
    section(console, "Impostazioni")
    for field in ("#timeout", "#tags", "#requirements", "#project-choice"):
        assert contrast(console, field, "borderTopColor", "backgroundColor") >= 3, field
    for kind in ("deployments", "functions", "chains", "variables"):
        assert contrast(console, f"#{kind}-count", "color", "backgroundColor", under="#sidebar") >= 4.5, kind
    assert console.locator("#tag-filter button").first.bounding_box()["height"] >= 24


def test_technical_fields_are_not_corrected(console):
    fields = ("#test-name", "#test-path", "#test-file-field", "#tags", "#server-url", "#server-name", "#token-name", "#compose-name")
    for field in fields:
        assert console.locator(field).evaluate("e => [e.spellcheck, e.autocomplete]") == [False, "off"], field


def test_buttons_with_consequences_have_icon_and_text(console, project):
    publish(project, "alfa"), publish(project, "alfa")
    console.reload()
    console.wait_for_selector(".view-line")

    def check(selector, text):
        expect(console.locator(selector)).to_have_text(text)
        expect(console.locator(selector).locator(".icon")).to_be_visible()

    for selector, text in {
        "#save": "Salva", "#run": "Prova", "#publish": "Pubblica", "#open-files": "File (3)",
    }.items():  # fmt: skip
        check(selector, text)
    console.click("#more")
    check("#delete", "Elimina")
    section(console, "Test")
    check("#delete-test", "Elimina test")
    section(console, "Impostazioni")
    console.check("#launch-schedule")
    check("#add-time", "Aggiungi orario")
    console.check("#launch-http")
    section(console, "Versioni")
    check("#versions tr:first-child .load", "Porta in bozza")
    new_deployment(console, "negozio")
    for selector, text in {
        "#new-version": "Nuova versione", "#delete-deployment": "Elimina", "#deployment-versions button >> nth=0": "Prova",
        "#deployment-versions button >> nth=1": "Attiva", "#deployment-versions button >> nth=2": "Elimina",
    }.items():  # fmt: skip
        check(selector, text)
    console.click("#deployment-versions >> text=Attiva")
    for selector, text in {"#activation-cancel": "Annulla", "#activation-try": "Prova la v1", "#activation-confirm": "Attiva la v1"}.items():
        check(selector, text)
    console.click("#functions >> text=alfa")
    section(console, "Versioni")
    check("#stash", "Metti da parte la bozza")


def test_every_action_has_an_icon(console, project):
    """Without an icon only what is chosen by name: tabs, functions, tags and rows of a table."""
    named = "[role=tab], li > [data-id], #files-list .name, .link, #tag-filter button, #calls button, #stats-functions a, #stats-chains a, [data-sort] button"
    plain = f"b => b.checkVisibility() && !b.matches('{named}') && !b.querySelector('.icon')"

    def check(where):
        found = console.evaluate(f"[...document.querySelectorAll('button, a')].filter({plain}).map(b => b.id || b.textContent)")
        assert found == [], where

    publish(project, "alfa"), publish(project, "alfa")
    console.reload()
    console.wait_for_selector(".view-line")
    edit(console, "handler.py", "def handler(event, context):\n    return 1 / 0\n")
    console.click("#run")
    expect(console.locator("#result-body")).to_contain_text("Vai a")
    check("error")
    edit(console, "handler.py", "def handler(event, context):\n    return b'x'\n")
    console.click("#run")
    expect(console.locator("#result-body")).to_contain_text("Scarica il risultato")
    check("result")
    section(console, "Test")
    console.select_option("#test-type", "multipart/form-data")
    console.set_input_files("#test-file", {"name": "a.txt", "mimeType": "text/plain", "buffer": b"x"})
    expect(console.locator("#test-files")).to_contain_text("a.txt")
    check("test")
    for name in ("Impostazioni", "Log", "Versioni"):
        section(console, name)
        expect(console.locator({"Impostazioni": "#timeout", "Log": "#calls tr", "Versioni": "#versions .square"}[name]).first).to_be_visible()
        check(name)
    console.click("#more")
    check("more")
    console.keyboard.press("Escape")
    section(console, "Codice")
    open_files(console)
    console.check("#files-all")
    check("files")
    console.click("#close-files")
    for button in ("#new-function", "#new-chain", "#upload", "#save-template", "#delete", "#new-project", "#new-variables"):
        more(console, button) if button in MORE else console.click(button)
        check(button)
        console.click("#dialog-buttons >> text=Annulla")
        expect(console.locator("#dialog")).to_be_hidden()
    for button, page in {"#open-dashboard": "#dashboard", "#open-monitor": "#monitor", "#open-project": "#project-page", "#open-home": "#home-page", "#open-tokens": "#tokens", "#add-token": "#new-token", "#open-activity": "#activity", "#open-templates": "#templates", "#open-settings": "#settings", "#new-deployment": "#compose-page"}.items():
        console.click(button)
        expect(console.locator(page)).to_be_visible()
        check(page)
    new_variables(console, "prod")
    check("#variables-page")
    new_deployment(console, "negozio")
    for name in ("Prova", "Log", "Versioni"):
        console.click(f"#deployment-tabs >> text={name}")
        expect(console.locator({"Prova": "#run-deployment", "Log": "#deployment-calls tr", "Versioni": "#deployment-versions tr"}[name])).to_be_visible()
        check(f"deployment {name}")
    console.click("#deployment-versions >> text=Attiva")
    expect(console.locator("#activation-page")).to_be_visible()
    check("activation")
    console.click("#logout")
    console.click("#dialog-buttons .primary")
    expect(console.locator("#login")).to_be_visible()
    check("login")


def test_dialog_buttons_have_an_icon():
    """Some dialogs are rare, for example a conflict: check them in the code."""
    buttons = re.findall(r'(?<!push\()\["\w+", (?:t\(|current ).*', SCRIPTS)
    assert len(buttons) > 15 and [b for b in buttons if 'icon("' not in b] == []


def test_icons_exist():
    known = set(re.findall(r'<symbol id="([^"]+)"', (STATIC / "icons.svg").read_text()))
    in_code = set(re.findall(r'\bicon\((?:\w+ \? )?"([^"]+)"', SCRIPTS))
    pages = [STATIC / "index.html", *(STATIC / "guide").glob("*.html")]
    assert {name for page in pages for name in re.findall(r"icons\.svg#([^\"]+)", page.read_text(encoding="utf-8"))} | in_code == known


def test_compare_versions(console, project, make):
    publish(project, "alfa")
    make("alfa", "def handler(event, context):\n    return '<img src=x onerror=alert(1)>'\n")
    publish(project, "alfa")
    make("alfa", "def handler(event, context):\n    return 'bozza'\n")
    console.reload()
    console.wait_for_selector(".view-line")
    section(console, "Versioni")
    handler = console.locator("#diff details", has_text="handler.py")
    expect(handler.locator(".removed .line")).to_have_text("    return '<img src=x onerror=alert(1)>'")  # the latest, at once
    expect(handler.locator(".added .line")).to_have_text("    return 'bozza'")

    console.click("#versions tr:has-text('v1') .square")  # with the draft
    expect(handler.locator(".removed .line")).to_have_text("    return 'ciao'")
    expect(handler.locator(".added .line")).to_have_text("    return 'bozza'")

    console.select_option("#diff-to", "2")  # with another version
    expect(handler.locator(".added .line")).to_have_text("    return '<img src=x onerror=alert(1)>'")  # as text
    expect(console.locator("#diff img")).to_have_count(0)
    assert handler.locator("tr:not(.hunk)").all_inner_texts()[0].split("\t")[:2] == ["1", "1"]
    expect(console.locator("#diff-summary")).to_contain_text("+1")
    assert console.locator("#diff").bounding_box()["y"] > console.locator("#versions").bounding_box()["y"]

    keyword = handler.locator(".added .line span span", has_text="return")
    colour = "e => getComputedStyle(e).color"
    light = keyword.evaluate(colour)
    console.emulate_media(color_scheme="dark")
    console.wait_for_function("light => getComputedStyle(document.querySelector('#diff .added .line span span:nth-child(2)')).color !== light", arg=light)
    section(console, "Codice")
    in_editor = console.locator("#editor .view-line span span", has_text="return").evaluate(colour)
    section(console, "Versioni")
    assert keyword.evaluate(colour) == in_editor
    console.click("#theme")
    console.wait_for_function("light => getComputedStyle(document.querySelector('#diff .added .line span span:nth-child(2)')).color === light", arg=light)

    # a second choice before the answer to the first one
    console.evaluate("() => { const f = fetch; window.fetch = async (...a) => { await new Promise((r) => setTimeout(r, 300)); return f(...a); }; }")
    console.select_option("#diff-from", "2")
    console.select_option("#diff-to", "1")
    expect(handler.locator(".added .line")).to_have_text("    return 'ciao'")
    expect(console.locator("#diff-to")).to_have_value("1")

    console.select_option("#diff-to", "2")
    expect(console.locator("#diff")).to_have_text("Nessuna differenza tra v2 e v2.")

    # what changes the versions or the draft compares again
    console.select_option("#diff-from", "1")
    console.select_option("#diff-to", "draft")
    expect(handler.locator(".added .line")).to_have_text("    return 'bozza'")
    console.click("#versions tr:has-text('v1') .load")
    expect(console.locator("#diff")).to_have_text("Nessuna differenza tra v1 e bozza.")
    draft(project, "handler.py").write_text("def handler(event, context):\n    return 'altrove'\n")
    console.click("#publish")
    expect(console.locator("#versions tr")).to_have_count(3)
    expect(handler.locator(".added .line")).to_have_text("    return 'altrove'")


def test_after_publishing_the_new_version_is_compared(console, project):
    """The first choice is the latest version, whichever it is now; one of the user stays."""
    for text in ("uno", "due"):
        draft(project, "handler.py").write_text(f"def handler(event, context): return '{text}'\n")
        publish(project, "alfa")
    console.reload()
    section(console, "Versioni")
    left = console.locator("#diff-from")
    expect(left).to_have_value("2")
    draft(project, "handler.py").write_text("def handler(event, context): return 'tre'\n")
    console.click("#publish")
    expect(left).to_have_value("3")
    left.select_option("1")
    draft(project, "handler.py").write_text("def handler(event, context): return 'quattro'\n")
    console.click("#publish")
    expect(console.locator("#versions tr")).to_have_count(4)
    expect(left).to_have_value("1")


def test_publishing_what_has_not_changed_makes_no_version(console, project):
    console.click("#publish")
    toast = console.locator("#toast")
    expect(toast).to_contain_text("creata la versione 1")
    console.click("#publish")
    expect(toast).to_have_text("«alfa»: nulla è cambiato rispetto alla versione 1. Non ne è stata creata un'altra.")
    expect(toast).to_have_class("note")
    assert [v.name for v in (project / "functions/alfa/versions").iterdir() if v.is_dir()] == ["1"]


def test_the_open_files_are_found_again(console, project, make):
    make("beta")
    for name in ("a.txt", "b.txt"):
        draft(project, name).write_text(name)
    console.reload()
    console.wait_for_selector(".view-line")
    tabs = console.locator("#files [role=tab]")
    for name in ("a.txt", "b.txt"):
        open_files(console)
        console.click(f"#files-list .name >> text={name}")
    expect(tabs).to_have_text(["function.yaml", "handler.py", "requirements.txt", "a.txt", "b.txt"])
    console.click("#files >> text=a.txt")

    def found(*names, front):
        expect(tabs).to_have_text(["function.yaml", "handler.py", "requirements.txt", *names])
        expect(console.locator("#files [aria-selected=true]")).to_have_text(front)

    console.click("#functions >> text=beta")
    found(front="handler.py")
    console.click("#functions >> text=alfa")
    found("a.txt", "b.txt", front="a.txt")
    console.reload()
    found("a.txt", "b.txt", front="a.txt")
    console.click("#functions >> text=beta")
    expect(console.locator("#title")).to_have_text("beta")
    draft(project, "a.txt").unlink()
    console.click("#functions >> text=alfa")
    found("b.txt", front="handler.py")


def test_a_test_without_a_name_gets_one(console, project):
    section(console, "Test")
    console.select_option("#test-method", "POST")
    for body, name in (("uno", "POST 1"), ("due", "POST 2")):
        console.fill("#test-body", body)
        console.click("#save")
        expect(console.locator("#toast")).to_have_text(f"Bozza e test «{name}» salvati")
        expect(console.locator("#test-name")).to_have_value(name)
        expect_marks(console)
        assert saved_test(project, name)["body"] == body
        console.select_option("#test-choice", "")
    assert saved_test(project, "POST 1")["body"] == "uno"


def test_bringing_a_version_into_the_draft_compares_once(console, project):
    publish(project, "alfa")
    draft(project, "handler.py").write_text("def handler(event, context): return 'due'\n")
    console.reload()
    section(console, "Versioni")
    expect(console.locator("#diff")).to_contain_text("due")
    console.sent.clear()
    console.click("#versions .load")
    expect(console.locator("#diff")).to_contain_text("Nessuna differenza")
    expect(console.locator("#stashes tr")).to_have_count(1)
    assert len([request for request in console.sent if "/diff/" in request.url]) == 1


def test_versions_published_elsewhere_arrive_in_the_list(console, project):
    publish(project, "alfa")
    console.reload()
    section(console, "Versioni")
    expect(console.locator("#versions tr")).to_have_count(1)
    publish(project, "alfa")
    console.evaluate("dispatchEvent(new Event('focus'))")
    expect(console.locator("#versions tr")).to_have_count(2)
    expect(console.locator("#diff-from")).to_have_value("2")


def test_versions_are_compared_once(console, project):
    publish(project, "alfa")
    console.reload()
    section(console, "Versioni")
    expect(console.locator("#diff")).to_contain_text("Nessuna differenza")
    console.sent.clear()
    with console.expect_response("**/functions/alfa"):
        console.click("#functions >> text=alfa")
    section(console, "Codice")
    expect(console.locator("#tab-code")).to_be_visible()
    assert len([request for request in console.sent if "/diff/" in request.url]) == 1


def test_changing_test_asks_as_everywhere(console, project):
    section(console, "Test")
    for name in ("uno", "due"):
        console.fill("#test-name", name)
        console.click("#save")
        expect(console.locator("#toast")).to_contain_text(f"«{name}»")
        console.select_option("#test-choice", "")
    console.select_option("#test-choice", "due")
    console.fill("#test-params", "a=1")
    console.select_option("#test-choice", "uno")
    expect(console.locator("#dialog-content")).to_have_text("«due» ha modifiche non salvate.")
    console.click("#dialog-buttons >> text=Annulla")
    expect(console.locator("#test-choice")).to_have_value("due")
    console.select_option("#test-choice", "uno")
    console.click("#dialog-buttons >> text=Salva")
    expect(console.locator("#test-name")).to_have_value("uno")
    assert json.loads((project / "functions/alfa/tests/due.json").read_text())["params"] == [["a", "1"]]


@pytest.mark.parametrize("what", ["file", "settings"])
def test_opening_versions_writes_nothing(console, project, what):
    publish(project, "alfa"), publish(project, "alfa")
    console.reload()
    console.wait_for_selector(".view-line")
    notice, box = console.locator("#diff-unsaved"), console.locator("#diff")

    def change(text):
        if what == "file":
            section(console, "Codice")
            console.click("#editor .view-lines")
            console.keyboard.press("ControlOrMeta+a")
            console.keyboard.insert_text(text)
        else:
            section(console, "Impostazioni")
            console.fill("#timeout", text)

    change("11")
    console.sent.clear()
    section(console, "Versioni")
    expect(notice).to_have_text("Ci sono modifiche non salvate.Salva e confronta")
    console.click("#versions tr:has-text('v1') .square")
    expect(console.locator("#diff-from")).to_have_value("1")
    expect(notice).to_be_visible()
    console.select_option("#diff-to", "2")  # the draft does not matter here
    expect(box).to_have_text("Nessuna differenza tra v1 e v2.")
    expect(notice).to_have_count(0)
    console.select_option("#diff-to", "draft")
    expect(notice).to_be_visible()
    console.emulate_media(color_scheme="dark")  # draws the comparison again: there is none
    assert [r.url for r in console.sent if r.method != "GET"] == []
    assert not any(r.url.endswith("draft") for r in console.sent)

    notice.locator("button").focus()
    console.keyboard.press("Enter")
    expect(box.locator(".added .line")).to_contain_text(["11"])
    expect(notice).to_have_count(0)
    expect(box).to_be_focused()  # the button is gone
    assert "11" in draft(project, "handler.py" if what == "file" else "function.yaml").read_text()

    change("12")  # saving in any other way compares too
    section(console, "Versioni")
    expect(notice).to_be_visible()
    console.keyboard.press("ControlOrMeta+s")
    expect(box.locator(".added .line")).to_contain_text(["12"])


def test_version_into_draft_and_draft_set_aside(console, project, make):
    publish(project, "alfa")
    make("alfa", "def handler(event, context):\n    return 'due'\n", "timeout: 7\n")
    (project / "functions/alfa/draft/extra.txt").write_text("in più")
    console.reload()
    console.wait_for_selector(".view-line")
    section(console, "Versioni")
    expect(console.locator("#stash-title")).to_be_hidden()
    console.click("#versions .load")
    expect(console.locator("#toast")).to_contain_text("Quella di prima è in «Da parte»")
    expect(console.locator("#stashes td").first).to_have_text("bozza prima della v1")
    expect(console.locator("#latest")).to_have_text("ultima versione v1")
    section(console, "Impostazioni")
    expect(console.locator("#timeout")).to_have_value("30")
    section(console, "Codice")
    expect(console.locator("#editor .view-lines")).to_contain_text("ciao")
    expect(console.locator("#files")).not_to_contain_text("extra.txt")

    # unsaved work is saved first, so that it is kept aside too
    console.click("#editor .view-lines")
    console.keyboard.press("ControlOrMeta+a")
    console.keyboard.insert_text("handler = lambda event, context: 'tre'")
    section(console, "Versioni")
    console.click("#stashes .load")
    console.click("#dialog-buttons >> text=Salva")
    expect(console.locator("#stashes td").first).to_have_text("bozza senza nome")
    assert "'due'" in draft(project, "handler.py").read_text() and draft(project, "extra.txt").read_text() == "in più"

    console.click("#stashes .square")
    expect(console.locator("#diff details", has_text="handler.py").locator(".removed .line").first).to_contain_text("'tre'")
    console.click("#stash")
    console.fill("#dialog-content input", "la mia prova")
    console.click("#dialog-buttons .primary")
    expect(console.locator("#stashes tr")).to_have_count(2)
    expect(console.locator("#stashes td").first).to_have_text("la mia prova")
    console.click("#stashes >> text=Elimina >> nth=1")
    console.click("#dialog-buttons .primary")
    expect(console.locator("#stashes tr")).to_have_count(1)
    expect(console.locator("#diff-from")).to_have_value("1")  # what it was showing is gone
    expect(console.locator("#diff details", has_text="handler.py").locator(".removed .line")).to_have_text("    return 'ciao'")


# ---------- projects ----------


def new_project(page, name):
    page.click("#new-project")
    page.fill("#dialog-content input", name)
    page.click("#dialog-buttons .primary")


def test_projects_are_separate(console, data):
    new_project(console, "altro")
    expect(console.locator("#project-choice")).to_have_value("altro")
    expect(console.locator("#project-page")).to_be_visible()
    expect(console.locator("#project-title")).to_have_text("altro")
    expect(console.locator("#functions li")).to_have_count(0)
    console.click("#new-function")
    console.fill("#dialog-content input", "alfa")  # the same name of the other project
    console.click("#dialog-buttons .primary")
    expect(console.locator("#title")).to_have_text("alfa")
    expect(console).to_have_url(re.compile("#/altro/functions/alfa/code$"))
    assert (data / "projects/altro/functions/alfa/draft").is_dir()
    console.select_option("#project-choice", "p")
    expect(console.locator("#project-title")).to_have_text("p")
    console.click("#functions >> text=alfa")
    expect(console.locator("#editor .view-lines")).to_contain_text("ciao")
    console.reload()
    expect(console.locator("#project-choice")).to_have_value("p")
    expect(console.locator("#title")).to_have_text("alfa")


@pytest.mark.parametrize("button, taken, error", [
    ("#new-project", "p", "il progetto «p» esiste già"), ("#new-function", "alfa", "la funzione «alfa» esiste già"),
    ("#new-chain", "festa", "la catena «festa» esiste già"), ("#new-variables", "prod", "le variabili «prod» esistono già"),
    ("#duplicate", "alfa", "la funzione «alfa» esiste già"), ("#save-template", "json", "esiste già un modello chiamato «json»"),
])  # fmt: skip
def test_a_refused_name_keeps_the_dialog(console, project, write_chain, button, taken, error):
    write_chain("festa", "alfa")
    create_variables(project, "prod")
    more(console, button) if button in MORE else console.click(button)
    field, problem = console.locator("#dialog-content input").first, console.locator("#dialog-error")
    field.fill(taken)
    console.keyboard.press("Enter")
    expect(problem).to_have_text(error)
    expect(field).to_be_focused()
    expect(field).to_have_value(taken)
    expect(field).to_have_attribute("aria-invalid", "true")
    expect(field).to_have_attribute("aria-describedby", "dialog-error")
    expect(console.locator("#toast")).to_be_empty()
    field.fill(f"{taken}-2")
    expect(problem).to_have_count(0)
    expect(field).not_to_have_attribute("aria-invalid", "true")
    console.keyboard.press("Enter")
    expect(console.locator("#dialog")).to_be_hidden()


def test_a_dialog_keeps_the_choices_when_the_service_is_gone(console, project):
    console.route("**/projects/p/functions", lambda route: route.abort() if route.request.method == "POST" else route.fallback())
    console.click("#new-function")
    console.fill("#dialog-content input", "posta")
    console.select_option("#dialog-content select", "email")
    console.click("#dialog-buttons .primary")
    expect(console.locator("#dialog-error")).to_have_text("Il servizio non risponde")
    expect(console.locator("#dialog-content select")).to_have_value("email")
    console.unroute("**/projects/p/functions")
    console.click("#dialog-buttons .primary")
    expect(console.locator("#title")).to_have_text("posta")
    assert (project / "functions/posta/draft/handler.py").read_text() == translate((TEMPLATES / "email/handler.py").read_text())


def test_new_file_refused_or_already_there(console):
    def ask_for(path):
        open_files(console)
        window(console, "Nuovo file")
        console.fill("#dialog-content input", path)
        console.click("#dialog-buttons .primary")

    ask_for("../fuori.py")
    expect(console.locator("#dialog-error")).not_to_be_empty()
    expect(console.locator("#dialog-content input")).to_have_value("../fuori.py")
    console.click("#dialog-buttons >> text=Annulla")
    console.click("#close-files")
    ask_for("function.yaml")  # nothing is lost: it opens
    expect(console.locator("#dialog")).to_be_hidden()
    expect(console.locator("#files [aria-selected=true]")).to_have_text("function.yaml")


def test_forgotten_project_does_not_block_the_console(console):
    console.evaluate("localStorage.setItem('litefunc-project', 'gone')")
    console.goto(f"{console.base}/console#/gone/functions/x/code")
    console.reload()
    expect(console.locator("#project-choice")).to_have_value("p")
    expect(console.locator("#home-page")).to_be_visible()


def test_unsaved_work_stops_the_change_of_project(console, data, project):
    (data / "projects/altro").mkdir()
    console.reload()
    console.wait_for_selector(".view-line")
    console.click("#editor .view-lines")
    console.keyboard.insert_text("mia")
    for start in (lambda: console.select_option("#project-choice", "altro"), lambda: console.click("#new-project")):
        start()
        expect(console.locator("#dialog-title")).to_have_text("Modifiche non salvate")
        console.click("#dialog-buttons >> text=Annulla")
        expect(console.locator("#project-choice")).to_have_value("p")
        expect(console.locator("#editor .view-lines")).to_contain_text("mia")
    console.select_option("#project-choice", "altro")
    console.click("#dialog-buttons >> text=Salva")
    expect(console.locator("#project-title")).to_have_text("altro")
    assert "mia" in draft(project, "handler.py").read_text()


def test_result_stays_with_its_project(console, data, make, project):
    """The same function, in another project, must not show the result of this one."""
    shutil.copytree(project, data / "projects/altro")
    make("alfa", "import time\ndef handler(event, context):\n    time.sleep(1.5)\n    return 1 / 0\n")
    console.reload()
    console.wait_for_selector(".view-line")
    console.click("#run")
    expect(console.locator("#outcome")).to_have_text("In corso…")
    console.select_option("#project-choice", "altro")
    console.click("#functions >> text=alfa")
    expect(console.locator("#run")).to_be_enabled()
    expect(console.locator("#toast")).to_contain_text("«alfa»: Errore 500")
    expect(console.locator("#outcome")).to_have_text("")


def test_project_is_deleted_only_without_deployments(console, data, project, deploy):
    publish(project, "alfa")
    deploy()
    console.click("#open-project")
    console.click("#delete-project")
    expect(console.locator("#dialog-title")).to_have_text("Il progetto «p» non si può eliminare")
    expect(console.locator("#dialog-content")).to_have_text("Ha ancora dei deployment: d. Elimina prima quelli.")
    expect(console.locator("#dialog-content input")).to_have_count(0)
    expect(console.locator("#dialog-buttons button")).to_have_text(["Annulla"])
    console.click("#dialog-buttons button")
    delete_deployment(data, "d")
    write_name(console, "#delete-project", "p")
    expect(console.locator("#home-start")).to_be_visible()  # the steps are in the page even when it is hidden
    expect(console.locator("#home-new-project")).to_be_hidden()
    assert not project.exists()
    for button in ("#new-function", "#new-chain", "#upload", "#open-project", "#new-deployment"):
        expect(console.locator(button)).to_be_disabled()
    expect(console.locator("#sidebar a:not([href])")).to_have_count(2)  # these are links that lead nowhere
    console.click("#open-dashboard")  # it is not about one project
    expect(console.locator("#stats-functions")).to_have_text("Nessuna chiamata in questo periodo.")
    console.click("#open-home")
    console.click("#first-project")
    console.fill("#dialog-content input", "nuovo")
    console.click("#dialog-buttons .primary")
    expect(console.locator("#project-title")).to_have_text("nuovo")
    for button in ("#new-function", "#open-project", "#new-deployment"):
        expect(console.locator(button)).to_be_enabled()


def test_function_with_the_name_of_a_section(console):
    console.click("#new-function")
    console.fill("#dialog-content input", "chains")
    console.click("#dialog-buttons .primary")
    expect(console.locator("#publish")).to_be_visible()
    expect(console).to_have_url(re.compile("#/p/functions/chains/code$"))
    console.reload()
    expect(console.locator("#title")).to_have_text("chains")
    expect(console.locator("#publish")).to_be_visible()


# ---------- variables, and their groups ----------


def variables_js(page, code, args):
    """Runs a function of variables.js: `m` is the module, `a` the arguments."""
    return page.evaluate(f"async (a) => {{ const m = await import('/console/variables.js'); return {code} }}", args)


HARD_VALUES = ["", "x", "a=b", "=", "#no", "due parole", " bordo ", "\t", '"', '""', "'a'", '"a"', "\"a'", '" ', "è 漢字 🙂", "$HOME", "a\\nb", "x #y", "x\t#y", " #", "a#b", '"a" #b', "'a' #b", '"a #b', '"a']
HARD_TEXTS = [
    "", "\n", "A=1", "A=1\n", "A=1\r\nB=2\r\n", "A=1\r\n# x\nB=2", "\n\n  A = 1  \n\n#c\nB='x y'\n", "A=1\nA=2\n", 'A="\n', "A=\"'x'\"",
    "# uno\n# due\nA=1", "# lontana\n\nA=1", "# VALUTA=USD\nVALUTA=EUR", "# sopra\n# X=1\n# sotto\nA=1", "#\n# ---\nA=1", "\ufeffA=1",
    "A=1\u2028B=2\x85C=3\x0bD=4\x1cE=5", "\x1f A\xa0=\u30001\x1f", "export A=1", "A=1\nrotta\nB=2", "=1", "\ufeff# x\nA=1",
    "A=1 # x", "A='1' # x\nB=\"2 # y\"", "A= # x", "A=#x", "A=1 #", "A=1 # B=2\n# y\nC=3 # z",
]  # fmt: skip


def test_rows_are_what_the_functions_receive(console):
    chance = random.Random(1)
    pieces = ["A", "B", "=", "=", "#", " ", '"', "'", "\n", "\n", "\r\n", "\t", "x", "è", "\u2028", "\x85", "\x1f", "\ufeff", "[secret]"]
    texts = HARD_TEXTS + ["".join(chance.choices(pieces, k=chance.randrange(30))) for _ in range(3000)]
    found = variables_js(console, "a.map((text) => { const r = m.readText(text); return [r, m.writeText(text, r.rows.map((row, origin) => ({ ...row, origin })))] })", texts)
    for text, (read, written) in zip(texts, found, strict=True):
        try:
            expected = parse_variables(text)
        except ValueError as e:
            assert str(e) == t("variables.line", line=read["wrong"]), repr(text)
            continue
        assert read["wrong"] is None and {r["name"]: r["value"] for r in read["rows"]} == expected, repr(text)
        assert written == text  # nothing touched, nothing changed


def test_a_changed_row_changes_only_its_line(console):
    text = "# intestazione\r\n\r\n# Chiave\r\n# del fornitore\r\nA = 'uno'\r\n#B=vecchio\r\nB=due\r\n\r\nC=tre"
    cases = [[{"value": value}] for value in HARD_VALUES]
    found = variables_js(console, """a[1].map(([change]) => {
        const rows = m.readText(a[0]).rows.map((row, origin) => ({ ...row, origin }));
        Object.assign(rows[1], change);
        return m.writeText(a[0], rows);
    })""", [text, cases])
    for [change], written in zip(cases, found, strict=True):
        assert parse_variables(written) == {"A": "uno", "B": change["value"], "C": "tre"}
        lines, before = written.split("\r\n"), text.split("\r\n")
        assert lines[:6] + lines[7:] == before[:6] + before[7:]


def test_the_description_is_the_comment_after_the_value(console):
    text = '# Archivio\nA=1 # nota di A\nB="x # y" # nota di B\n# da sola\nC=abc#def\nD= # da riempire\nE=1 # prima era E=2\nF=1 #\n'
    read = variables_js(console, "m.readText(a)", text)
    assert [(r["name"], r["value"], r["description"]) for r in read["rows"]] == [
        ("A", "1", "nota di A"), ("B", "x # y", "nota di B"), ("C", "abc#def", ""), ("D", "", "da riempire"), ("E", "1", ""), ("F", "1", ""),
    ]  # fmt: skip
    assert read["comments"] == 3  # those on their own, and the one that can be a variable switched off

    def write(name, **change):
        return variables_js(console, """m.writeText(a[0], m.readText(a[0]).rows.map((row, origin) => ({ ...row, origin, ...(row.name === a[1] ? a[2] : {}) })))""", [text, name, change])

    assert write("A", value="2") == text.replace("A=1", "A=2")
    assert write("A", description=" # Nuova\u2028\nA=2 ") == text.replace("nota di A", "Nuova  A=2")  # always one line
    assert write("A", deleted=True) == text.replace("A=1 # nota di A\n", "")  # what is above can be the title of more variables
    assert write("B", description="") == text.replace(" # nota di B", "")
    assert write("C", description="tre") == text.replace("abc#def", "abc#def # tre")
    assert write("D", description="vuota") == text.replace("D= # da riempire", 'D="" # vuota')  # Docker Compose would read "# vuota"
    assert write("E", description="nuova") == text.replace("E=1 # prima era E=2", "# prima era E=2\nE=1 # nuova")
    assert write("F", description="sei") == text.replace("F=1 #", "F=1 # sei")
    for value in HARD_VALUES:  # no comment ever becomes part of the value, or gets lost
        for name, comment in (("A", " # nota di A\n"), ("E", " # prima era E=2\n")):
            written = write(name, value=value)
            assert parse_variables(written) == parse_variables(text) | {name: value} and comment in written


def test_the_mark_of_a_secret_is_in_its_comment(console):
    text = "A=1 # [secret] nota\nB=2 #[Secret]\nC=3 # nota [secret]\nD=4 # [secret] prima D=5\nE=5\n"
    read = variables_js(console, "m.readText(a)", text)
    assert [(r["name"], r["value"], r["secret"], r["description"]) for r in read["rows"]] == [
        ("A", "1", True, "nota"), ("B", "2", True, ""), ("C", "3", False, "nota [secret]"), ("D", "4", True, ""), ("E", "5", False, ""),
    ]  # fmt: skip

    def write(name, /, **change):
        return variables_js(console, """m.writeText(a[0], m.readText(a[0]).rows.map((row, origin) => ({ ...row, origin, ...(row.name === a[1] ? a[2] : {}) })))""", [text, name, change])

    assert write("A", value="9") == text.replace("A=1", "A=9")
    assert write("A", name="Z") == text.replace("A=1", "Z=1")
    assert write("A", description="altra") == text.replace("# [secret] nota\nB", "# [secret] altra\nB")
    assert write("A", description="") == text.replace("# [secret] nota\nB", "# [secret]\nB")
    assert write("A", secret=False) == text.replace("# [secret] nota\nB", "# nota\nB")
    assert write("B", secret=False) == text.replace(" #[Secret]", "")
    assert write("D", value="9") == text.replace("D=4", "D=9")
    assert write("D", secret=False) == text.replace("D=4 # [secret] prima", "D=4 # prima")
    assert write("E", secret=True) == text.replace("E=5", "E=5 # [secret]")
    assert write("E", secret=True, value="") == text.replace("E=5", 'E="" # [secret]')
    new = [{"origin": None, "name": "N", "value": "1", "description": "due", "secret": True}]
    assert variables_js(console, "m.writeText('', a)", new) == "N=1 # [secret] due\n"
    marked = variables_js(console, "a.map(m.hasSecrets)", [text, "#A=1 # [secret]", "rotta\nA=1 # [secret]", "A=1 # nota", "A=[secret]", ""])
    assert marked == [True, True, True, False, False, False]


def test_a_mark_is_never_overlooked(console):
    text = "A=abc #123 # [secret]\nB=1 # nota # [secret]\nC=1 # [secret] [secret] x\nD=nuova # [secret] D=vecchia\n"
    read = variables_js(console, "m.readText(a)", text)
    assert [(r["secret"], r["description"]) for r in read["rows"]] == [(True, "123"), (True, "nota"), (True, "x"), (True, "")]
    write = lambda change: variables_js(console, "m.writeText(a[0], m.readText(a[0]).rows.map((row, origin) => ({ ...row, origin, ...a[1] })))", [text, change])  # noqa: E731
    assert write({"secret": False}) == "A=abc #123\nB=1 # nota\nC=1 # x\nD=nuova # D=vecchia\n"
    assert write({"description": "y"}).endswith("C=1 # [secret] y\n# [secret] D=vecchia\nD=nuova # [secret] y\n")  # the earlier password too


def test_marking_keeps_the_warning_of_a_cut_value(console):
    text = "A=1 #[secret]\nB=ab #cd\nC=ab # [secret] #cd\nD=abc #123 # [secret]\nE=1 # [secret] nota\n"
    assert [r["name"] for r in variables_js(console, "m.readText(a)", text)["rows"] if r["cut"]] == ["B", "C", "D"]
    written = variables_js(console, "m.writeText(a, m.readText(a).rows.map((row, origin) => ({ ...row, origin, secret: !row.secret })))", text)
    assert written == "A=1\nB=ab # [secret] #cd\nC=ab #cd\nD=abc #123\nE=1 # nota\n"


def test_the_mark_never_changes_what_the_functions_receive(console):
    chance = random.Random(2)
    pieces = ["A", "B", "=", "=", "#", " ", " # ", '"', "'", "\n", "\t", "x", "[secret]", " # [secret]"]
    texts = HARD_TEXTS + ["".join(chance.choices(pieces, k=chance.randrange(30))) for _ in range(3000)]
    toggle = """a.map((text) => { const { rows, wrong } = m.readText(text); if (wrong) return null;
        const written = m.writeText(text, rows.map((row, origin) => ({ ...row, origin, secret: !row.secret })));
        return [written, m.readText(written).rows.every((row, i) => row.secret !== rows[i].secret)] })"""
    found = [(text, *result) for text, result in zip(texts, variables_js(console, toggle, texts), strict=True) if result]
    assert len(found) > 500
    for text, written, toggled in found:
        assert toggled and parse_variables(written) == parse_variables(text), repr(text)


def test_new_variables_go_at_the_end(console):
    new = [{"origin": None, "name": "B", "value": " x", "description": "due"}, {"origin": None, "name": "C", "value": "3", "description": ""}]
    write = lambda text: variables_js(console, "m.writeText(a[0], [...m.readText(a[0]).rows.map((row, origin) => ({ ...row, origin })), ...a[1]])", [text, new])  # noqa: E731
    added = 'B=" x" # due\nC=3\n'
    assert write("") == added
    assert write("A=1") == "A=1\n" + added
    assert write("A=1\n# coda") == "A=1\n# coda\n" + added
    assert write("A=1\r\n") == "A=1\r\n" + added.replace("\n", "\r\n")


def test_wrong_rows(console):
    row = lambda name, value="1", description="", **more: {"origin": None, "name": name, "value": value, "description": description, **more}  # noqa: E731
    rows = [row("A"), row(""), row("", ""), row("A"), row("a=b"), row("#a"), row(" a"), row("B", "x\u2028y"), row("C", "1", "d=1"), row("D", deleted=True), row("D"), row("E", "a\" #b' #c")]
    keys = [{k: v for k, v in e.items() if v} for e in variables_js(console, "m.rowErrors(a)", rows)]
    assert keys == [
        {}, {"name": "variables.name_missing"}, {}, {"name": "variables.name_repeated"}, {"name": "variables.name_equals"}, {"name": "variables.name_hash"},
        {"name": "variables.name_spaces"}, {"value": "variables.one_line"}, {"description": "variables.description_equals"}, {}, {}, {"value": "variables.value_quotes"},
    ]  # fmt: skip


def new_variables(page, name):
    page.click("#new-variables")
    page.fill("#dialog-content input", name)
    page.click("#dialog-buttons .primary")
    expect(page.locator("#variables-title")).to_have_text(name)


def variables_tab(page, name):
    page.click(f"#variables-tabs >> text={name}")


@pytest.fixture
def deployed(console, data, project):
    """Puts alfa in the active deployment "negozio", with the variables "prod" (KEY=uno)."""
    publish(project, "alfa")
    create_variables(project, "prod")
    variables_file(project, "prod").write_text("KEY=uno")
    create_deployment(data, "p", "negozio", {"functions": {"alfa": "1"}, "chains": {}, "variables": "prod"})
    activate(data, "negozio", "1")
    console.reload()
    console.wait_for_selector(".view-line")


def test_saving_variables_in_use_warns(console, deployed, project):
    console.click("#variables >> text=prod")
    expect(console.locator("#variables-deployments li")).to_have_text(["negozio v1 (attiva)"])
    variables_tab(console, "Testo")
    console.fill("#variables-text", "KEY=due\nALTRO=x")
    console.click("#save-variables")
    expect(console.locator("#dialog-content")).to_contain_text("negozio")
    expect(console.locator("#dialog-content")).to_contain_text("KEY")
    expect(console.locator("#dialog-content")).to_contain_text("ALTRO")
    expect(console.locator("#dialog-content")).to_contain_text("Vale dalla prossima chiamata.")
    expect(console.locator("#dialog-content")).not_to_contain_text("due")
    console.click("#dialog-buttons >> text=Annulla")
    assert (project / "variables/prod.env").read_text() == "KEY=uno"
    console.click("#save-variables")
    console.click("#dialog-buttons .primary")
    expect(console.locator("#toast")).to_contain_text("salvat")
    assert (project / "variables/prod.env").read_text() == "KEY=due\nALTRO=x"

    console.fill("#variables-text", "# solo un commento\nKEY=due\nALTRO=x")  # nothing changes for who uses it
    console.click("#save-variables")
    expect(console.locator("#dialog")).to_be_hidden()
    expect(console.locator("#toast")).to_contain_text("salvat")

    console.click("#delete-variables")
    console.click("#dialog-buttons .primary")
    expect(console.locator("#toast")).to_contain_text("negozio v1")
    assert (project / "variables/prod.env").exists()


@pytest.mark.parametrize("strict", [False, True])
def test_removing_a_variable_that_a_function_needs(console, deployed, data, project, make, strict):
    make("alfa", yaml=f"variables: {{ names: [KEY], strict: {str(strict).lower()} }}")
    create_version(data, "negozio", {"functions": {"alfa": publish(project, "alfa")}, "chains": {}, "variables": "prod"})
    activate(data, "negozio", "2")
    console.click("#variables >> text=prod")
    console.click("#variables-rows .delete-row")
    console.click("#save-variables")
    expect(console.locator("#dialog-content .warnings")).to_contain_text("«alfa», online nel deployment «negozio»: KEY")
    expect(console.locator("#dialog-title")).to_have_text("«prod» non si può salvare" if strict else "Salvare «prod»?")
    expect(console.locator("#dialog-buttons button")).to_have_text(["Annulla"] if strict else ["Annulla", "Salva"])
    console.locator("#dialog-buttons button").last.click()
    expect(console.locator("#dialog")).to_be_hidden()
    if strict:
        assert variables_file(project, "prod").read_text() == "KEY=uno"
        expect(console.locator("#variables-rows .restore-row")).to_be_visible()  # the edit stays, to be put right
    else:
        expect(console.locator("#toast")).to_contain_text("salvat")
        assert variables_file(project, "prod").read_text() == ""


@pytest.fixture
def both(console, project):
    """The group "both", open: "common" and then "live", which wins. There are also the variables "extra"."""
    for name, text in (("common", "HOST=uno\nLANG=it"), ("live", "HOST=due # [secret]\nUSER="), ("extra", "LANG=en")):
        create_variables(project, name)
        variables_file(project, name).write_text(text)
    create_group(project, "both", ["common", "live"])
    console.reload()
    console.wait_for_selector(".view-line")
    console.click("#variables >> text=both")
    expect(console.locator("#group-title")).to_have_text("both")
    return console


def order_of(page):
    return page.locator("#group-order .chip")


def result_of(page):
    return page.locator("#group-rows tr")


def test_a_group_shows_where_each_value_comes_from(both):
    expect(both.locator("#variables li")).to_have_text(["both", "common", "extra", "live"])
    expect(both.locator("#variables [aria-label='Gruppo di variabili']")).to_have_count(1)
    expect(both).to_have_url(re.compile("#/p/variables/both$"))
    dots = "•" * 8
    expect(result_of(both)).to_have_text([f"HOST{dots}livecommon uno", "LANGitcommon", "USERvuotolive"])
    both.click("#show-values")
    expect(result_of(both).first).to_have_text("HOSTduelivecommon uno")
    both.focus(".up >> nth=1")
    both.keyboard.press("Enter")
    expect(order_of(both)).to_have_text(["live", "common"])
    expect(result_of(both).first).to_have_text("HOSTunocommonlive due")
    expect(both.locator("#group-order li:first-child .down")).to_be_focused()  # the other one is off
    both.click("#show-values")
    expect(result_of(both).first).to_have_text(f"HOSTunocommonlive {dots}")  # also what is covered
    both.click("#group-order >> text=live")
    expect(both.locator("#dialog-content")).to_contain_text("«both»")
    both.click("#dialog-buttons >> text=Scarta")
    expect(both.locator("#variables-title")).to_have_text("live")


def test_changing_a_group(both, project):
    both.select_option("#group-choice", "extra")
    both.click("#add-to-group")
    expect(order_of(both)).to_have_text(["common", "live", "extra"])
    expect(both.locator("#group-more")).to_be_hidden()  # there are no others
    expect(result_of(both).nth(1)).to_have_text("LANGenextracommon it")
    both.click("#group-order li:first-child .remove")
    expect(both.locator("#group-order li:first-child .remove")).to_be_focused()
    assert members(project, "both") == ["common", "live"]
    both.keyboard.press("ControlOrMeta+s")
    expect(both.locator("#toast")).to_have_text("«both» salvato")
    assert members(project, "both") == ["live", "extra"]

    (project / "variables/both.yaml").write_text("variables: [common]")
    both.click("#group-order li:first-child .remove")
    both.click("#save-group")
    expect(both.locator("#dialog-title")).to_be_visible()
    both.click("#dialog-buttons [value=disk]")
    expect(order_of(both)).to_have_text(["common"])
    both.click(".remove")
    both.click("#save-group")
    expect(both.locator("#toast")).to_contain_text("non può essere vuoto")
    assert members(project, "both") == ["common"]


def test_a_double_click_acts_once(both, project):
    create_variables(project, "constructor")
    both.reload()
    expect(both.locator("#group-choice option")).to_have_text(["constructor", "extra"])
    both.select_option("#group-choice", "constructor")
    both.dblclick("#add-to-group")
    expect(order_of(both)).to_have_text(["common", "live", "constructor"])
    both.dblclick("#group-order li:first-child .remove")
    expect(order_of(both)).to_have_text(["live", "constructor"])


def test_an_empty_value_that_covers_another_is_seen(both, project):
    """Also if it is sensitive, as in the page of its variables."""
    variables_file(project, "live").write_text("HOST= # [secret]")
    both.reload()
    expect(result_of(both).first).to_have_text("HOSTvuotolivecommon uno")


def test_a_group_with_variables_that_cannot_be_read(both, project):
    variables_file(project, "live").write_text("solo un segreto")
    both.click("#variables >> text=common")
    both.click("#variables >> text=both")
    expect(both.locator("#group-order li").nth(1)).to_contain_text("riga 1")
    expect(both.locator("#group-result")).to_be_hidden()
    expect(both.locator("#group-page")).not_to_contain_text("segreto")
    both.click("#group-order li:last-child .remove")
    expect(result_of(both)).to_have_text(["HOSTunocommon", "LANGitcommon"])


def test_creating_and_deleting_a_group(console, project):
    expect(console.locator("#new-group")).to_be_disabled()  # there are no variables
    create_variables(project, "prod")
    console.reload()
    console.click("#new-group")
    console.fill("#dialog-content input", "prod")
    console.click("#dialog-buttons .primary")
    expect(console.locator("#dialog-error")).to_contain_text("esistono già")
    console.fill("#dialog-content input", "tutto")
    console.click("#dialog-buttons .primary")
    expect(console.locator("#group-title")).to_have_text("tutto")
    expect(order_of(console)).to_have_text(["prod"])
    console.click("#variables >> text=prod")
    console.click("#delete-variables")
    console.click("#dialog-buttons .primary")
    expect(console.locator("#toast")).to_contain_text("gruppi: tutto")
    console.click("#variables >> text=tutto")
    console.click("#delete-group")
    console.click("#dialog-buttons .primary")
    expect(console.locator("#variables li")).to_have_text(["prod"])
    assert not (project / "variables/tutto.yaml").exists()


def test_variables_used_through_a_group(both, data, project):
    publish(project, "alfa")
    create_deployment(data, "p", "negozio", {"functions": {"alfa": "1"}, "chains": {}, "variables": "both"})
    activate(data, "negozio", "1")
    both.click("#variables >> text=common")
    expect(both.locator("#variables-deployments li")).to_have_text(["negozio v1 (attiva) both"])
    field(both, 0, "value").fill("tre")
    field(both, 1, "value").fill("en")
    both.click("#save-variables")
    said = both.locator("#dialog-content")
    expect(said).to_contain_text("negozio (attraverso both)")
    expect(said).to_contain_text("Nel gruppo «both»:Cambiate: LANGHOST è sostituita da «live»: non cambia")
    both.click("#dialog-buttons .primary")
    expect(both.locator("#toast")).to_contain_text("salvat")
    both.click("#variables >> text=both")
    both.click("#group-order li:first-child .remove")
    both.click("#save-group")
    expect(said).to_contain_text("Questo gruppo è usato da deployment attivi: negozio.Eliminate: LANG")
    both.click("#dialog-buttons >> text=Annulla")
    assert members(project, "both") == ["common", "live"]
    both.click("#open-project")
    both.click("#dialog-buttons >> text=Scarta")
    expect(both.locator("#overview-variables tr").first).to_have_text(re.compile("^bothcommon → live3negozio"))


def test_a_trial_with_a_group(both, make):
    make("beta", "def handler(event, context): return context.env['LANG']")
    both.reload()
    both.click("#functions >> text=beta")
    both.select_option("#variables-choice", "both")
    both.click("#run")
    expect(both.locator("#outcome")).to_have_text(re.compile(r"^OK 200"))
    expect(both.locator("#result")).to_contain_text("it")


def test_unused_variables_are_saved_without_asking(console, project):
    new_variables(console, "test")
    expect(console.locator("#variables-count")).to_have_text("1")
    variables_tab(console, "Testo")
    console.fill("#variables-text", "senza-valore")
    console.click("#save-variables")
    expect(console.locator("#toast")).to_contain_text("riga 1")
    console.fill("#variables-text", "KEY=uno")
    console.keyboard.press("ControlOrMeta+s")
    expect(console.locator("#toast")).to_contain_text("salvat")
    expect(console.locator("#dialog")).to_be_hidden()
    assert (project / "variables/test.env").read_text() == "KEY=uno"
    console.reload()  # the address keeps it open
    expect(console.locator("#variables-title")).to_have_text("test")
    variables_tab(console, "Testo")
    expect(console.locator("#variables-text")).to_have_value("KEY=uno")
    console.click("#delete-variables")
    expect(console.locator("#dialog-title")).to_contain_text("«test»")
    console.click("#dialog-buttons .primary")
    expect(console.locator("#project-page")).to_be_visible()
    expect(console.locator("#variables li")).to_have_count(0)
    assert not (project / "variables/test.env").exists()


def test_variables_changed_outside_ask_which_to_keep(console, project):
    new_variables(console, "test")
    file = project / "variables/test.env"
    variables_tab(console, "Testo")
    file.write_text("A=disco")
    console.evaluate("window.dispatchEvent(new Event('focus'))")
    expect(console.locator("#variables-text")).to_have_value("A=disco")
    for choice, disk, kept in (("Usa quella su disco", "A=2", "A=2"), ("Tieni la mia", "A=3", "A=mia")):
        console.fill("#variables-text", "A=mia")
        file.write_text(disk)
        console.click("#save-variables")
        expect(console.locator("#dialog-title")).to_have_text("Quale copia tenere?")
        console.click(f"#dialog-buttons >> text={choice}")
        expect(console.locator("#toast")).to_contain_text("salvat")
        expect(console.locator("#variables-text")).to_have_value(kept)
        assert file.read_text() == kept
        console.reload()
        variables_tab(console, "Testo")
        expect(console.locator("#variables-text")).to_have_value(kept)


def test_unsaved_variables_are_protected(console, data, project):
    (data / "projects/altro").mkdir()
    create_variables(project, "uno")
    create_variables(project, "due")
    console.reload()
    console.wait_for_selector(".view-line")
    console.click("#editor .view-lines")
    console.keyboard.insert_text("mia")
    console.click("#variables >> text=uno")  # the function stays open behind, with its edits
    expect(console.locator("#variables-title")).to_have_text("uno")
    variables_tab(console, "Testo")
    console.fill("#variables-text", "A=1")
    console.click("#open-monitor")
    console.click("#variables >> text=uno")
    expect(console.locator("#variables-text")).to_have_value("A=1")
    console.click("#variables >> text=due")
    expect(console.locator("#dialog-content")).to_contain_text("«uno»")
    console.click("#dialog-buttons >> text=Annulla")
    expect(console.locator("#variables-title")).to_have_text("uno")

    console.click("#functions >> text=alfa")
    expect(console.locator("#editor .view-lines")).to_contain_text("mia")
    console.click("#save")
    expect(console.locator("#files .unsaved")).to_have_count(0)
    console.select_option("#project-choice", "altro")
    expect(console.locator("#dialog-content")).to_contain_text("«uno»")
    console.click("#dialog-buttons >> text=Salva")
    expect(console.locator("#project-title")).to_have_text("altro")
    expect(console.locator("#variables li")).to_have_count(0)
    assert (project / "variables/uno.env").read_text() == "A=1"


PROD = "API_KEY=segreto-1 # [secret] Chiave del fornitore\n# VALUTA=segreto-2\nVALUTA=EUR\nVUOTA= # [secret]\n"


@pytest.fixture
def prod(console, project):
    """The variables "prod", open. Returns their file."""
    create_variables(project, "prod")
    variables_file(project, "prod").write_text(PROD)
    console.reload()
    console.click("#variables >> text=prod")
    expect(console.locator("#variables-rows tr")).to_have_count(3)
    return variables_file(project, "prod")


def field(page, row, name):
    return page.locator("#variables-rows tr").nth(row).locator(f"[data-field={name}]")


def test_only_the_secrets_are_hidden(console, prod):
    assert "segreto" not in console.content() and console.input_value("#variables-text") == ""
    assert [field(console, i, "name").input_value() for i in range(3)] == ["API_KEY", "VALUTA", "VUOTA"]
    assert [field(console, i, "value").inner_text() for i in (0, 2)] == ["••••••••", "vuoto"]
    expect(field(console, 1, "value")).to_have_value("EUR")
    assert [console.locator("#variables-rows tr").nth(i).locator(".reveal").count() for i in range(3)] == [1, 0, 1]
    expect(field(console, 0, "description")).to_have_value("Chiave del fornitore")
    expect(console.locator("#variables-comments")).to_contain_text("1 commento")
    field(console, 0, "value").click()
    expect(field(console, 0, "value")).to_have_value("segreto-1")
    expect(field(console, 0, "value")).to_be_focused()
    console.click("#variables-rows .reveal >> nth=0")
    expect(field(console, 0, "value")).to_have_text("••••••••")


def test_marking_a_secret(console, prod):
    lock = lambda row: console.locator("#variables-rows tr").nth(row).locator(".secret-row")  # noqa: E731
    expect(lock(0)).to_have_attribute("aria-pressed", "true")
    expect(lock(1)).to_have_attribute("aria-pressed", "false")
    expect(lock(1)).to_have_attribute("aria-label", "Sensibile: VALUTA")
    field(console, 1, "value").fill("USD")
    lock(1).click()
    expect(field(console, 1, "value")).to_have_text("••••••••")
    expect(lock(1)).to_be_focused()
    assert "USD" not in console.locator("#variables-rows").inner_html()
    lock(0).click()
    expect(field(console, 0, "value")).to_have_value("segreto-1")
    console.click("#add-variable")
    lock(3).click()  # nothing to hide yet: it can still be written
    field(console, 3, "name").fill("NUOVA")
    field(console, 3, "value").fill("x")
    console.click("#save-variables")
    expect(console.locator("#toast")).to_contain_text("salvato")
    expect(field(console, 3, "value")).to_have_text("••••••••")
    assert prod.read_text() == (
        "API_KEY=segreto-1 # Chiave del fornitore\n# VALUTA=segreto-2\nVALUTA=USD # [secret]\nVUOTA= # [secret]\nNUOVA=x # [secret]\n"
    )


def test_marking_alone_does_not_warn(console, deployed, project):
    console.click("#variables >> text=prod")
    console.click("#variables-rows .secret-row")
    console.click("#save-variables")
    expect(console.locator("#toast")).to_contain_text("salvato")
    expect(console.locator("#dialog")).to_be_hidden()
    assert variables_file(project, "prod").read_text() == "KEY=uno # [secret]"


def test_only_what_changed_is_saved(console, prod):
    field(console, 0, "value").click()
    field(console, 1, "value").fill(" nuovo")
    console.click("#add-variable")
    expect(console.locator("#variables-rows tr >> nth=1")).to_contain_text("inizia o finisce con uno spazio")
    expect(field(console, 3, "name")).to_be_focused()
    field(console, 3, "name").fill("ALTRA")
    field(console, 3, "value").fill("x=1")
    field(console, 3, "description").fill("A che serve")
    console.click("#add-variable")  # left empty: ignored
    console.click("#save-variables")
    expect(console.locator("#toast")).to_contain_text("salvato")
    assert prod.read_text() == PROD.replace("VALUTA=EUR", 'VALUTA=" nuovo"') + "ALTRA=x=1 # A che serve\n"
    expect(console.locator("#variables-rows tr")).to_have_count(4)
    expect(field(console, 0, "value")).to_have_text("••••••••")
    expect(field(console, 1, "value")).to_have_value(" nuovo")


def test_wrong_rows_are_not_saved(console, prod, data):
    (data / "projects/altro").mkdir()
    console.reload()
    field(console, 1, "name").fill("API_KEY")
    console.click("#save-variables")
    expect(field(console, 1, "name")).to_be_focused()
    expect(field(console, 1, "name")).to_have_attribute("aria-invalid", "true")
    expect(console.locator("#variables-rows .error:visible")).to_have_text("«API_KEY» c'è già: tienine una sola")
    variables_tab(console, "Testo")  # a repeated name can be put right there too
    console.click("#show-text")
    expect(console.locator("#variables-text")).to_be_visible()
    variables_tab(console, "Elenco")
    expect(console.locator("#variables-rows .error:visible")).to_have_count(1)
    field(console, 1, "name").fill("a=b")
    variables_tab(console, "Testo")
    expect(console.locator("#variables-list")).to_be_visible()
    assert prod.read_text() == PROD

    console.click("#open-monitor")  # saving from another page brings back to what is wrong
    console.select_option("#project-choice", "altro")
    console.click("#dialog-buttons >> text=Salva")
    expect(field(console, 1, "name")).to_be_focused()


def test_deleted_row_is_restored_until_saved(console, prod):
    console.click("#variables-rows .delete-row >> nth=0")
    expect(console.locator("#variables-rows tr >> nth=0")).to_contain_text("sarà eliminata al salvataggio")
    console.click("#variables-rows .restore-row")
    expect(field(console, 0, "name")).to_have_value("API_KEY")
    console.click("#variables-rows .delete-row >> nth=0")
    console.click("#save-variables")
    expect(console.locator("#variables-rows tr")).to_have_count(2)
    assert prod.read_text() == PROD.removeprefix("API_KEY=segreto-1 # [secret] Chiave del fornitore\n")


def test_list_and_text_have_the_same_edits(console, prod):
    field(console, 2, "description").fill("Riempire")
    variables_tab(console, "Testo")
    console.click("#show-text")
    expect(console.locator("#variables-text")).to_have_value(PROD.replace("VUOTA= # [secret]", 'VUOTA="" # [secret] Riempire'))
    console.fill("#variables-text", PROD + "rotta-segreto")
    variables_tab(console, "Elenco")
    expect(console.locator("#toast")).to_have_text("riga 5: serve la forma NOME=valore")
    expect(console.locator("#variables-text")).to_be_visible()
    console.fill("#variables-text", PROD + "NUOVA=1")
    variables_tab(console, "Elenco")
    expect(field(console, 3, "name")).to_have_value("NUOVA")
    assert prod.read_text() == PROD


def test_saving_while_writing_a_value_keeps_the_place(console, prod):
    for row, before in ((1, "EUR"), (0, "segreto-1")):
        field(console, row, "value").click()
        console.keyboard.press("End")
        console.keyboard.type("xyz")
        with console.expect_response(lambda r: r.request.method == "PUT"):
            console.keyboard.press("ControlOrMeta+s")
        expect(console.locator("#save-variables")).to_be_enabled()
        console.keyboard.type("più parole")
        expect(field(console, row, "value")).to_have_value(f"{before}xyzpiù parole")
    console.click("#save-variables")
    expect(field(console, 0, "value")).to_have_text("••••••••")


def test_text_with_secrets_is_covered(console, prod):
    variables_tab(console, "Testo")
    expect(console.locator("#variables-text")).to_be_hidden()
    assert "segreto" not in console.content() and console.input_value("#variables-text") == ""
    console.click("#show-text")
    expect(console.locator("#variables-text")).to_be_focused()
    expect(console.locator("#variables-text")).to_have_value(PROD)
    console.fill("#variables-text", PROD + "NUOVA=1")
    console.click("#save-variables")
    expect(console.locator("#toast")).to_contain_text("salvato")
    expect(console.locator("#variables-text")).to_have_value(PROD + "NUOVA=1")  # still uncovered
    variables_tab(console, "Elenco")
    variables_tab(console, "Testo")
    expect(console.locator("#variables-text")).to_be_hidden()
    prod.write_text("A=segreto # [secret]\nrotta")
    console.reload()
    expect(console.locator("#variables-wrong")).to_have_text("riga 2: serve la forma NOME=valore")
    expect(console.locator("#variables-text")).to_be_hidden()
    console.click("#show-text")
    expect(console.locator("#variables-text")).to_have_value("A=segreto # [secret]\nrotta")


def test_secrets_that_arrive_from_outside_are_covered(console, prod):
    prod.write_text("A=1")
    console.reload()
    variables_tab(console, "Testo")
    expect(console.locator("#variables-text")).to_have_value("A=1")
    prod.write_text("A=segreto # [secret]")
    console.evaluate("window.dispatchEvent(new Event('focus'))")
    expect(console.locator("#show-text")).to_be_visible()
    assert "segreto" not in console.input_value("#variables-text")


def test_text_is_not_covered_while_writing(console, prod):
    prod.write_text("A=1")
    console.reload()
    variables_tab(console, "Testo")
    console.fill("#variables-text", "A=1 # [secret]")
    console.click("#save-variables")
    expect(console.locator("#toast")).to_contain_text("salvato")
    expect(console.locator("#variables-text")).to_have_value("A=1 # [secret]")
    expect(console.locator("#variables-text")).to_be_visible()


def test_pasted_file_with_comments_after_the_values(console, prod):
    variables_tab(console, "Testo")
    console.click("#show-text")
    expect(console.locator("#variables-cut")).to_be_empty()
    pasted = "HOST=db # indirizzo\nPORT=5432\nPASS=ab #cd\n"
    console.fill("#variables-text", pasted)
    expect(console.locator("#variables-cut")).to_contain_text("controllare: 3 (PASS).")
    variables_tab(console, "Elenco")
    expect(field(console, 0, "description")).to_have_value("indirizzo")
    field(console, 0, "value").click()
    expect(field(console, 0, "value")).to_have_value("db")
    field(console, 2, "value").click()
    field(console, 2, "value").fill("ab #cd")
    field(console, 2, "description").fill("")
    console.click("#save-variables")
    expect(console.locator("#toast")).to_contain_text("salvato")
    assert prod.read_text() == 'HOST=db # indirizzo\nPORT=5432\nPASS="ab #cd"\n'
    variables_tab(console, "Testo")
    expect(console.locator("#variables-cut")).to_be_empty()


def test_broken_variables_open_as_text(console, prod):
    prod.write_text("A=1\nsegreto")
    console.reload()
    expect(console.locator("#variables-text")).to_have_value("A=1\nsegreto")
    expect(console.locator("#variables-wrong")).to_have_text("riga 2: serve la forma NOME=valore")


def test_coming_back_to_the_window_changes_nothing(console, prod):
    field(console, 0, "value").click()
    console.click("#add-variable")
    with console.expect_response("**/variables/prod"):
        console.evaluate("window.dispatchEvent(new Event('focus'))")
    console.wait_for_timeout(200)  # nothing must happen: there is nothing to wait for
    expect(console.locator("#variables-rows tr")).to_have_count(4)
    expect(field(console, 0, "value")).to_have_value("segreto-1")


def test_pasted_lines_are_announced(console, prod):
    field(console, 0, "value").click()
    console.evaluate("""() => { const data = new DataTransfer(); data.setData('text', 'uno\\ndue');
        document.activeElement.dispatchEvent(new ClipboardEvent('paste', { clipboardData: data, bubbles: true })) }""")
    expect(console.locator("#toast")).to_contain_text("su una riga sola")


def test_windows_line_ends_stay(console, prod):
    prod.write_bytes(b"A=1\r\n\r\nB=2\r\n")
    console.reload()
    field(console, 1, "description").fill("Due")
    console.click("#save-variables")
    expect(console.locator("#toast")).to_contain_text("salvato")
    assert prod.read_bytes() == b"A=1\r\n\r\nB=2 # Due\r\n"
    variables_tab(console, "Testo")
    console.fill("#variables-text", "A=1\n\nB=3 # Due\n")
    with console.expect_response(lambda r: r.request.method == "PUT"):
        console.click("#save-variables")
    expect(console.locator("#variables-text")).to_have_value("A=1\n\nB=3 # Due\n")
    assert prod.read_bytes() == b"A=1\r\n\r\nB=3 # Due\r\n"


def test_what_is_written_while_saving_stays(console, prod):
    waiting = []
    console.route("**/variables/prod", lambda route: waiting.append(route) if route.request.method == "PUT" else route.continue_())
    field(console, 0, "description").fill("Prima")
    console.click("#save-variables")
    console.wait_for_timeout(300)
    [route] = waiting
    field(console, 1, "description").fill("Durante")
    route.continue_()
    expect(console.locator("#toast")).to_contain_text("salvato")
    expect(field(console, 1, "description")).to_have_value("Durante")
    assert prod.read_text() == PROD.replace("Chiave del fornitore", "Prima")
    console.unroute("**/variables/prod")
    with console.expect_response(lambda r: r.request.method == "PUT"):
        console.click("#save-variables")
    assert prod.read_text() == PROD.replace("Chiave del fornitore", "Prima").replace("VALUTA=EUR", "VALUTA=EUR # Durante")


def test_variables_name_the_tests_that_use_them(console, prod, project):
    console.click("#functions >> text=alfa")
    section(console, "Test")
    console.select_option("#variables-choice", "prod")
    console.fill("#test-name", "prova uno")
    console.click("#save")
    expect(console.locator("#toast")).to_have_text("Bozza e test «prova uno» salvati")
    console.click("#variables >> text=prod")
    expect(console.locator("#variables-tests li")).to_have_text(["alfa · prova uno"])
    console.click("#delete-variables")
    expect(console.locator("#dialog-content")).to_contain_text("alfa · prova uno")
    console.click("#dialog-buttons >> text=Annulla")
    console.click("#variables-tests a")
    expect(console.locator("#tab-test")).to_be_visible()


def test_trial_uses_the_chosen_variables(console, project, make):
    make("alfa", "def handler(event, context):\n    return context.env.get('KEY', 'niente')\n")
    create_variables(project, "prod")
    variables_file(project, "prod").write_text("KEY=valore")
    console.reload()
    console.wait_for_selector(".view-line")
    expect(console.locator("#variables-choice")).to_have_value("")
    console.click("#run")
    expect(console.locator("#result-body")).to_contain_text("niente")
    console.select_option("#variables-choice", "prod")
    console.reload()
    expect(console.locator("#variables-choice")).to_have_value("prod")
    console.wait_for_selector(".view-line")
    console.click("#run")
    expect(console.locator("#result-body")).to_contain_text("valore")
    variables_file(project, "prod").unlink()
    console.reload()
    console.wait_for_selector(".view-line")
    expect(console.locator("#variables-choice")).to_have_value("")
    console.click("#run")
    expect(console.locator("#result-body")).to_contain_text("niente")


def open_with_tests(page, project, make, **tests):
    """Reopens alfa, which answers with KEY, with the variables dev and prod and the given saved tests."""
    make("alfa", "def handler(event, context):\n    return context.env.get('KEY', 'niente')\n")
    for name in ("dev", "prod"):
        create_variables(project, name)
        variables_file(project, name).write_text(f"KEY=valore-{name}")
    folder = project / "functions/alfa/tests"
    folder.mkdir()
    for name, content in tests.items():
        (folder / f"{name}.json").write_text(json.dumps(content))
    page.reload()
    page.wait_for_selector(".view-line")
    return folder


def test_variables_are_saved_with_the_test(console, project, make):
    tests = open_with_tests(console, project, make)
    section(console, "Test")
    for name, variables in (("sviluppo", "dev"), ("produzione", "prod"), ("senza", "")):
        console.select_option("#variables-choice", variables)
        console.fill("#test-name", name)
        console.click("#save")
        expect(console.locator("#toast")).to_have_text(f"Bozza e test «{name}» salvati")
        assert json.loads((tests / f"{name}.json").read_text())["variables"] == variables
    for name, variables, answer in (("sviluppo", "dev", "valore-dev"), ("senza", "", "niente"), ("produzione", "prod", "valore-prod")):
        console.select_option("#test-choice", name)
        expect(console.locator("#variables-choice")).to_have_value(variables)
        console.click("#run")
        expect(console.locator("#result-body")).to_contain_text(answer)


def test_variables_of_a_test_do_not_replace_those_chosen_by_hand(console, project, make):
    open_with_tests(console, project, make, a={}, b={"variables": "prod"})  # the first was saved before tests had variables
    console.evaluate("localStorage.setItem('litefunc-group-p', 'dev')")
    console.reload()
    console.wait_for_selector(".view-line")
    expect(console.locator("#variables-choice")).to_have_value("dev")
    console.select_option("#test-choice", "b")
    expect(console.locator("#variables-choice")).to_have_value("prod")
    console.click("#new-variables")  # reads the variables again
    console.fill("#dialog-content input", "altro")
    confirm(console)
    expect(console.locator("#variables-title")).to_have_text("altro")
    console.click("#functions >> text=alfa")
    expect(console.locator("#variables-choice")).to_have_value("prod")
    console.select_option("#test-choice", "a")
    expect(console.locator("#variables-choice")).to_have_value("dev")


def test_variables_changed_in_a_saved_test_are_an_unsaved_edit(console, project, make):
    make("beta")
    tests = open_with_tests(console, project, make, a={"variables": "prod"})
    console.select_option("#variables-choice", "dev")
    console.click("#functions >> text=beta")
    console.click("#dialog-buttons >> text=Salva")
    expect(console.locator("#title")).to_have_text("beta")
    assert json.loads((tests / "a.json").read_text())["variables"] == "dev"
    console.select_option("#variables-choice", "prod")  # without a saved test there is nothing to save
    console.click("#functions >> text=alfa")
    expect(console.locator("#title")).to_have_text("alfa")


def test_variables_of_a_test_no_longer_there_stop_the_trial(console, project, make):
    """Running without variables, or with others, would pass for the saved test."""
    open_with_tests(console, project, make, a={"variables": "sparito"})
    expect(console.locator("#variables-choice")).to_have_value("sparito")
    console.click("#run")
    expect(console.locator("#outcome")).to_contain_text("Errore 404")
    expect(console.locator("#result-body")).to_contain_text("le variabili «sparito» non esistono")


def test_chain_is_tried_with_the_chosen_versions(chain, make):
    make("beta", "def handler(event, context):\n    return 1 / 0\n")
    edit_chain(chain, "steps:\n- function: alfa\n- function: beta")
    chain.click("#run")
    expect(chain.locator("#outcome")).to_contain_text("Errore 500")
    section(chain, "Test")
    expect(chain.locator("#chain-versions label")).to_have_count(2)
    chain.select_option("#chain-versions [data-step=beta]", "1")
    chain.click("#run")
    expect(chain.locator("#outcome")).to_contain_text("OK 200")
    section(chain, "Log")
    expect(chain.locator("#calls tr").first).to_contain_text("bozza, v1")

    section(chain, "Codice")
    edit_chain(chain, "steps:\n- function: beta")
    chain.click("#save")
    expect(chain.locator("#toast")).to_have_text("Catena salvata")
    section(chain, "Test")
    expect(chain.locator("#chain-versions label")).to_have_count(1)
    expect(chain.locator("#chain-versions [data-step=beta]")).to_have_value("1")
    chain.click("#functions >> text=alfa")
    expect(chain.locator("#chain-versions")).to_be_hidden()


# ---------- deployments ----------


def new_deployment(page, name, **versions):
    """Creates it with the given versions of the functions; without any, with alfa 1. It is not active."""
    page.click("#new-deployment")
    page.fill("#compose-name", name)
    for function, version in (versions or {"alfa": "1"}).items():
        include(page, function, version)
    page.click("#compose-create")
    page.click("#activation-cancel")
    expect(page.locator("#deployment-title")).to_have_text(name)


def include(page, function, version):
    expect(page.locator("#compose-page")).to_be_visible()  # or the row could be the one of the page opened before
    page.check(f"[data-include='functions/{function}']")
    page.select_option(f"[data-function={function}]", version)


def created(page, version):
    """Creates the version on the page, and leaves the page that would activate it."""
    page.click("#compose-create")
    expect(page.locator("#activation-title")).to_have_text(f"Attiva la versione {version}")
    page.click("#activation-cancel")
    expect(page.locator("#deployment-page")).to_be_visible()


def confirm(page):
    page.click("#dialog-buttons .primary")
    expect(page.locator("#dialog")).to_be_hidden()


def write_name(page, button, name):
    """Deletes with the button what has that name, writing it again."""
    page.click(button)
    expect(page.locator("#dialog-content label")).to_have_text(f"Per confermare scrivi {name}")
    page.fill("#dialog-content input", name)
    confirm(page)


def test_enter_pressed_twice_deletes_once(console, shop, data):
    """The focus goes back to the button that deletes, and the second Enter presses it."""
    (data / "projects/altro").mkdir()
    errors = "() => document.querySelector('#toast').textContent"
    console.reload()
    console.click("#deployments >> text=shop")
    for button, name, after in [("#delete-deployment", "shop", "#project-page"), ("#delete-project", "p", "#home-page")]:
        console.click(button)
        console.fill("#dialog-content input", name)
        console.keyboard.press("Enter")
        console.keyboard.press("Enter")
        expect(console.locator(after)).to_be_visible()
        console.wait_for_timeout(300)  # the second one, in the queue
        expect(console.locator("#dialog")).to_be_hidden()
        assert console.evaluate(errors) == ""
    assert (data / "projects/altro").exists()


def test_the_session_expires_while_a_name_is_sent(console):
    console.click("#new-function")
    console.fill("#dialog-content input", "posta")
    expire(console)
    console.click("#dialog-buttons .primary")
    expect(console.locator("#login")).to_be_visible()
    expect(console.locator("#dialog")).to_be_hidden()
    log_in_again(console)
    expect(console.locator("#work")).to_be_visible()


def test_only_the_exact_name_deletes(console, shop, data):
    console.click("#deployments >> text=shop")
    console.click("#delete-deployment")
    expect(console.locator("#dialog-title")).to_contain_text("«shop»")
    field = console.locator("#dialog-content input")
    expect(field).to_be_focused()
    expect(field).to_have_value("")
    for wrong in ("", "sho", "Shop", "shop "):
        field.fill(wrong)
        console.keyboard.press("Enter")
        expect(console.locator("#dialog-error")).to_have_text("Il nome non è identico: scrivi «shop».")
        console.click("#dialog-buttons .primary")
        expect(console.locator("#dialog-error")).to_be_visible()
    assert (data / "deployments/shop").exists()
    field.fill("shop")
    console.keyboard.press("Enter")
    expect(console.locator("#project-page")).to_be_visible()
    assert not (data / "deployments/shop").exists()


def test_a_deployment_born_meanwhile_stops_the_deletion(console, data, project):
    publish(project, "alfa")
    console.click("#open-project")
    console.click("#delete-project")
    expect(console.locator("#dialog-content input")).to_be_focused()
    create_deployment(data, "p", "d", {"functions": {"alfa": "1"}, "chains": {}, "variables": None})
    console.fill("#dialog-content input", "p")
    console.keyboard.press("Enter")
    expect(console.locator("#dialog-error")).to_contain_text("ha dei deployment: d")
    assert project.exists()


def test_deployment_from_creation_to_rollback(console, project, calls):
    publish(project, "alfa")
    console.click("#new-deployment")
    console.fill("#compose-name", "negozio")
    console.click("#compose-create")  # no function chosen
    expect(console.locator("#compose-error")).to_contain_text("almeno una funzione")
    expect(console.locator("#compose-name")).to_have_value("negozio")
    console.fill("#compose-name", "occupato")
    create_deployment(console.data, "p", "occupato", {"functions": {"alfa": "1"}, "chains": {}, "variables": None})
    include(console, "alfa", "1")
    console.click("#compose-create")
    expect(console.locator("#compose-error")).to_contain_text("esiste già")
    expect(console.locator("[data-function=alfa]")).to_have_value("1")
    console.fill("#compose-name", "negozio")
    created(console, "1")
    expect(console.locator("#deployment-versions tr")).to_have_count(1)
    expect(console.locator("#deployment-active")).to_have_text("Nessuna versione attiva")
    expect(console.locator("#deployment-address")).to_contain_text(f"{console.base}/negozio/ non risponde")

    def call():
        return calls.get(console.base + "/negozio/alfa")

    assert call().status == 404
    console.click("#deployment-versions >> text=Attiva")
    expect(console.locator("#activation-now")).to_contain_text("non risponde")
    expect(console.locator("#activation-changes tr")).to_contain_text("+ aggiunta")
    console.click("#activation-confirm")
    expect(console.locator("#deployment-active")).to_have_text("Online v1")
    expect(console.locator("#deployment-versions tr")).to_have_count(0)
    expect(console.locator("#deployment-service header button")).to_have_text(["Debug", "Prova"])
    assert call().text() == "ciao"

    draft(project, "handler.py").write_text("def handler(event, context): return 'nuovo'")
    publish(project, "alfa")
    console.click("#new-version")
    expect(console.locator("#compose-functions").get_by_role("img", name="disponibile v2")).to_have_text("v2")
    console.select_option("[data-function=alfa]", "2")
    expect(console.locator("#compose-functions").get_by_role("img")).to_have_count(0)
    created(console, "2")
    expect(console.locator("#deployment-versions tr")).to_have_count(1)
    console.click("#deployment-versions tr:first-child >> text=Prova")
    console.click("#run-deployment")
    expect(console.locator("#deployment-result")).to_contain_text("nuovo")
    expect(console.locator("#deployment-outcome")).to_contain_text("OK 200")
    assert call().text() == "ciao"
    console.click("#deployment-tabs >> text=Versioni")
    console.click("#deployment-versions tr:first-child >> text=Attiva")
    expect(console.locator("#activation-changes tr").first).to_contain_text("OK 200")  # the trial of this version
    expect(console.locator("#activation-warnings")).to_be_hidden()
    console.click("#activation-confirm")
    expect(console.locator("#deployment-active")).to_have_text("Online v2")
    assert call().text() == "nuovo"
    console.click("#deployment-versions tr:last-child >> text=Attiva")
    console.click("#activation-confirm")
    expect(console.locator("#deployment-active")).to_have_text("Online v1")
    assert call().text() == "ciao"


def test_chain_in_a_deployment_keeps_its_text(chain, data, project, calls):
    edit_chain(chain, "steps:\n- function: alfa\n- function: beta")
    chain.click("#save")
    expect(chain.locator("#toast")).to_have_text("Catena salvata")
    chain.click("#new-deployment")
    chain.fill("#compose-name", "negozio")
    include(chain, "alfa", "1")
    chain.check("[data-include='chains/festa']")
    chain.click("#compose-create")
    expect(chain.locator("#compose-error")).to_contain_text("la funzione «beta» non fa parte del deployment")
    include(chain, "beta", "1")
    created(chain, "1")
    expect(chain.locator("#deployment-versions .chips .chip")).to_have_text(["alfa v1", "beta v1", "festa"])

    draft(project, "handler.py", "beta").write_text("def handler(event, context):\n    return event.text + '!'\n")
    publish(project, "beta")
    (project / "chains/festa.yaml").write_text("steps:\n- function: alfa")
    chain.click("#new-version")
    expect(chain.locator("#compose-chains")).to_contain_text("modificata nel progetto")
    expect(chain.locator("[data-chain=festa] option:checked")).to_have_text("come in v1")
    chain.select_option("[data-function=beta]", "2")
    created(chain, "2")
    chain.click("#new-version")
    chain.select_option("[data-chain=festa]", label="attuale del progetto")
    created(chain, "3")
    expect(chain.locator("#deployment-versions tr")).to_have_count(3)
    for version, result in {"1": "ciao!", "2": "ciao!", "3": "ciao"}.items():
        activate(data, "negozio", version)
        assert calls.post(f"{chain.base}/negozio/festa").text() == result


def compose(page, name):
    """Opens the page that prepares a new version of a deployment."""
    page.click(f"#deployments >> text={name}")
    page.click("#new-version")
    expect(page.locator("#compose-page")).to_be_visible()
    expect(page.locator("#compose-title")).to_have_text(f"Nuova versione di «{name}»")


def test_compose_opens_from_its_address(console, shop, data):
    console.click("#new-deployment")
    expect(console.locator("#compose-name")).to_be_focused()
    expect(console).to_have_title("Nuovo deployment · p – LiteFunc")
    assert console.url.endswith("#/p/new-deployment")
    console.reload()
    expect(console.locator("#compose-title")).to_have_text("Nuovo deployment")
    expect(console.locator("#compose-functions input:checked")).to_have_count(0)
    expect(console.locator("[data-function=alfa]")).to_have_value("2")  # the latest

    create_deployment(data, "p", "new", {"functions": {"alfa": "1"}, "chains": {}, "variables": None})
    compose(console, "shop")
    assert console.url.endswith("#/p/deployments/shop/new-version")
    console.reload()
    expect(console.locator("#compose-title")).to_have_text("Nuova versione di «shop»")
    expect(console).to_have_title("shop · p – LiteFunc")
    expect(console.locator("#deployments [aria-current=true]")).to_have_text("shop")
    expect(console.locator("#compose-page")).to_contain_text("Le scelte partono da quelle della versione 1.")
    expect(console.locator("#compose-name")).to_be_hidden()
    expect(console.locator("[data-function=alfa]")).to_have_value("1")
    expect(console.locator("#compose-variables")).to_have_value("prod")
    checked = console.locator("#compose-page input:checked")
    assert checked.evaluate_all("boxes => boxes.map((box) => box.dataset.include)") == ["functions/alfa", "functions/beta", "chains/festa"]
    console.click("#deployments >> text=new")
    expect(console.locator("#deployment-title")).to_have_text("new")
    console.reload()
    expect(console.locator("#deployment-title")).to_have_text("new")


def test_duplicating_a_deployment(console, shop, data):
    """It starts from the active version, without its variables. The chain is no longer that of the project: there is a choice."""
    console.click("#deployments >> text=shop")
    console.click("#duplicate-deployment")
    note = console.locator("#compose-note")
    expect(console.locator("#compose-title")).to_have_text("Nuovo deployment")
    expect(note).to_have_text("Le variabili («prod») non sono state copiate: sceglile qui sotto.")
    expect(console.locator("#compose-about")).to_contain_text("Parte dalla versione 1 di «shop».")
    expect(console.locator("#compose-variables")).to_have_value("")
    expect(console.locator("#compose-functions :checked[type=checkbox]")).to_have_count(2)
    chain = console.locator("[data-chain=festa]")
    expect(chain.locator("option")).to_have_text(["quella di «shop»", "attuale del progetto"])
    expect(chain).to_have_value("before")
    console.fill("#compose-name", "copia")
    console.click("#compose-create")
    expect(console.locator("#activation-page")).to_be_visible()
    source, copy = (read_release(data, name, "1") for name in ("shop", "copia"))
    assert (copy.functions, copy.chains, copy.variables) == (source.functions, source.chains, None)
    console.click("#activation-cancel")

    # with the same text there is nothing to choose; and giving up goes back to the deployment
    console.click("#duplicate-deployment")
    expect(console.locator("#compose-about")).to_contain_text("Parte dalla versione 1 di «copia».")
    expect(note).to_be_hidden()  # nothing to know
    console.click("#compose-cancel")
    expect(console.locator("#deployment-title")).to_have_text("copia")


def test_every_message_has_the_same_box_and_an_icon(console):
    looks = console.evaluate("""() => [...document.querySelectorAll('.warnings, p.error:not(td *, [data-error])')].map((box) => {
      if (!box.textContent.trim()) box.textContent = 'x';
      const [look, drawn, icon] = [getComputedStyle(box), getComputedStyle(box, '::before'), box.querySelector(':scope > h3 > .icon')];
      const size = icon ? getComputedStyle(icon).width : drawn.width;
      return [box.id, Boolean(icon) + (drawn.content !== 'none'), size, look.padding, look.borderStyle, look.borderRadius];
    })""")
    assert len(looks) > 15
    for name, *look in looks:
        assert look == [1, "18px", "10px 14px", "solid", "8px"], name  # one icon, never two


def test_a_duplicate_says_what_already_starts_by_itself(report):
    report.click("#deployments >> text=shop")
    report.click("#duplicate-deployment")
    expect(report.locator("#compose-note")).to_contain_text("report parte già a orario in «shop»")


def test_compose_keeps_the_choices_when_refused(console, shop, data):
    console.click("#new-deployment")
    where = console.locator("#compose-where")
    expect(where).to_have_text(f"Le funzioni risponderanno sotto {console.base}/")
    console.fill("#compose-name", "shop")
    expect(where).to_have_text(f"Le funzioni risponderanno sotto {console.base}/shop/")
    include(console, "alfa", "1")
    console.check("[data-include='chains/festa']")
    console.select_option("#compose-variables", "prova")
    console.click("#compose-create")
    error = console.locator("#compose-error")
    expect(error).to_have_text("il deployment «shop» esiste già: il nome è unico fra tutti i progetti")
    expect(error).to_be_focused()
    expect(console.locator("#compose-create")).to_be_enabled()
    expect(console.locator("#compose-name")).to_have_value("shop")
    expect(console.locator("[data-include='functions/alfa']")).to_be_checked()
    expect(console.locator("[data-function=alfa]")).to_have_value("1")
    expect(console.locator("[data-include='chains/festa']")).to_be_checked()
    expect(console.locator("#compose-variables")).to_have_value("prova")

    console.route("**/projects/p/deployments", lambda route: route.abort() if route.request.method == "POST" else route.fallback())
    console.fill("#compose-name", "altro")
    console.click("#compose-create")  # the service does not answer
    expect(error).to_have_text("Il servizio non risponde")
    console.unroute("**/projects/p/deployments")
    console.click("#compose-create")
    expect(error).to_contain_text("gamma")
    include(console, "gamma", "1")
    created(console, "1")
    expect(console.locator("#deployments li")).to_have_text(["altro", "shop"])
    found = yaml.safe_load((data / "deployments/altro/versions/1.yaml").read_text())
    assert (found["functions"], list(found["chains"]), found["variables"]) == ({"alfa": "1", "gamma": "1"}, ["festa"], "prova")
    assert active_version(data, "altro") is None


def test_an_equal_version_is_not_created_twice(console, shop, data):
    versions = lambda: sorted(f.stem for f in (data / "deployments/shop/versions").iterdir())  # noqa: E731
    compose(console, "shop")
    console.click("#compose-create")
    expect(console.locator("#compose-error")).to_have_text("È uguale alla versione 1, online: cambia qualcosa.")
    expect(console.locator("#compose-error")).to_be_focused()
    console.uncheck("[data-include='functions/beta']")
    include(console, "alfa", "2")
    include(console, "gamma", "1")
    console.select_option("[data-chain=festa]", "now")
    console.click("#compose-create")  # there is already one like that, and it is not active
    expect(console.locator("#activation-title")).to_have_text("Attiva la versione 2")
    assert versions() == ["1", "2"] and active_version(data, "shop") == "1"

    compose(console, "shop")
    create_version(data, "shop", {"functions": {"alfa": "1"}, "chains": {}, "variables": None})  # by someone else, meanwhile
    activate(data, "shop", "3")
    for kind, name in (("functions", "beta"), ("chains", "festa")):
        console.uncheck(f"[data-include='{kind}/{name}']")
    console.select_option("#compose-variables", "")
    console.click("#compose-create")
    expect(console.locator("#compose-error")).to_contain_text("È uguale alla versione 3, online")
    assert versions() == ["1", "2", "3"]


def test_a_version_prepared_before_another_was_activated(console, shop, data):
    """What was active when the page was opened no longer is: the page of the activation says what goes back."""
    compose(console, "shop")
    activate(data, "shop", "2")
    console.select_option("#compose-variables", "prova")
    console.click("#compose-create")
    expect(console.locator("#activation-title")).to_have_text("Attiva la versione 3")
    expect(console.locator("#activation-warnings")).to_contain_text("alfa torna dalla v2 alla v1.")
    assert active_version(data, "shop") == "2"


def test_what_is_gone_from_the_project_stays_in_the_list(console, shop, data, project):
    (project / "chains/festa.yaml").unlink()
    shutil.rmtree(project / "functions/beta")
    variables_file(project, "prod").unlink()
    compose(console, "shop")
    for name in ("functions/beta", "chains/festa"):
        expect(console.locator(f"[data-include='{name}']")).to_be_checked()
        expect(console.locator(".choice", has=console.locator(f"[data-include='{name}']"))).to_contain_text("non è più nel progetto")
    expect(console.locator("[data-chain=festa]")).to_have_count(0)  # there is only the one of the version
    expect(console.locator("#compose-variables option:checked")).to_have_text("prod (non è più nel progetto)")
    include(console, "alfa", "2")
    console.click("#compose-create")
    expect(console.locator("#compose-error")).to_contain_text("beta")
    console.uncheck("[data-include='functions/beta']")
    console.select_option("#compose-variables", "prova")
    console.click("#compose-create")
    expect(console.locator("#activation-title")).to_have_text("Attiva la versione 3")
    found = yaml.safe_load((data / "deployments/shop/versions/3.yaml").read_text())
    assert found["functions"] == {"alfa": "2"} and list(found["chains"]) == ["festa"]


def test_compose_without_published_functions(console, project):
    nothing = console.get_by_text("Nessuna funzione è pubblicata: pubblicane una, poi torna qui.")
    console.click("#new-deployment")
    expect(nothing).to_be_visible()
    expect(console.locator("#compose-create")).to_be_disabled()
    console.fill("#compose-name", "negozio")
    console.keyboard.press("Enter")
    expect(console.locator("#compose-error")).to_be_empty()
    publish(project, "alfa")
    console.click("#compose-cancel")
    console.click("#new-deployment")
    expect(console.locator("#compose-name")).to_have_value("")
    expect(nothing).to_be_hidden()
    expect(console.locator("#compose-create")).to_be_enabled()


def test_an_unpublished_function_cannot_be_chosen(console, project, make):
    make("bozza")
    publish(project, "alfa")
    console.click("#new-deployment")
    expect(console.locator("[data-include='functions/bozza']")).to_be_disabled()
    expect(console.locator(".choice", has_text="bozza")).to_contain_text("mai pubblicata")
    expect(console.locator("[data-function=bozza]")).to_have_count(0)
    version = console.get_by_role("combobox", name="Versione alfa")
    expect(version).to_be_disabled()
    console.get_by_role("group", name="Funzioni").get_by_role("checkbox", name="alfa").check()
    expect(version).to_be_enabled()
    console.uncheck("[data-include='functions/alfa']")
    expect(version).to_be_disabled()


def test_creating_is_sent_once(console, shop, data):
    waiting = []
    console.route("**/deployments/shop/versions", waiting.append)
    compose(console, "shop")
    include(console, "alfa", "2")
    console.dblclick("#compose-create")
    expect(console.locator("#compose-create")).to_be_disabled()
    console.wait_for_timeout(200)
    waiting.pop().continue_()
    expect(console.locator("#activation-title")).to_have_text("Attiva la versione 3")
    assert waiting == []

    console.click("#new-deployment")
    console.fill("#compose-name", "nuovo")
    console.check("[data-include='functions/alfa']")
    console.route("**/projects/p/deployments", lambda route: waiting.append(route) if route.request.method == "POST" else route.fallback())
    console.focus("#compose-name")
    for _ in range(3):
        console.keyboard.press("Enter")
    console.wait_for_timeout(200)
    [only] = waiting
    only.fulfill(status=409, json={"error": {"message": "no"}})
    expect(console.locator("#compose-error")).to_be_focused()
    console.click("#compose-create")
    console.wait_for_timeout(200)
    waiting[1].continue_()
    expect(console.locator("#activation-title")).to_have_text("Attiva la versione 1")
    assert len(waiting) == 2 and not (data / "deployments/shop/versions/4.yaml").exists()


def test_nothing_is_created_from_a_page_left_behind(console, shop, data):
    create_deployment(data, "p", "fermo", {"functions": {"alfa": "1"}, "chains": {}, "variables": None})
    console.reload()
    compose(console, "fermo")
    waiting = []
    console.route("**/api/home", waiting.append)
    console.click("#open-home")
    console.click("#compose-create")  # as it is, it would open the activation of the version that is already there
    waiting[0].continue_()
    expect(console.locator("#home-page")).to_be_visible()
    console.wait_for_timeout(300)
    expect(console.locator("#home-page")).to_be_visible()
    console.unroute("**/api/home")
    compose(console, "fermo")
    console.click("#compose-create")
    expect(console.locator("#activation-title")).to_have_text("Attiva la versione 1")


def test_leaving_compose_asks(console, shop):
    buttons = console.locator("#dialog-buttons button")
    console.click("#new-deployment")
    console.click("#open-home")  # nothing to lose yet
    expect(console.locator("#home-page")).to_be_visible()
    for name, back in ((None, "#project-page"), ("shop", "#deployment-page")):
        compose(console, name) if name else console.click("#new-deployment")
        console.check("[data-include='functions/gamma']")
        for leave in [*LEAVE, "#new-deployment"]:
            console.click(leave)
            expect(console.locator("#dialog")).to_contain_text("ha modifiche non salvate")
            expect(buttons).to_have_text(["Annulla", "Scarta"])
            console.keyboard.press("Escape")
            expect(console.locator("#dialog")).to_be_hidden()
            expect(console.locator("[data-include='functions/gamma']")).to_be_checked()
        console.click("#compose-cancel")  # the user has just decided
        expect(console.locator(back)).to_be_visible()
        expect(console.locator("#dialog")).to_be_hidden()
    compose(console, "shop")
    console.check("[data-include='functions/gamma']")
    console.route("**/api/deployments/shop", lambda route: route.abort())
    console.click("#compose-cancel")
    expect(console.locator("#toast")).to_have_text("Il servizio non risponde")
    expect(console.locator("[data-include='functions/gamma']")).not_to_be_checked()  # nor asked about any more
    console.unroute("**/api/deployments/shop")
    console.check("[data-include='functions/gamma']")
    console.click("#new-project")
    console.click("#dialog-buttons >> text=Scarta")
    expect(console.locator("#dialog-title")).to_have_text("Nuovo progetto")
    console.keyboard.press("Escape")  # the page stays, with the choices it started from
    expect(console.locator("[data-include='functions/gamma']")).not_to_be_checked()
    console.check("[data-include='functions/gamma']")
    console.click("#open-monitor")
    console.click("#dialog-buttons >> text=Scarta")
    expect(console.locator("#monitor")).to_be_visible()


def test_choices_cannot_change_while_they_are_sent(console, shop, data):
    compose(console, "shop")
    include(console, "alfa", "2")
    held = []
    console.route("**/deployments/shop/versions", held.append)
    with console.expect_request("**/deployments/shop/versions"):
        console.click("#compose-create")
    assert console.evaluate("document.querySelector('#compose-form').inert")
    held[0].abort()
    expect(console.locator("#compose-error")).to_have_text("Il servizio non risponde")
    console.check("[data-include='functions/gamma']")  # it can be used again


@pytest.mark.parametrize("how", ["offline", "session"])
def test_what_was_created_is_not_created_again(console, shop, data, how):
    """The deployment is there, but the page to activate it does not arrive: trying again finds it."""
    console.click("#new-deployment")
    console.fill("#compose-name", "negozio")
    include(console, "alfa", "2")
    refused = []

    def once(route):
        if refused:
            return route.fallback()
        refused.append(route)
        route.abort() if how == "offline" else route.fulfill(status=401, json={"error": {"message": "accedi"}})

    console.route("**/api/projects", once)
    console.click("#compose-create")
    if how == "session":
        log_in_again(console)
    else:
        expect(console.locator("#compose-error")).to_have_text("Il servizio non risponde")
    expect(console.locator("#compose-name")).to_be_disabled()
    console.click("#compose-create")
    expect(console.locator("#activation-title")).to_be_visible()
    assert [file.name for file in (data / "deployments/negozio/versions").iterdir()] == ["1.yaml"]


def test_the_version_in_service_wins_over_an_equal_one(console, shop, data):
    """Two equal versions can exist: if one of them is active there is nothing to activate."""
    versions = data / "deployments/shop/versions"
    active = active_version(data, "shop")
    shutil.copy(versions / f"{active}.yaml", versions / "9.yaml")
    compose(console, "shop")
    console.click("#compose-create")
    expect(console.locator("#compose-error")).to_have_text(f"È uguale alla versione {active}, online: cambia qualcosa.")


def test_the_choices_survive_the_end_of_the_session(console, shop):
    compose(console, "shop")
    include(console, "alfa", "2")
    expire(console)
    console.click("#compose-create")
    log_in_again(console)
    expect(console.locator("#compose-page")).to_be_visible()
    expect(console.locator("[data-function=alfa]")).to_have_value("2")
    console.click("#compose-create")
    expect(console.locator("#activation-title")).to_have_text("Attiva la versione 3")


def test_compose_with_the_keyboard_only(console, shop, data):
    def press(*keys):
        for key in keys:
            console.keyboard.press(key)

    focused = console.locator(":focus")
    console.focus("#new-deployment")
    press("Enter")
    expect(focused).to_have_id("compose-name")
    press("Enter")  # without a name nothing is sent
    expect(focused).to_have_id("compose-name")
    console.keyboard.type("nuovo")
    press("Tab")
    expect(focused).to_have_id("compose-variables")
    press("Tab", "Space")
    expect(focused).to_have_attribute("data-include", "functions/alfa")
    press("Tab")
    expect(focused).to_have_attribute("data-function", "alfa")
    console.keyboard.type("v1")
    expect(focused).to_have_value("1")
    press("Tab", "Tab", "Tab", "Tab")  # beta, gamma and festa: without the tick there is no version to choose
    expect(focused).to_have_id("compose-cancel")
    press("Tab", "Enter")
    expect(console.locator("#activation-title")).to_have_text("Attiva la versione 1")
    assert yaml.safe_load((data / "deployments/nuovo/versions/1.yaml").read_text())["functions"] == {"alfa": "1"}


@pytest.mark.parametrize("scheme", ["light", "dark"])
@pytest.mark.parametrize("locale", ["it-IT", "en-US"])
def test_compose_fits(service, data, project, make, write_chain, locale, scheme):
    name, chain, unpublished = "w" * 63, "m" * 63, "b" * 63
    make(name), make(unpublished)
    publish(project, name), publish(project, name)
    create_variables(project, "g" * 63)
    old = "steps:\n- function: " + name
    write_chain(chain, text=old + "\n# due\n")
    create_deployment(data, "p", name, {"functions": {name: "1"}, "chains": {chain: old}, "variables": "g" * 63})
    page = service(locale=locale)
    page.emulate_media(color_scheme=scheme)
    page.set_viewport_size({"width": 800, "height": 600})
    log_in(page)
    for button in ("#new-deployment", "#new-version"):
        if button == "#new-version":
            page.click("#compose-cancel")
            page.click("#deployments a")
        page.click(button)
        expect(page.locator("#compose-page")).to_be_visible()
        expect(page.locator(".choice")).to_have_count(4)
        if button == "#new-deployment":
            page.fill("#compose-name", name)
        sideways = "[...document.querySelectorAll('html, #compose-page, #compose-page *')].filter(e => e.checkVisibility() && !e.matches('input, .unseen') && e.scrollWidth > e.clientWidth + 1 && getComputedStyle(e).display !== 'inline').map(e => e.id || e.className || e.tagName)"
        assert page.evaluate(sideways) == [], button
        boxes = "[...document.querySelectorAll('.choice')].map(row => [...row.children].filter(c => c.textContent || c.matches('select')).map(c => c.getBoundingClientRect().toJSON()))"
        for row in page.evaluate(boxes):
            for left, right in zip(row, row[1:], strict=False):
                assert left["right"] <= right["left"]
        bar = page.locator("#compose-create").bounding_box()  # always in sight
        assert bar["y"] + bar["height"] <= 600 and bar["x"] + bar["width"] <= 800
        for text in ("#compose-where", "#compose-functions .muted >> nth=0"):
            if page.locator(text).is_visible():
                assert contrast(page, text, "color", "backgroundColor", under="body") >= 4.5, text


def test_choose_who_can_call(console, project):
    section(console, "Impostazioni")
    group = console.get_by_role("group", name="Chi può chiamarla")
    expect(group.get_by_label("Chi ha un token")).to_be_checked()
    warning = group.get_by_text("Risponde a tutta Internet se il server è raggiungibile")
    expect(warning).to_be_hidden()
    group.get_by_label("Chi ha un token").press("ArrowRight")  # from the keyboard
    expect(group.get_by_label("Chiunque")).to_be_checked()
    expect(warning).to_be_visible()
    expect(console.locator("#kind")).to_have_text("Funzione HTTP · Con token")  # it says what is saved
    save_settings(console)
    assert "public: true" in draft(project, "function.yaml").read_text().splitlines()
    expect(console.locator("#kind")).to_have_text("Funzione HTTP · Senza token")
    expect(console.locator("#kind [title]")).to_have_attribute("title", "Risponde a chiunque, senza token")
    console.click("#launch-schedule")
    expect(group).to_be_hidden()
    save_settings(console)  # no address: whatever the file says, nothing is open
    expect(console.locator("#kind")).to_have_text("Funzione a orario")
    console.click("#launch-http")
    group.get_by_label("Chi ha un token").check()
    save_settings(console)
    expect(console.locator("#kind")).to_have_text("Funzione HTTP · Con token")  # the toast of the save before may still be there
    assert read_settings(draft(project, "")).public is False


def says_who(row, anyone):
    """The world if it answers anyone, and otherwise the key: never both, never nothing."""
    expect(row.get_by_role("img", name="Risponde a chiunque, senza token")).to_have_count(anyone)
    expect(row.get_by_role("img", name="Serve un token con il permesso «call»")).to_have_count(1 - anyone)
    expect(row.locator(".access use")).to_have_attribute("href", re.compile("#public$" if anyone else "#token$"))


def test_public_is_visible(chain, project, data):
    draft(project, "function.yaml").write_text("public: true\n")
    publish(project, "alfa")
    text = "steps:\n- function: alfa\n"
    edit_chain(chain, "public: true\n" + text)
    expect(chain.locator("#kind")).to_have_text("Catena · Con token")
    chain.click("#save")
    expect(chain.locator("#kind")).to_have_text("Catena · Senza token")
    for written, kind in ((text, "Catena · Con token"), ("public: true\n" + text, "Catena · Senza token")):  # by another editor
        (project / "chains/festa.yaml").write_text(written)
        chain.evaluate("window.dispatchEvent(new Event('focus'))")
        expect(chain.locator("#kind")).to_have_text(kind)
    edit_chain(chain, text + "# mine\n")
    (project / "chains/festa.yaml").write_text(text)
    chain.click("#save")
    chain.click("#dialog-buttons >> text=Usa quella su disco")
    expect(chain.locator("#kind")).to_have_text("Catena · Con token")
    (project / "chains/festa.yaml").write_text("public: true\n" + text)
    create_deployment(data, "p", "negozio", {"functions": {"alfa": "2", "beta": "1"}, "chains": {"festa": "public: true\n" + text}, "variables": None})
    activate(data, "negozio", "1")
    chain.reload()  # the menu does not know the new deployment yet
    chain.wait_for_selector(".view-line")
    chain.click("#open-project")
    for part, name, count in (("functions", "alfa", 1), ("functions", "beta", 0), ("chains", "festa", 1)):
        says_who(chain.locator(f"#overview-{part} tr", has=chain.locator(f"td:first-child .who:text-is('{name}')")), count)
    chain.click("#deployments >> text=negozio")
    for name, count in (("alfa", 1), ("beta", 0), ("festa", 1)):
        says_who(chain.locator("#deployment-service tr", has_text=f"/negozio/{name}"), count)


def test_what_still_answers_anyone_is_visible(chain, project, data):
    """The key is about the project. An active version that is still open must say so, or the key would be a false promise."""
    draft(project, "function.yaml").write_text("public: true\n")
    publish(project, "alfa")
    text = "steps:\n- function: alfa\n"
    (project / "chains/festa.yaml").write_text("public: true\n" + text)
    create_deployment(data, "p", "negozio", {"functions": {"alfa": "2"}, "chains": {"festa": "public: true\n" + text}, "variables": None})
    activate(data, "negozio", "1")
    chain.goto(f"{chain.base}/console#/p/functions/alfa/settings")
    chain.reload()
    globe = chain.locator("#service").get_by_role("img", name="Risponde a chiunque, senza token")
    expect(chain.locator("#kind")).to_have_text("Funzione HTTP · Senza token")
    expect(uses(chain).locator(".chip")).to_have_text("negozio v2")
    chain.keyboard.press("Escape")
    expect(globe).to_have_count(0)  # the title already says it
    chain.get_by_role("group", name="Chi può chiamarla").get_by_label("Chi ha un token").check()
    save_settings(chain)
    expect(chain.locator("#kind")).to_have_text("Funzione HTTP · Con token")
    expect(globe).to_be_visible()
    expect(uses(chain).locator(".chip").get_by_role("img", name="Risponde a chiunque, senza token")).to_be_visible()
    chain.keyboard.press("Escape")
    (project / "chains/festa.yaml").write_text(text)
    publish(project, "alfa")  # the page of the project is about the latest version, not the draft
    chain.click("#open-project")
    for part, name in (("functions", "alfa"), ("chains", "festa")):
        row = chain.locator(f"#overview-{part} tr", has=chain.locator(f"td:first-child .who:text-is('{name}')"))
        expect(row.locator("td").first.get_by_role("img", name="Serve un token con il permesso «call»")).to_be_visible()
        expect(row.locator("td").last.get_by_role("img", name="Risponde a chiunque, senza token")).to_be_visible()


def test_activation_warns_about_open_addresses(console, project, data):
    publish(project, "alfa")
    draft(project, "function.yaml").write_text("public: true\n")
    publish(project, "alfa")
    draft(project, "function.yaml").write_text("public: true\nschedule:\n  timezone: UTC\n  times:\n  - cron: 0 7 * * *\n")
    publish(project, "alfa")
    parts = {"chains": {}, "variables": None}
    for number in ("1", "2", "2", "3"):
        create = create_version if (data / "deployments/negozio").exists() else create_deployment
        create(data, *([] if create is create_version else ["p"]), "negozio", {"functions": {"alfa": number}, **parts})
    opens, closes = "/negozio/alfa risponderà a chiunque, senza token.", "/negozio/alfa risponderà solo a chi ha un token."

    def read(version, expected):
        console.goto(f"{console.base}/console#/p/deployments/negozio/activate/{version}")
        console.reload()
        expect(console.locator("#activation-title")).to_have_text(f"Attiva la versione {version}")
        for text in (opens, closes):
            expect(console.locator("#activation-warnings li", has_text=text)).to_have_count(int(text == expected))

    read("2", opens)  # the first activation opens too
    activate(data, "negozio", "1")
    read("2", opens)
    activate(data, "negozio", "2")
    read("1", closes)
    read("3", None)  # the same
    read("4", None)  # no address any more: the warning about the schedule says it


def test_deployment_is_tried_with_a_saved_test(console, make, project):
    make("alfa", "def handler(event, context):\n    print('una riga')\n    return event.params['a'] + context.env['KEY']\n")
    (project / "functions/alfa/tests").mkdir()
    (project / "functions/alfa/tests/uno.json").write_text('{"params": {"a": "x"}}')
    publish(project, "alfa")
    create_variables(project, "prod")
    variables_file(project, "prod").write_text("KEY=-prod")
    console.reload()
    console.wait_for_selector(".view-line")
    console.click("#new-deployment")
    console.fill("#compose-name", "negozio")
    include(console, "alfa", "1")
    console.select_option("#compose-variables", "prod")
    created(console, "1")
    expect(console.locator("#deployment-versions").get_by_role("link", name="Variabili prod")).to_be_visible()
    console.click("#deployment-versions >> text=Prova")
    expect(console.locator("#deployment-test")).to_have_value("uno")
    console.click("#run-deployment")
    expect(console.locator("#deployment-result")).to_contain_text("x-prod")
    console.click("#deployment-result >> text=Log")
    expect(console.locator("#deployment-result")).to_contain_text("una riga")
    console.select_option("#deployment-test", "")
    expect(console.locator("#deployment-outcome")).to_have_text("")
    console.click("#run-deployment")
    expect(console.locator("#deployment-outcome")).to_contain_text("Errore 500")
    expect(console.locator("#deployment-result")).to_contain_text("KeyError")


def test_deployment_log_and_deletion(console, data, project, deployed, calls):
    calls.get(f"{console.base}/negozio/alfa")
    console.click("#deployments >> text=negozio")
    console.click("#deployment-tabs >> text=Prova")
    console.click("#run-deployment")
    expect(console.locator("#deployment-outcome")).to_contain_text("OK 200")
    console.click("#deployment-tabs >> text=Log")
    expect(console.locator("#deployment-calls tr")).to_have_count(1)  # the real one
    expect(console.locator("#deployment-calls td:nth-child(-n+4)")).to_have_text([re.compile("."), "alfa v1 · caller", "v1", "200"])
    console.click("#deployment-calls button")
    expect(console.locator("#deployment-call-log")).to_have_text(re.compile(r"^Chiamata \w{32} · Token: caller \([0-9a-f]{8}\)\s+Nessun messaggio\.$"))
    console.reload()  # the address keeps the page
    expect(console.locator("#deployment-calls tr")).to_have_count(1)

    console.click("#new-version")
    console.select_option("#compose-variables", "")
    created(console, "2")
    expect(console.locator("#deployment-versions tr")).to_have_count(1)
    expect(console.locator("#deployment-versions tr").first).to_contain_text("v2")
    create_version(data, "negozio", {"functions": {"alfa": "1"}, "chains": {}, "variables": "prod"})  # the console would not
    console.click("#deployments >> text=negozio")
    expect(console.locator("#deployment-versions tr:first-child .changes")).to_have_text("uguale alla v1")
    console.click("#deployment-versions tr:first-child >> text=Elimina")
    confirm(console)
    expect(console.locator("#deployment-versions tr")).to_have_count(1)
    console.click("#deployment-versions tr:first-child >> text=Elimina")
    expect(console.locator("#dialog-title")).to_contain_text("versione 2")
    confirm(console)
    expect(console.locator("#deployment-versions tr")).to_have_count(0)
    write_name(console, "#delete-deployment", "negozio")
    expect(console.locator("#project-page")).to_be_visible()
    expect(console.locator("#deployments li")).to_have_count(0)
    assert not (data / "deployments/negozio").exists() and (project / "functions/alfa").exists()


def test_unreadable_version_shows_why(console, data, deployed):
    file = data / "deployments/negozio/versions/2.yaml"
    file.write_text("functions: [")
    console.click("#deployments >> text=negozio")
    expect(console.locator("#deployment-versions tr").first).to_contain_text("non è leggibile")
    expect(console.locator("#deployment-versions tr:first-child button")).to_have_text(["Elimina"])
    console.click("#new-version")  # starts from the active one
    expect(console.locator("[data-function=alfa]")).to_have_value("1")
    expect(console.locator("#compose-variables")).to_have_value("prod")
    console.select_option("#compose-variables", "")
    created(console, "3")
    expect(console.locator("#deployment-versions tr")).to_have_count(2)

    file = data / "deployments/negozio/versions/1.yaml"
    file.chmod(0o644)
    file.write_text("functions: [")
    console.click("#deployments >> text=negozio")
    expect(console.locator("#deployment-active")).to_have_text("Versione 1 attiva ma non risponde")
    expect(console.locator("#deployment-service")).to_contain_text("non è leggibile")
    expect(console.locator("#deployment-versions tr").first).to_contain_text("alfa v1")  # nothing to compare with
    expect(console.locator("#deployment-versions .changes")).to_have_count(0)
    file.unlink()
    console.click("#deployments >> text=negozio")
    expect(console.locator("#deployment-service")).to_contain_text("la versione «1» del deployment «negozio» non esiste")


def test_result_stays_with_its_deployment(console, data, make, project):
    make("alfa", "import time\ndef handler(event, context):\n    time.sleep(1.5)\n    return 1 / 0\n")
    publish(project, "alfa")
    for name in ("uno", "due"):
        create_deployment(data, "p", name, {"functions": {"alfa": "1"}, "chains": {}, "variables": None})
    console.reload()
    console.wait_for_selector(".view-line")
    console.click("#deployments >> text=uno")
    console.click("#deployment-versions >> text=Prova")
    console.click("#run-deployment")
    expect(console.locator("#deployment-outcome")).to_have_text("In corso…")
    console.click("#deployments >> text=due")
    console.click("#deployment-versions >> text=Prova")
    expect(console.locator("#run-deployment")).to_be_enabled()
    expect(console.locator("#toast")).to_contain_text("«uno»: Errore 500")
    expect(console.locator("#deployment-outcome")).to_have_text("")


def test_dashboard_opens_the_log_of_a_chain_that_is_only_deployed(chain, data, project, calls):
    parts = {"functions": {"alfa": "1"}, "chains": {"festa": "steps:\n- function: alfa"}, "variables": None}
    create_deployment(data, "p", "negozio", parts)
    activate(data, "negozio", "1")
    calls.post(f"{chain.base}/negozio/festa")
    (project / "chains/festa.yaml").unlink()
    chain.goto(f"{chain.base}/console#dashboard")
    chain.reload()
    chain.click("#stats-chains tr")
    expect(chain.locator("#deployment-title")).to_have_text("negozio")
    expect(chain.locator("#deployment-calls tr", has_text="festa")).to_have_count(1)


def test_every_page_says_what_it_shows(chain, project, deploy):
    create_variables(project, "prod")
    deploy()
    chain.reload()
    chain.wait_for_selector(".view-line")
    for click, kind, name, title in (
        ("#functions >> text=alfa", "Funzione HTTP · Con token · p", "alfa", "alfa · p – LiteFunc"),
        ("#chains >> text=festa", "Catena · Con token · p", "festa", "festa · p – LiteFunc"),
        ("#variables >> text=prod", "Variabili · p", "prod", "prod · p – LiteFunc"),
        ("#deployments a", "Deployment · p", "d", "d · p – LiteFunc"),
        ("#open-dashboard", "Tutti i progetti", "Dashboard", "Dashboard – LiteFunc"),
        ("#open-monitor", "Tutti i progetti", "Monitor", "Monitor – LiteFunc"),
        ("#open-activity", "Tutti i progetti", "Attività", "Attività – LiteFunc"),
        ("#open-project", "Progetto", "p", "p – LiteFunc"),
        ("#open-home", "Tutti i progetti", "Home", "Home – LiteFunc"),
    ):
        chain.click(click)
        expect(chain.locator("main:visible .kind")).to_have_text(kind)
        expect(chain.locator("main:visible h1")).to_have_text(name)
        expect(chain.locator("main:visible .badge .icon")).to_be_visible()
        expect(chain).to_have_title(title)


def test_title_comes_back_after_the_session_expires(console):
    console.click("#editor .view-lines")
    console.keyboard.insert_text("mia")
    expire(console)
    console.click("#save")
    expect(console.locator("#login")).to_be_visible()
    expect(console).to_have_title("LiteFunc")
    log_in_again(console)
    expect(console).to_have_title("alfa · p – LiteFunc")
    expect(console.locator("#editor .view-lines")).to_contain_text("mia")


def test_the_page_says_that_it_is_loading(service):
    page = service()
    log_in(page)  # the first start is over: what is held belongs to the second
    held = []
    page.route("**/api/status", held.append)
    with page.expect_request("**/api/status"):
        page.reload()
    expect(page.locator("#boot")).to_contain_text("Caricamento…")
    expect(page.locator("#boot-retry")).to_be_hidden()
    held[0].continue_()
    expect(page.locator("#app")).to_be_visible()
    expect(page.locator("#boot")).to_be_hidden()


@pytest.mark.parametrize("broken, error", [
    ("**/api/status", "Il servizio non risponde. Controlla che sia avviato, poi riprova."),
    ("**/api/languages", "The service does not answer. Check that it is running, then try again."),
    ("**/vs/loader.js", "L'editor non"),
    ("**/vs/editor/editor.main.js", "L'editor non si carica. Controlla che il servizio sia avviato, poi riprova."),
])  # fmt: skip
def test_a_failed_start_can_be_tried_again(service, broken, error):
    page = service()
    log_in(page)
    page.route(broken, lambda route: route.abort())
    page.reload()
    expect(page.locator("#boot-error")).to_contain_text(error)
    expect(page.locator("#boot-text")).to_be_hidden()
    expect(page.locator("#boot-retry")).to_be_focused()
    expect(page.locator("#login")).to_be_hidden()
    page.unroute(broken)
    page.keyboard.press("Enter")
    page.wait_for_selector(".view-line")


@pytest.mark.parametrize("broken, answer, error", [
    ("**/api/status", {"json": {"error": {"message": "disco guasto"}}}, "disco guasto"),
    ("**/api/languages", {"body": "Bad Gateway"}, "The service does not answer. Check that it is running, then try again."),
])  # fmt: skip
def test_a_refused_start_says_why(service, broken, answer, error):
    """A proxy answers without a message, maybe before there are any texts."""
    page = service()
    log_in(page)
    page.route(broken, lambda route: route.fulfill(status=502, **answer))
    page.reload()
    expect(page.locator("#boot-error")).to_have_text(error)


def test_a_late_error_does_not_look_like_a_failed_start(console):
    console.route("**/api/projects", lambda route: route.fulfill(status=500, json={"error": {"message": "disco guasto"}}))
    console.reload()
    expect(console.locator("#toast")).to_have_text("disco guasto")
    expect(console.locator("#app")).to_be_visible()
    expect(console.locator("#boot")).to_be_hidden()


def test_after_a_wrong_token_it_can_be_written_again(console):
    console.click("#logout")
    enter(console, "sbagliato")  # the button is disabled for a while, and it would lose the focus
    expect(console.locator("#login-error")).to_have_text("token sconosciuto o revocato")
    expect(token_field(console)).to_be_focused()


def test_logging_in_is_sent_once(service):
    page = service()
    held = []
    page.route("**/api/status", held.append)
    token_field(page).fill(management_token(page.data))
    button = page.locator("#login-form button")
    page.keyboard.press("Enter")
    expect(button).to_be_disabled()
    expect(button).to_have_text("Accesso…")
    page.keyboard.press("Enter")
    held[0].abort()
    expect(page.locator("#login-error")).to_have_text("Il servizio non risponde")
    assert len(held) == 1
    expect(button).to_have_text("Entra")
    expect(token_field(page)).to_be_focused()
    page.unroute("**/api/status")
    page.keyboard.press("Enter")
    page.wait_for_selector(".view-line")


def test_long_names_do_not_cover_the_buttons(console, make):
    name = "a" * 63
    make(name)
    console.set_viewport_size({"width": 800, "height": 700})
    console.reload()
    console.click(f"#functions >> text={name}")
    expect(console.locator("#title")).to_have_text(name)
    assert console.evaluate("(() => { const m = document.querySelector('#work'); return m.scrollWidth <= m.clientWidth; })()")
    console.click("#run", trial=True)
    console.click("#publish", trial=True)


def test_function_says_what_is_in_service(console, data, project):
    service = console.locator("#service")
    expect(console.locator("#status")).to_have_text("mai pubblicata")
    console.click("#publish")
    expect(service).to_have_text("non onlineMetti online")
    create_deployment(data, "p", "negozio", {"functions": {"alfa": "1"}, "chains": {}, "variables": None})
    activate(data, "negozio", "1")
    edit(console, "handler.py", "def handler(event, context): return 'nuova'\n")
    console.click("#publish")
    expect(service).to_have_text("Online:1 deployment 1")
    expect(uses(console).locator(".chip")).to_have_text("negozio v1")
    expect(uses(console).get_by_role("link", name="negozio versione 1 della funzione disponibile v2")).to_be_visible()
    console.click("#editor .view-lines")
    console.keyboard.insert_text("mia")
    create_version(data, "negozio", {"functions": {"alfa": "2"}, "chains": {}, "variables": None})
    activate(data, "negozio", "2")
    uses(console).locator(".chip").click()
    expect(console.locator("#deployment-title")).to_have_text("negozio")
    console.click("#functions >> text=alfa")
    expect(uses(console).locator(".chip")).to_have_text("negozio v2")
    expect(uses(console).locator(".uses")).to_have_text("negozio v2aggiornato")
    console.keyboard.press("Escape")
    expect(console.locator("#editor .view-lines")).to_contain_text("mia")
    expect(console.locator("#files .unsaved")).to_have_count(1)
    shutil.rmtree(project / "functions/alfa/versions/2")
    console.click("#open-monitor")
    console.click("#functions >> text=alfa")
    expect(service).to_have_text("non online1 deployment 1")
    expect(uses(console).locator(".uses")).to_have_text("negozio non risponde")


def test_chain_says_what_is_in_service(chain, deploy):
    expect(chain.locator("#latest")).to_contain_text("includila in un deployment")
    deploy()
    chain.click("#open-monitor")
    chain.click("#chains >> text=festa")
    expect(uses(chain).locator(".chip")).to_have_text("d")
    chain.keyboard.press("Escape")
    expect(chain.locator("#latest")).to_have_text("")
    edit_chain(chain, "steps:\n- function: alfa")
    chain.click("#save")
    expect(uses(chain).get_by_role("link", name="d modificata nel progetto")).to_be_visible()


def uses(page):
    """The list of the deployments with what is open, opened if it was not."""
    menu = page.locator("#service-menu")
    page.wait_for_selector("#tabs [role=tab]")  # until the function is open, drawing the page closes the menu
    if not menu.is_visible():
        page.click(".uses-button")
        expect(menu).to_have_attribute("style", re.compile("top"))  # it is in its place
    return menu


def put_in(page):
    uses(page).locator(".put-in").click()


@pytest.fixture
def shop(console, data, project, make, write_chain):
    """The deployment shop answers with 1. In 2 beta is gone, alfa is newer, gamma is added and festa has one more step."""
    make("beta")
    make("gamma")
    for name in ("alfa", "alfa", "beta", "gamma"):
        publish(project, name)
        if name == "alfa":
            draft(project, "handler.py").write_text("def handler(event, context):\n    return 'nuovo'\n")
    for name, text in (("prod", "KEY=segreto-1\nALTRO=segreto-2"), ("prova", "KEY=segreto-3")):
        create_variables(project, name)
        variables_file(project, name).write_text(text)
    old, new = "steps:\n- function: alfa\n", "steps:\n- function: alfa\n- function: gamma\n"
    create_deployment(data, "p", "shop", {"functions": {"alfa": "1", "beta": "1"}, "chains": {"festa": old}, "variables": "prod"})
    activate(data, "shop", "1")
    create_version(data, "shop", {"functions": {"alfa": "2", "gamma": "1"}, "chains": {"festa": new}, "variables": "prod"})
    write_chain("festa", text=new)
    console.reload()
    console.wait_for_selector(".view-line")


def test_project_page_shows_what_it_contains(console, shop, data, project, make, calls):
    make("bozza")
    (project / "chains/rotta.yaml").write_text("steps: [")
    create_variables(project, "guasto")
    variables_file(project, "guasto").write_text("solo-un-segreto")
    create_deployment(data, "p", "fermo", {"functions": {"alfa": "1"}, "chains": {}, "variables": "prova"})
    calls.get(f"{console.base}/shop/alfa")
    console.click("#open-project")

    def check(part, name, *texts):
        row = console.locator(f"#overview-{part} tr", has=console.locator(f"td:first-child .who:text-is('{name}')"))
        for text in texts:
            expect(row).to_contain_text(text)
        return row

    check("deployments", "shop", "1", "2 funzioni, 1 catena", "prod", "1 chiamata", f"{console.base}/shop/")
    check("deployments", "fermo", "Nessuna versione attiva", "non risponde")
    check("functions", "alfa", "alfa v2", "shop v1").get_by_role("img", name="disponibile v2").wait_for()
    check("functions", "bozza", "mai pubblicata", "no")
    check("chains", "festa", "alfa → gamma", "shop").get_by_role("img", name="modificata nel progetto").wait_for()
    check("chains", "rotta", "YAML")
    check("variables", "prod", "2", "shop")
    check("variables", "prova", "1", "solo in versioni non attive")
    check("variables", "guasto", "riga 1")
    expect(console.locator("#project-page")).not_to_contain_text("segreto")

    (project / "functions/beta/versions/1").rename(project / "functions/beta/versions/lost")
    console.click("#open-project")
    check("deployments", "shop", "non risponde: beta")
    check("chains", "festa").get_by_role("link", name="festa", exact=True).click()
    expect(console.locator("#title")).to_have_text("festa")


def test_new_project_starts_with_three_steps(console):
    new_project(console, "nuovo")
    expect(console.locator("#start li")).to_have_count(3)
    expect(console.locator("#overview-functions")).to_be_hidden()
    console.click("#start-upload")
    expect(console.locator("#dialog-title")).to_have_text("Carica zip")
    console.click("#dialog-buttons >> text=Annulla")
    console.click("#start-function")
    console.fill("#dialog-content input", "prima")
    console.click("#dialog-buttons .primary")
    expect(console.locator("#title")).to_have_text("prima")
    console.click("#open-project")
    expect(console.locator("#overview-functions tr")).to_have_count(1)
    expect(console.locator("#overview-deployments")).to_have_text("nessuno")
    expect(console.locator("#start")).to_be_hidden()


def test_address_is_copied_only_where_the_browser_allows(console, shop):
    console.context.grant_permissions(["clipboard-read", "clipboard-write"])
    console.click("#open-project")
    console.click("#overview-deployments [data-tip='address.copy']")
    expect(console.locator("#toast")).to_have_text("Indirizzo copiato")
    assert console.evaluate("navigator.clipboard.readText()") == f"{console.base}/shop/"
    console.add_init_script("Object.defineProperty(Navigator.prototype, 'clipboard', { value: undefined })")
    console.reload()
    expect(console.locator("#overview-deployments")).to_contain_text("/shop/")
    expect(console.locator("[data-tip='address.copy']")).to_have_count(0)


RECEIVED = """
def handler(event, context):
    files = {name: [file.name, file.type, open(file.path).read()] for name, file in event.files.items()}
    body = None if files else event.body.decode()
    type = event.headers.get("content-type", "").split(";")[0]
    return {"method": event.method, "path": event.path, "params": event.params, "type": type, "body": body, "files": files}
"""
TO_COPY = {
    "a": {"method": "GET", "path": "/a b/è'", "params": [["nome", "l'Ada & \"C\""], ["a[0]", "{1,2}"], ["a[0]", "$HOME"]]},
    "b": {"method": "POST", "type": "application/json", "body": "{\"a\": \"l'uno \\\\\\\\ due\\n\",\n \"b\": \"$TOKEN `id` !x %s\"}"},
    "c": {"method": "PUT", "type": "text/plain", "body": "@listino.csv\\'\\\\'\\"},
    "d": {"method": "POST"},
    "e": {"method": "DELETE", "type": "text/plain", "body": ""},
    "f": {
        "method": "POST",
        "type": "multipart/form-data",
        "fields": [["campo", "@listino.csv"], ["campo", "<è = 2;type=x"], ["vuoto", ""]],
        "files": [{"field": "listino", "name": "listino.csv", "type": "text/csv", "base64": "eDt5"}, {"field": "altro", "name": "l'al;tro, \"2\".txt", "type": "", "base64": "eDt5"}],
    },
}


def copied(page):
    """The command that the button copies."""
    page.evaluate("navigator.clipboard.writeText('')")
    page.click("#copy-curl")
    page.wait_for_function("navigator.clipboard.readText()")
    return page.evaluate("navigator.clipboard.readText()")


def test_the_copied_command_sends_what_the_trial_sends(console, deploy, data, project, tmp_path):
    deploy("alfa", RECEIVED, "methods: [GET, POST, PUT, DELETE]")
    for name, test in TO_COPY.items():
        (project / "functions/alfa/tests").mkdir(exist_ok=True)
        (project / f"functions/alfa/tests/{name}.json").write_text(json.dumps(test), encoding="utf-8")
        for file in test.get("files", []):
            (tmp_path / file["name"]).write_text("x;y")
    console.context.grant_permissions(["clipboard-read", "clipboard-write"])
    console.goto(f"{console.base}/console#/p/deployments/d/trial")
    console.reload()
    secret = call_token(data)
    shells = [shell for shell in ("sh", "bash", "zsh", "fish") if shutil.which(shell)]
    for name in (*TO_COPY, ""):
        console.select_option("#deployment-test", name)
        command = copied(console)
        assert secret not in command and '-H "X-LiteFunc-Token: $TOKEN"' in command
        expect(console.locator("#toast")).to_have_text("Comando copiato: legge il token dalla variabile TOKEN")
        with console.expect_response("**/run/alfa**") as trial:
            console.click("#run-deployment")
        expected = trial.value.json()
        assert trial.value.status == 200, expected
        for shell in shells:
            done = subprocess.run([shell, "-c", command], cwd=tmp_path, env={**os.environ, "TOKEN": secret}, capture_output=True, text=True)
            assert json.loads(done.stdout) == expected, (name, shell, command, done.stderr)


def test_the_copied_command_never_reads_files_elsewhere(console, deploy, project):
    """A test can come with the package of someone else."""
    deploy("alfa", yaml="public: true")
    (project / "functions/alfa/tests").mkdir(exist_ok=True)
    wrong = {"method": "POST; id", "type": "multipart/form-data", "files": [{"field": "f", "name": "../../.ssh/id_rsa", "type": "", "base64": ""}]}
    (project / "functions/alfa/tests/a.json").write_text(json.dumps(wrong))
    console.context.grant_permissions(["clipboard-read", "clipboard-write"])
    console.goto(f"{console.base}/console#/p/deployments/d/trial")
    console.reload()
    assert copied(console) == f"curl -X 'POST; id' '{console.base}/d/alfa' \\\n  -F 'f=@id_rsa;type=application/octet-stream'"  # public: no token either
    expect(console.locator("#toast")).to_have_text("Comando copiato")


def test_no_command_for_what_the_address_does_not_answer(report, data, environments):
    button, why = report.locator("#copy-curl"), report.locator("#no-curl")
    create_version(data, "shop", {"functions": {"alfa": "1"}, "chains": {}, "variables": None})
    report.goto(f"{report.base}/console#/p/deployments/shop/trial")
    report.reload()
    report.select_option("#deployment-target", "functions/alfa")
    expect(button).to_be_enabled()
    expect(why).to_be_empty()
    report.select_option("#deployment-target", "functions/report")
    expect(button).to_be_disabled()
    expect(button).to_have_accessible_description("Parte a orario: non ha un indirizzo")
    button.click(force=True)
    expect(report.locator("#toast")).to_be_empty()
    report.select_option("#deployment-version", "2")
    expect(why).to_have_text("All'indirizzo risponde la v1")
    shutil.rmtree(data / "projects/p/functions/alfa/versions/1")
    report.reload()
    report.select_option("#deployment-target", "functions/alfa")
    expect(why).to_contain_text("non risponde: ")
    expect(button).to_be_disabled()
    report.add_init_script("Object.defineProperty(Navigator.prototype, 'clipboard', { value: undefined })")
    report.reload()
    expect(report.locator("#run-deployment")).to_be_visible()
    expect(button).to_be_hidden()
    expect(why).to_be_hidden()


@pytest.mark.parametrize("scheme", ["light", "dark"])
def test_the_parts_of_a_label_are_readable(console, shop, data, scheme):
    """On every page, and also in a row under the mouse: a label must not take its colour and disappear."""
    create_deployment(data, "p", "fermo", {"functions": {"alfa": "1"}, "chains": {}, "variables": "prova"})
    activate(data, "fermo", "1")
    variables_file(data / "projects/p", "prova").unlink()
    console.emulate_media(color_scheme=scheme)
    seen = set()
    pages = ["#/", "#/p", "#/p/functions/alfa/code", "#/p/deployments/shop/versions", "#/p/deployments/shop/activate/2", "#/p/deployments/shop/new-version", "#/p/variables/prod"]
    for address in pages:
        console.goto(f"{console.base}/console{address}")
        console.reload()
        expect(console.locator("main:visible .chip").first).to_be_visible()
        if "/functions/" in address:
            uses(console)
        parts = "main:visible .chip > span:visible, main:visible .access:visible, main:visible .tally:visible"
        for i in range(console.locator(parts).count()):
            where = f"{parts} >> nth={i}"
            part = console.locator(where)
            chip = "xpath=self::*[contains(@class, 'access') or contains(@class, 'tally')] | parent::*[contains(@class, 'chip')]"
            part.locator(chip).first.evaluate("(e) => { e.id = 'measured' }")
            under = "#measured" if "chip" in part.locator(chip).first.get_attribute("class") else "body"
            assert contrast(console, where, "color", "backgroundColor", under=under) >= 4.5, (address, part.get_attribute("class"))
            part.locator(chip).first.evaluate("(e) => { e.removeAttribute('id') }")
            seen |= set(part.get_attribute("class").split())
    assert seen >= {"who", "version", "newer", "was", "now", "added", "removed", "stopped", "access", "tally"}
    console.click("#open-project")
    row = console.locator("#overview-functions tr").first
    chip = row.locator("a.chip").last
    chip.hover()
    colours = [e.evaluate("e => getComputedStyle(e).backgroundColor") for e in (row, chip)]
    assert colours[0] != colours[1]
    expect(chip).not_to_have_css("box-shadow", "none")


def test_long_names_in_the_labels(console, project, make, write_chain, data):
    long = "w" * 63
    make(long)
    publish(project, long)
    publish(project, long)
    create_deployment(data, "p", "d" * 40, {"functions": {long: "1"}, "chains": {}, "variables": None})
    activate(data, "d" * 40, "1")
    create_version(data, "d" * 40, {"functions": {long: "2"}, "chains": {}, "variables": None})
    console.set_viewport_size({"width": 800, "height": 700})
    for address in ("", "/p", f"/p/functions/{long}/code", f"/p/deployments/{'d' * 40}/versions", f"/p/deployments/{'d' * 40}/activate/2"):
        console.goto(f"{console.base}/console#{address or '/'}")
        console.reload()
        expect(console.locator("main:visible .chip").first).to_be_visible()
        assert console.evaluate("document.documentElement.scrollWidth <= innerWidth"), address
        cut = "chips => chips.filter(e => e.checkVisibility() && e.scrollWidth > e.clientWidth + 1).map(e => e.textContent)"
        assert console.locator(".chip").evaluate_all(cut) == [], address


def test_the_log_of_a_deployment_tells_the_two_versions_apart(console, project, deploy, calls):
    """Next to the name there is the version of the function; that of the deployment has its own column."""
    publish(project, "alfa")
    deploy("alfa", "def handler(event, context): return 'due'")
    calls.get(f"{console.base}/d/alfa")
    console.reload()
    console.click("#deployments >> text=d")
    console.click("#deployment-tabs >> text=Log")
    row = console.locator("#deployment-calls tr").first
    expect(row.locator(".chip.functions")).to_have_text("alfa v2")
    expect(row.locator(".chip.deployments")).to_have_text("v1")
    expect(console.locator("#deployment-tab-log th").nth(2)).to_have_text("Deployment")


def test_deployment_page_shows_what_answers(console, shop, project, calls):
    calls.get(f"{console.base}/shop/beta")
    console.click("#deployments >> text=shop")
    card = console.locator("#deployment-service")
    title = console.locator("#deployment-active")
    alfa, beta, festa = (card.locator("tr", has_text=name) for name in ("alfa", "beta", "festa"))
    expect(title).to_have_text("Online v1")
    expect(card).to_contain_text("1 chiamata")
    expect(card.locator(".facts .chip")).to_have_text("prod")
    expect(alfa.get_by_role("img", name="disponibile v2")).to_have_text("v2")
    expect(alfa).to_contain_text(f"{console.base}/shop/alfa")
    expect(festa.get_by_role("img", name="modificata nel progetto")).to_be_visible()
    expect(festa).to_contain_text("solo POST")
    other = console.locator("#deployment-versions tr")
    expect(other).to_have_count(1)
    expect(other.locator(".changes .chip")).to_have_text(["alfa v1 → v2", "− beta", "+ gamma v1", "festa modificata"])
    expect(other.locator("details .chip")).to_have_text(["alfa v2", "gamma v1", "festa", "prod"])

    shutil.rmtree(project / "functions/beta/versions/1")
    (project / "chains/festa.yaml").unlink()
    console.click("#deployments >> text=shop")
    expect(title).to_have_text("Versione 1 attiva ma non tutto risponde")
    expect(beta).to_contain_text("non risponde: la versione")
    expect(festa).to_contain_text("non è più nel progetto")
    variables_file(project, "prod").unlink()
    console.click("#deployments >> text=shop")
    expect(title).to_have_text("Versione 1 attiva ma non risponde")
    expect(card).to_contain_text("le variabili «prod» non esistono")


@pytest.mark.parametrize("after, expected", [
    ({"functions": {"a": "1"}, "chains": {}, "variables": "x"}, ["uguale alla v1"]),
    ({"functions": {"a": "1"}, "chains": {}, "variables": None}, ["Variabili x → nessuna"]),
    ({"functions": {"b": "1"}, "chains": {"a": "steps"}, "variables": "x"}, ["− a", "+ b v1", "+ a"]),
])  # fmt: skip
def test_differences_between_versions(console, after, expected):
    before = {"version": "1", "functions": {"a": "1"}, "chains": {}, "variables": "x"}
    script = """async ([before, after]) => {
        const { changeList, differences } = await import("/console/deployments.js");
        return [...changeList(differences(before, after), before.version).children].map((node) => node.textContent);
    }"""
    assert console.evaluate(script, [before, after]) == expected


def test_deployment_page_with_long_names(console, data, make, project):
    name = "a" * 63
    make(name)
    publish(project, name)
    parts = {"functions": {name: "1"}, "chains": {}, "variables": None}
    create_deployment(data, "p", name, parts)
    activate(data, name, "1")
    create_version(data, name, parts)
    console.set_viewport_size({"width": 800, "height": 700})
    console.goto(f"{console.base}/console#/p/deployments/{name}")
    console.reload()
    assert console.evaluate("(() => { const m = document.querySelector('#deployment-page'); return m.scrollWidth <= m.clientWidth; })()")
    for button in ("#deployment-service [data-tip='address.copy']", "#deployment-service >> text=Prova", *(f"#deployment-versions >> text={x}" for x in ("Prova", "Attiva", "Elimina"))):
        console.click(button, trial=True)


def test_activation_page_shows_the_consequences(console, shop, data, calls):
    calls.get(f"{console.base}/shop/beta")
    console.click("#deployments >> text=shop")
    console.click("#deployment-versions >> text=Attiva")
    page, changes = console.locator("#activation-page"), console.locator("#activation-changes")
    expect(page.locator(".kind")).to_have_text("Deployment shop · p")
    expect(page.locator("h1")).to_have_text("Attiva la versione 2")
    expect(console).to_have_title("shop · p – LiteFunc")
    expect(console.locator("#dialog")).to_be_hidden()
    for panel, version, contents in (("now", "v1", "2 funzioni, 1 catena"), ("next", "v2", "2 funzioni, 1 catena")):
        expect(console.locator(f"#activation-{panel}")).to_contain_text(version)
        expect(console.locator(f"#activation-{panel}")).to_contain_text(contents)
        expect(console.locator(f"#activation-{panel} .chip")).to_have_text("prod")
    expect(console.locator("#activation-warnings li")).to_have_text([
        re.compile("/shop/beta smetterà di rispondere.*1 chiamata"), re.compile("nessuna prova di questa versione: alfa, gamma, festa"),
    ])  # fmt: skip
    expect(changes.locator("tr", has_text="− tolta")).to_contain_text("beta")
    expect(changes.locator("tr", has_text="alfa").first.locator("td:nth-child(n+3):nth-child(-n+4)")).to_have_text(["v1", "v2"])
    expect(changes.locator("tr", has_text="festa")).to_contain_text("alfa → gamma")
    expect(console.locator("#activation-same")).to_have_text("Restano uguali: prod")
    expect(changes.locator(".diff .line")).to_have_count(0)
    changes.locator("summary", has_text="Vedi le modifiche").nth(0).click()
    expect(changes.locator(".diff .added .line")).to_contain_text("nuovo")
    changes.locator("summary", has_text="Vedi le modifiche").nth(1).click()
    expect(changes.locator(".diff .added .line").nth(1)).to_have_text("- function: gamma")
    colours = "[...document.querySelectorAll('#activation-changes .diff .added .line span span')].map((e) => getComputedStyle(e).color).join()"
    before = console.evaluate(colours)
    console.click("#theme")
    console.wait_for_function(f"before => ![before, ''].includes({colours})", arg=before)
    console.wait_for_timeout(300)  # until they are drawn again
    changed = console.evaluate(colours)
    expect(console.locator("#toast")).to_be_hidden()
    console.reload()
    for i in range(2):
        changes.locator("summary", has_text="Vedi le modifiche").nth(i).click()
    expect(changes.locator(".diff .added .line").nth(1)).to_have_text("- function: gamma")
    assert console.evaluate(colours) == changed  # as on a page opened with this theme
    assert active_version(data, "shop") == "1"

    console.reload()  # the address keeps the page
    console.click("#activation-confirm")
    expect(console.locator("#deployment-active")).to_have_text("Online v2")
    expect(console.locator("#toast")).to_have_text("«shop»: attiva la versione 2")
    assert active_version(data, "shop") == "2"
    console.click("#deployment-versions >> text=Attiva")
    expect(console.locator("#activation-warnings")).to_contain_text("alfa torna dalla v2 alla v1")
    console.click("#activation-cancel")
    expect(console.locator("#deployment-page")).to_be_visible()
    assert active_version(data, "shop") == "2"


def test_activation_read_before_another_one_is_refused(console, shop, data):
    create_version(data, "shop", {"functions": {"alfa": "1"}, "chains": {}, "variables": "prova"})
    console.goto(f"{console.base}/console#/p/deployments/shop/activate/3")
    console.reload()
    expect(console.locator("#activation-warnings")).to_contain_text("Variabili che non ci saranno più: ALTRO")
    expect(console.locator("#activation-changes tr", has_text="Variabili")).to_contain_text("prova")
    expect(console.locator("#activation-same")).to_have_text("Restano uguali: alfa v1")
    expect(console.locator("#activation-page")).not_to_contain_text("segreto")
    activate(data, "shop", "2")
    console.click("#activation-confirm")
    expect(console.locator("#toast")).to_contain_text("nel frattempo")
    expect(console.locator("#activation-now")).to_contain_text("v2")
    expect(console.locator("#activation-confirm")).to_be_enabled()
    assert active_version(data, "shop") == "2"


def test_activation_of_what_cannot_answer(console, shop, project):
    shutil.rmtree(project / "functions/gamma/versions/1")
    console.click("#deployments >> text=shop")
    console.click("#deployment-versions >> text=Attiva")
    expect(console.locator("#activation-warnings li").first).to_contain_text("non può rispondere: gamma")
    expect(console.locator("#activation-confirm")).to_be_disabled()
    shutil.rmtree(project / "functions/beta/versions/1")  # now the active one cannot answer either
    console.reload()
    expect(console.locator("#activation-now .error")).to_contain_text("non risponde: beta")


def test_activation_without_the_variables_that_a_function_needs(console, shop, data, project, make):
    for name, strict in (("alfa", "true"), ("gamma", "false")):
        make(name, yaml=f"variables: {{ names: [ALTRO, SERVE], strict: {strict} }}")
        publish(project, name)
    file = variables_file(project, "prod")
    before = file.read_text()
    file.write_text("ALTRO=segreto\nSERVE=segreto")
    create_version(data, "shop", {"functions": {"alfa": "3", "gamma": "2"}, "chains": {}, "variables": "prod"})
    file.write_text("ALTRO=segreto")
    console.goto(f"{console.base}/console#/p/deployments/shop/activate/3")
    console.reload()
    warnings = console.locator("#activation-warnings li")
    expect(warnings.first).to_have_text("«alfa» non può andare online. Variabili che mancano in «prod»: SERVE")
    expect(warnings.filter(has_text="Variabili che servono a «gamma» e non ci sono: SERVE.")).to_have_count(1)
    expect(console.locator("#activation-confirm")).to_be_disabled()
    file.write_text("ALTRO=segreto\nSERVE=segreto")
    console.reload()
    expect(warnings.filter(has_text="SERVE")).to_have_count(0)
    expect(console.locator("#activation-confirm")).to_be_enabled()


def test_activation_when_a_name_changes_kind(console, data, project, make):
    """The address goes on answering: nothing stops."""
    make("beta")
    publish(project, "alfa")
    publish(project, "beta")
    create_deployment(data, "p", "shop", {"functions": {"alfa": "1", "beta": "1"}, "chains": {}, "variables": None})
    activate(data, "shop", "1")
    create_version(data, "shop", {"functions": {"beta": "1"}, "chains": {"alfa": "steps:\n- function: beta"}, "variables": None})
    console.goto(f"{console.base}/console#/p/deployments/shop/activate/2")
    console.reload()
    expect(console.locator("#activation-changes tr", has_text="alfa")).to_have_count(2)
    expect(console.locator("#activation-warnings li")).to_have_text(["Nel log non c'è nessuna prova di questa versione: alfa."])


def test_activation_counts_the_trials_of_this_version(console, shop, data):
    console.goto(f"{console.base}/console#/p/deployments/shop/activate/2")
    console.reload()
    console.click("#activation-try")
    expect(console.locator("#deployment-version")).to_have_value("2")
    console.select_option("#deployment-target", "chains/festa")
    console.click("#run-deployment")  # its steps, alfa and gamma, count too
    expect(console.locator("#deployment-outcome")).to_contain_text("OK 200")
    console.click("#deployment-tabs >> text=Versioni")
    console.click("#deployment-versions >> text=Attiva")
    expect(console.locator("#activation-changes tr", has_text="alfa").first).to_contain_text("OK 200")
    expect(console.locator("#activation-warnings li")).to_have_count(1)  # only beta, which stops answering
    failed = Outcome(500, "x", {}, b"", None, "", 5)
    CallLog(data / "calls.db").add("t", "gamma", "1", time.time() + 1, failed, project="p", deployment="shop", deployment_version="2", test=True)
    console.reload()
    expect(console.locator("#activation-warnings li").nth(1)).to_have_text("Ultima prova fallita: gamma.")
    expect(console.locator("#activation-changes tr", has_text="gamma").first).to_contain_text("Errore 500")


def test_the_trial_runs_what_is_chosen_even_if_pressed_at_once(console, shop):
    console.goto(f"{console.base}/console#/p/deployments/shop")
    console.reload()
    console.click("#deployment-tabs >> text=Prova")
    expect(console.locator("#deployment-target")).to_have_value("functions/alfa")
    held, runs = [], []
    console.route("**/chains/festa", held.append)
    console.on("request", lambda r: runs.append(r.url.split("/run/")[1]) if "/run/" in r.url else None)
    console.select_option("#deployment-target", "chains/festa")
    console.dblclick("#run-deployment")
    console.wait_for_timeout(200)
    held[0].continue_()
    expect(console.locator("#deployment-outcome")).to_contain_text("OK 200")
    console.wait_for_timeout(300)
    assert runs == ["festa"]


def test_the_trial_reads_again_a_choice_it_could_not_read(console, shop):
    console.goto(f"{console.base}/console#/p/deployments/shop")
    console.reload()
    console.click("#deployment-tabs >> text=Prova")
    expect(console.locator("#deployment-target")).to_have_value("functions/alfa")
    console.route("**/chains/festa", lambda route: route.fulfill(status=500, json={"error": {"message": "disco guasto"}}))
    console.select_option("#deployment-target", "chains/festa")
    expect(console.locator("#toast")).to_have_text("disco guasto")
    console.unroute("**/chains/festa")
    with console.expect_request("**/run/*") as sent:
        console.click("#run-deployment")
    assert sent.value.url.endswith("/run/festa")


@pytest.mark.parametrize("version", ["9", "1", "x"])
def test_activation_of_a_missing_or_active_version(console, shop, version):
    console.goto(f"{console.base}/console#/p/deployments/shop/activate/{version}")
    console.reload()
    expect(console.locator("#deployment-active")).to_have_text("Online v1")


def test_project_page_after_the_session_expires(console):
    """What was open comes back, not an empty page."""
    console.click("#editor .view-lines")
    console.keyboard.insert_text("mia")
    expire(console)
    console.click("#open-project")
    log_in_again(console)
    expect(console).to_have_title("alfa · p – LiteFunc")
    expect(console.locator("#editor .view-lines")).to_contain_text("mia")
    console.click("#open-project")
    expect(console.locator("#overview-functions tr")).to_have_count(1)


def test_project_page_never_shows_old_data(console, shop):
    console.click("#open-project")
    expect(console.locator("#overview-deployments")).to_contain_text("v1")
    console.route("**/overview", lambda route: route.abort())
    for again in (lambda: console.click("#open-project"), console.reload):
        again()
        expect(console.locator("#overview-error")).to_have_text("Il servizio non risponde")
        expect(console.locator("#project-title")).to_have_text("p")
        expect(console.locator("#overview")).to_be_hidden()
    console.unroute("**/overview")
    console.click("#open-project")
    expect(console.locator("#overview-deployments")).to_contain_text("v1")
    expect(console.locator("#overview-error")).to_have_text("")


def test_put_a_new_version_in_a_deployment(console, shop, data, calls):
    answer = lambda: calls.get(f"{console.base}/shop/alfa").text()  # noqa: E731
    before = answer()
    put_in(console)
    expect(console.locator("#activation-title")).to_contain_text("versione 3")
    found = yaml.safe_load((data / "deployments/shop/versions/3.yaml").read_text())
    assert found["functions"] == {"alfa": "2", "beta": "1"} and found["variables"] == "prod" and "gamma" not in found["chains"]["festa"]
    assert answer() == before and active_version(data, "shop") == "1"
    console.click("#activation-cancel")
    console.click("#functions >> text=alfa")
    put_in(console)  # the same one again: no duplicates
    expect(console.locator("#activation-title")).to_contain_text("versione 3")
    assert not (data / "deployments/shop/versions/4.yaml").exists()

    with console.expect_response("**/functions/alfa"):  # read before the activation, or the button would rightly go away
        console.click("#functions >> text=alfa")
    expect(console.locator("#service-menu .put-in")).to_have_text("Metti in shop")
    activate(data, "shop", "2")  # by someone else, while this page is open: it already has alfa 2
    put_in(console)
    expect(console.locator("#deployment-page")).to_be_visible()
    assert not (data / "deployments/shop/versions/4.yaml").exists()


def test_put_in_never_goes_back(console, shop, data, project):
    """Someone else has published and activated something newer while this page was open."""
    publish(project, "alfa")
    activate(data, "shop", create_version(data, "shop", {"functions": {"alfa": "3"}, "chains": {}, "variables": None}))
    put_in(console)
    expect(console.locator("#deployment-title")).to_have_text("shop")
    assert not (data / "deployments/shop/versions/4.yaml").exists()


def test_put_in_starts_from_what_is_active_now(console, shop, data):
    third = create_version(data, "shop", {"functions": {"alfa": "1", "gamma": "1"}, "chains": {}, "variables": "prova"})
    activate(data, "shop", third)
    put_in(console)
    expect(console.locator("#activation-title")).to_contain_text("versione 4")
    found = yaml.safe_load((data / "deployments/shop/versions/4.yaml").read_text())
    assert found["functions"] == {"alfa": "2", "gamma": "1"} and found["variables"] == "prova"


def test_chain_put_in_asks_for_what_is_missing(console, shop, data, project):
    open_chain(console, "festa")
    put_in(console)  # it uses gamma, which is not in the active version
    expect(console.locator("#compose-note")).to_have_text("La catena usa anche gamma: è già scelta l'ultima versione.")
    expect(console.locator("[data-function=alfa]")).to_have_value("1")
    expect(console.locator("[data-chain=festa]")).to_have_value("now")
    expect(console.locator("[data-include='functions/gamma']")).to_be_checked()
    expect(console.locator("[data-function=gamma]")).to_have_value("1")
    console.click("#compose-create")
    expect(console.locator("#activation-title")).to_contain_text("versione 3")
    found = yaml.safe_load((data / "deployments/shop/versions/3.yaml").read_text())
    assert found["chains"]["festa"] == (project / "chains/festa.yaml").read_text() and found["functions"]["gamma"] == "1"


def test_publishing_says_who_still_has_the_old_version(console, shop):
    console.click("#publish")
    expect(console.locator("#toast")).to_have_text("«alfa»: creata la versione 3. Chi chiama usa ancora quella di prima.")
    expect(console.locator("#service-menu .put-in")).to_have_count(1)


def test_the_summary_says_what_needs_attention(console, data, project):
    """Its signs say the same as the list, also to who cannot see them."""
    draft(project, "function.yaml").write_text("public: true\n")
    publish(project, "alfa")
    draft(project, "function.yaml").write_text("")
    publish(project, "alfa")
    for name, version, variables in (("aperto", "1", None), ("buono", "2", None), ("rotto", "2", "manca")):
        create_variables(project, "manca") if variables else None
        create_deployment(data, "p", name, {"functions": {"alfa": version}, "chains": {}, "variables": variables})
        activate(data, name, "1")
    variables_file(project, "manca").unlink()
    console.reload()
    summary = console.get_by_role("button", name="3 deployment non risponde: 1 Risponde a chiunque, senza token: 1 da aggiornare: 1")
    expect(summary).to_be_visible()
    summary.click()
    expect(console.locator(".uses > *")).to_have_text(["aperto v1", "Metti in aperto", "buono v2", "aggiornato", "rotto non risponde", ""])
    expect(console.get_by_role("group", name="Deployment online")).to_be_visible()


def test_the_summary_stays_on_one_line(console, data, project):
    """Thirty deployments take as much room as one, and the list stays in the window."""
    publish(project, "alfa")
    publish(project, "alfa")
    for i in range(30):
        create_deployment(data, "p", f"{i:02}-" + "d" * 60, {"functions": {"alfa": "2" if i < 3 else "1"}, "chains": {}, "variables": None})
        activate(data, f"{i:02}-" + "d" * 60, "1")
    for width, height in ((800, 600), (1280, 800)):
        console.set_viewport_size({"width": width, "height": height})
        console.reload()
        expect(console.locator(".uses-button")).to_have_text("30 deployment 27")
        assert console.locator("#service").bounding_box()["height"] < 30
        menu = uses(console)
        box = menu.bounding_box()
        assert box["x"] >= 0 and box["x"] + box["width"] <= width and box["y"] + box["height"] <= height
        assert menu.evaluate("m => m.scrollWidth <= m.clientWidth")
        expect(menu.locator(".chip").first).to_contain_text("03-")
        expect(menu.locator(".chip").last).to_contain_text("02-")


def test_a_double_click_in_the_menu_does_nothing_else(console, shop):
    """The menu closes at the first click: the second would be for the button under it, which opens the files."""
    under = console.locator("#open-files").bounding_box()
    button = uses(console).locator(".put-in")
    box = button.bounding_box()
    x, y = max(under["x"], box["x"]) + 20, max(under["y"], box["y"]) + 5
    assert x < min(under["x"] + under["width"], box["x"] + box["width"]) and y < min(under["y"] + under["height"], box["y"] + box["height"])
    console.mouse.dblclick(x, y)
    expect(console.locator("#activation-title")).to_contain_text("versione 3")
    expect(console.locator("#files-dialog")).to_be_hidden()


def test_put_in_for_each_deployment_that_is_behind(console, shop, data):
    for name, version in (("vecchio", "1"), ("nuovo", "2"), ("rotto", "1")):
        create_deployment(data, "p", name, {"functions": {"alfa": version}, "chains": {}, "variables": "prova" if name == "rotto" else None})
        activate(data, name, "1")
    variables_file(data / "projects/p", "prova").unlink()
    console.reload()
    expect(uses(console).locator(".put-in")).to_have_text(["Metti in rotto", "Metti in shop", "Metti in vecchio"])
    expect(uses(console)).to_contain_text("rotto non risponde")
    console.click("text=Metti in rotto")  # its variables are gone: the service refuses the version, and the user chooses another one
    expect(console.locator("#compose-error")).to_contain_text("prova")
    expect(console.locator("#compose-error")).to_be_focused()
    expect(console.locator("[data-function=alfa]")).to_have_value("2")
    expect(console.locator("#compose-variables option:checked")).to_have_text("prova (non è più nel progetto)")
    with console.expect_response("**/deployments/rotto/versions"):
        console.click("#compose-create")  # nothing chosen: refused again, never without variables in silence
    expect(console.locator("#compose-error")).to_contain_text("prova")
    console.select_option("#compose-variables", "prod")
    console.click("#compose-create")
    expect(console.locator("#activation-title")).to_contain_text("versione 2")
    assert yaml.safe_load((data / "deployments/rotto/versions/2.yaml").read_text())["variables"] == "prod"
    assert active_version(data, "rotto") == "1"


@pytest.fixture
def two(console, data, project, make):
    """The deployments "uno" and "due" answer with beta. alfa is published, and in neither of them."""
    make("beta")
    for name in ("alfa", "beta"):
        publish(project, name)
    for name in ("uno", "due"):
        create_deployment(data, "p", name, {"functions": {"beta": "1"}, "chains": {}, "variables": None})
        activate(data, name, "1")
    console.reload()
    console.wait_for_selector(".view-line")


def versions_of(data, name):
    """The functions of each version of a deployment."""
    files = sorted((data / "deployments" / name / "versions").iterdir())
    return {f.stem: yaml.safe_load(f.read_text())["functions"] for f in files}


def test_put_in_service_without_deployments(console, data, calls):
    button = console.locator("#service .put-in")
    expect(console.locator("#latest")).to_have_text("mai pubblicata")
    expect(button).to_have_count(0)
    console.click("#publish")
    expect(console.locator("#service")).to_have_text("non onlineMetti online")
    button.click()
    expect(console.locator("#compose-title")).to_have_text("Nuovo deployment")
    expect(console.locator("#compose-name")).to_be_focused()
    expect(console.locator("[data-include='functions/alfa']")).to_be_checked()
    expect(console.locator("[data-function=alfa]")).to_have_value("1")
    console.keyboard.type("negozio")
    console.keyboard.press("Enter")
    expect(console.locator("#activation-title")).to_have_text("Attiva la versione 1")
    assert calls.get(f"{console.base}/negozio/alfa").status == 404 and active_version(data, "negozio") is None
    console.click("#activation-confirm")
    expect(console.locator("#deployment-active")).to_have_text("Online v1")
    assert calls.get(f"{console.base}/negozio/alfa").text() == "ciao"
    console.click("#functions >> text=alfa")
    expect(console.locator("#service")).to_have_text("Online:1 deployment")


def test_put_in_service_in_one_of_two(console, two, data, calls):
    console.click("#service .put-in")
    items = console.locator("#service-menu button")
    expect(items).to_have_text(["in due", "in uno", "in un nuovo deployment"])
    items.nth(1).click()
    expect(console.locator("#activation-title")).to_have_text("Attiva la versione 2")
    expect(console.locator("#activation-name")).to_have_text("uno")
    expect(console.locator("#service-menu")).to_be_hidden()
    assert versions_of(data, "uno") == {"1": {"beta": "1"}, "2": {"alfa": "1", "beta": "1"}}
    assert versions_of(data, "due") == {"1": {"beta": "1"}}
    assert calls.get(f"{console.base}/uno/alfa").status == 404 and active_version(data, "uno") == "1"
    console.click("#activation-confirm")
    expect(console.locator("#deployment-active")).to_have_text("Online v2")
    assert calls.get(f"{console.base}/uno/alfa").text() == "ciao" and calls.get(f"{console.base}/due/alfa").status == 404


def test_put_in_service_in_a_new_one(console, two, data):
    console.click("#service .put-in")
    console.click("#service-menu >> text=in un nuovo deployment")
    expect(console.locator("#compose-title")).to_have_text("Nuovo deployment")
    checked = console.locator("#compose-page input:checked")
    assert checked.evaluate_all("boxes => boxes.map((box) => box.dataset.include)") == ["functions/alfa"]
    console.fill("#compose-name", "tre")
    console.click("#compose-create")
    expect(console.locator("#activation-title")).to_have_text("Attiva la versione 1")
    assert versions_of(data, "tre") == {"1": {"alfa": "1"}} and active_version(data, "tre") is None


def test_put_in_service_where_nothing_is_active(console, project, data, make):
    make("beta")
    publish(project, "alfa"), publish(project, "beta"), publish(project, "beta")
    create_deployment(data, "p", "fermo", {"functions": {"beta": "1"}, "chains": {}, "variables": None})
    create_version(data, "fermo", {"functions": {"beta": "2"}, "chains": {}, "variables": None})
    (data / "deployments/fermo/versions/3.yaml").write_text("functions: [")
    console.reload()
    console.wait_for_selector("#tabs [role=tab]")
    console.click("#service .put-in")
    console.click("#service-menu >> text=in fermo")
    expect(console.locator("#compose-title")).to_have_text("Nuova versione di «fermo»")
    expect(console.locator("#compose-about")).to_have_text("Le scelte partono da quelle della versione 2.")
    expect(console.locator("#compose-page input:checked")).to_have_count(2)
    expect(console.locator("#compose-error")).to_be_empty()
    console.click("#compose-create")
    expect(console.locator("#activation-title")).to_have_text("Attiva la versione 4")
    assert yaml.safe_load((data / "deployments/fermo/versions/4.yaml").read_text())["functions"] == {"alfa": "1", "beta": "2"}
    assert active_version(data, "fermo") is None


@pytest.mark.parametrize("where", ["in uno", "in un nuovo deployment"])
def test_put_a_chain_in_service_with_its_functions(console, two, data, project, make, write_chain, calls, where):
    make("bozza")
    publish(project, "alfa")
    write_chain("festa", text="steps:\n- function: beta\n")
    console.reload()
    open_chain(console, "festa")
    edit_chain(console, "steps:\n- function: beta\n- function: alfa\n- function: bozza\n")
    console.click("#service .put-in")
    console.click(f"#service-menu >> text={where}")
    new = where != "in uno"
    expect(console.locator("#compose-title")).to_have_text("Nuovo deployment" if new else "Nuova versione di «uno»")
    names = "alfa, beta" if new else "alfa"
    expect(console.locator("#compose-note")).to_have_text(
        f"La catena usa anche {names}: è già scelta l'ultima versione. La catena usa anche funzioni mai pubblicate: bozza. Pubblicale prima.")
    assert "bozza" in (project / "chains/festa.yaml").read_text()  # saved first
    expect(console.locator("[data-include='chains/festa']")).to_be_checked()
    expect(console.locator("[data-include='functions/alfa']")).to_be_checked()
    expect(console.locator("[data-function=alfa]")).to_have_value("2")
    expect(console.locator("[data-include='functions/bozza']")).to_be_disabled()
    name = "tre" if new else "uno"
    if new:
        console.fill("#compose-name", name)
    console.click("#compose-create")
    expect(console.locator("#compose-error")).to_contain_text("«bozza» non fa parte del deployment")
    expect(console.locator("[data-include='functions/alfa']")).to_be_checked()

    console.click("#compose-cancel")
    open_chain(console, "festa")
    edit_chain(console, "steps:\n- function: beta\n- function: alfa\n")
    console.click("#service .put-in")
    console.click(f"#service-menu >> text={where}")
    expect(console.locator("#compose-note")).to_have_text(f"La catena usa anche {names}: è già scelta l'ultima versione.")
    if new:
        console.fill("#compose-name", name)
    console.click("#compose-create")
    expect(console.locator("#activation-title")).to_be_visible()
    assert list(versions_of(data, name).values())[-1] == {"alfa": "2", "beta": "1"}
    assert calls.post(f"{console.base}/{name}/festa").status == 404
    console.click("#activation-confirm")
    expect(console.locator("#deployment-active")).to_contain_text("Online")
    assert calls.post(f"{console.base}/{name}/festa").status == 200


def test_the_menu_works_from_the_keyboard(console, two, data):
    def press(*keys):
        for key in keys:
            console.keyboard.press(key)

    def expanded():
        """As a screen reader hears it: the browser says it without an attribute."""
        nodes = console.context.new_cdp_session(console).send("Accessibility.getFullAXTree")["nodes"]
        [button] = [n for n in nodes if n["role"]["value"] == "button" and n["name"]["value"] == "Metti online"]
        return {p["name"]: p["value"]["value"] for p in button["properties"]}["expanded"]

    button, menu, focused = console.locator("#service .put-in"), console.locator("#service-menu"), console.locator(":focus")
    button.focus()
    assert expanded() is False
    press("Enter")
    expect(menu).to_be_visible()
    assert expanded() is True
    press("Tab")
    expect(focused).to_have_text("in due")
    press("Tab", "Tab")
    expect(focused).to_have_text("in un nuovo deployment")
    press("Escape")
    expect(menu).to_be_hidden()
    expect(button).to_be_focused()
    press("Enter")
    expect(menu).to_be_visible()
    console.mouse.click(700, 500)
    expect(menu).to_be_hidden()
    button.focus()
    press("Enter")
    expect(menu).to_be_visible()
    console.focus("#open-project")  # past the last item, on the way to another page
    press("Enter")
    expect(console.locator("#project-page")).to_be_visible()
    console.click("#functions >> text=alfa")
    expect(button).to_be_visible()
    expect(menu).to_be_hidden()
    button.focus()
    press("Enter", "Tab", "Tab", "Enter")
    expect(console.locator("#activation-name")).to_have_text("uno")
    assert active_version(data, "uno") == "1"


@pytest.mark.parametrize("scheme", ["light", "dark"])
def test_the_menu_stays_in_the_window(console, project, data, scheme):
    publish(project, "alfa")
    draft(project, "handler.py", "alfa").parent.parent.rename(project / "functions" / ("w" * 63))
    for i in range(30):
        create_deployment(data, "p", f"{i:02}-" + "d" * 60, {"functions": {"w" * 63: "1"}, "chains": {}, "variables": None})
    console.emulate_media(color_scheme=scheme)
    for width, height in ((800, 600), (1280, 800)):
        console.set_viewport_size({"width": width, "height": height})
        console.goto(f"{console.base}/console#/p/functions/{'w' * 63}/code")
        console.reload()
        console.wait_for_selector(".view-line")  # until the function is open, drawing the page closes the menu
        console.click("#service .put-in")
        expect(console.locator("#service-menu button")).to_have_count(31)
        expect(console.locator("#service-menu")).to_have_attribute("style", re.compile("top"))
        menu, button = (console.locator(which).bounding_box() for which in ("#service-menu", "#service .put-in"))
        assert menu["x"] >= 0 and menu["x"] + menu["width"] <= width and menu["y"] + menu["height"] <= height
        assert 0 <= menu["y"] - button["y"] - button["height"] <= 8 and menu["x"] <= button["x"] + 1
        assert console.evaluate("(() => { const m = document.getElementById('service-menu'); return m.scrollWidth <= m.clientWidth })()")
        assert contrast(console, "#service-menu button >> nth=0", "color", "backgroundColor", under="body") >= 4.5
        console.locator("#service-menu button").last.click()
        expect(console.locator("#compose-page")).to_be_visible()


def test_the_menu_outlives_the_return_to_the_window(console, two):
    """The window takes the focus and reads the function again: the item under the pointer must still be there."""
    console.click("#service .put-in")
    console.locator("#service-menu >> text=in uno").hover()
    console.mouse.down()
    with console.expect_response("**/functions/alfa"):
        console.evaluate("() => window.dispatchEvent(new Event('focus'))")
    console.wait_for_timeout(200)
    console.mouse.up()
    expect(console.locator("#activation-name")).to_have_text("uno")


def test_nothing_is_put_in_from_a_page_left_behind(console, shop, data):
    waiting = []
    console.route("**/api/home", waiting.append)
    console.click("#open-home")
    put_in(console)
    waiting[0].continue_()
    expect(console.locator("#home-page")).to_be_visible()
    console.wait_for_timeout(300)
    expect(console.locator("#home-page")).to_be_visible()
    assert not (data / "deployments/shop/versions/3.yaml").exists()


def test_put_in_saves_the_chain_first(console, shop, data, project):
    create_version(data, "shop", {"functions": {"alfa": "1", "gamma": "1"}, "chains": {"festa": "steps:\n- function: alfa\n"}, "variables": "prod"})
    activate(data, "shop", "3")
    open_chain(console, "festa")
    edit_chain(console, "steps:\n- function: gamma\n")
    put_in(console)
    expect(console.locator("#activation-title")).to_contain_text("versione 4")
    saved = (project / "chains/festa.yaml").read_text()
    assert "gamma" in saved and "alfa" not in saved
    assert yaml.safe_load((data / "deployments/shop/versions/4.yaml").read_text())["chains"]["festa"] == saved


def test_console_opens_on_the_home(console, shop, data):
    (data / "projects/sito-nuovo").mkdir()
    shutil.copytree(data / "projects/p", data / "projects/magazzino")
    create_deployment(data, "magazzino", "scorte", {"functions": {"alfa": "1"}, "chains": {}, "variables": "prova"})
    activate(data, "scorte", "1")
    variables_file(data / "projects/magazzino", "prova").unlink()
    console.goto(f"{console.base}/console")
    console.reload()
    expect(console.locator("#home-page")).to_be_visible()
    expect(console).to_have_title("Home – LiteFunc")
    rows = console.locator("#home-projects tr")
    expect(rows).to_have_count(3)
    expect(rows.nth(0)).to_contain_text("scorte v1 non risponde")
    expect(rows.nth(1).locator("td")).to_have_text(["p", "shop v1", "3 funzioni, 1 catena", "0 chiamate"])
    expect(rows.nth(2).locator("td")).to_have_text(["sito-nuovo", "nessuno", "vuoto", "–"])
    rows.nth(0).locator(".chip").click()
    expect(console.locator("#deployment-title")).to_have_text("scorte")
    expect(console.locator("#project-choice")).to_have_value("magazzino")
    console.click("#open-home")
    console.click("#home-projects >> text=sito-nuovo")
    expect(console.locator("#project-title")).to_have_text("sito-nuovo")
    console.reload()  # an address that leads to a page still does
    expect(console.locator("#project-title")).to_have_text("sito-nuovo")


def test_home_keeps_unsaved_work(console, data):
    (data / "projects/altro").mkdir()
    console.click("#editor .view-lines")
    console.keyboard.insert_text("mia")
    console.click("#open-home")
    console.click("#home-projects >> text=altro")
    expect(console.locator("#dialog-title")).to_have_text("Modifiche non salvate")
    console.click("#dialog-buttons >> text=Annulla")
    console.click('#home-projects >> text="p"')  # the open one: nothing to lose, nothing to ask
    expect(console.locator("#project-title")).to_have_text("p")
    console.click("#functions >> text=alfa")
    expect(console.locator("#editor .view-lines")).to_contain_text("mia")


def test_home_never_shows_old_data(console):
    console.click("#open-home")
    expect(console.locator("#home-projects tr")).to_have_count(1)
    console.route("**/api/home", lambda route: route.fulfill(status=500, json={"error": {"message": "disco pieno"}}))
    console.click("#open-home")
    expect(console.locator("#home-error")).to_contain_text("disco pieno")
    expect(console.locator("#home-projects")).to_be_hidden()


def test_home_in_the_narrow_menu(console):
    console.click("#toggle-sidebar")
    console.click("#open-home")
    expect(console.locator("#home-page")).to_be_visible()
    expect(console.locator("#open-home")).to_have_attribute("aria-current", "true")
    expect(console.locator("#open-home")).to_have_attribute("aria-label", "Home")


def test_home_of_a_project_deleted_elsewhere(console, data):
    (data / "projects/altro").mkdir()
    console.click("#open-home")
    expect(console.locator("#home-projects tr")).to_have_count(2)
    (data / "projects/altro").rmdir()
    console.click("#home-projects >> text=altro")
    expect(console.locator("#home-projects tr")).to_have_count(1)
    expect(console.locator("#project-choice")).to_have_value("p")


def test_variables_and_put_in_with_the_keyboard_only(console, shop, data, project):
    def press(*keys):
        for key in keys:
            console.keyboard.press(key)

    focused = console.locator(":focus")
    variables_file(project, "prova").write_text("KEY=segreto-3 # [secret]")
    console.locator("#variables a", has_text="prova").focus()
    press("Enter")
    expect(console.locator("#variables-title")).to_have_text("prova")
    console.locator("#variables-rows [data-field=name]").focus()
    press("Tab", "Enter")  # the hidden value, that opens to be edited
    expect(focused).to_have_value("segreto-3")
    press("ControlOrMeta+a")
    console.keyboard.type("nuovo")
    press("Tab", "Enter")  # the eye
    expect(focused).to_have_attribute("data-field", "value")
    expect(console.locator("#variables-rows")).not_to_contain_text("nuovo")
    press("Tab", "Tab", "Tab", "Tab", "Enter")  # past the eye, the description and the lock, the bin
    expect(focused).to_have_text("Ripristina")
    press("Enter")
    expect(focused).to_have_attribute("aria-label", "Elimina KEY")
    press("Tab", "Enter")
    expect(focused).to_have_attribute("data-field", "name")
    console.keyboard.type("ALTRO")
    press("Tab")
    console.keyboard.type("due")
    press("ControlOrMeta+s")
    expect(console.locator("#toast")).to_contain_text("«prova» salvato")
    assert variables_file(project, "prova").read_text() == "KEY=nuovo # [secret]\nALTRO=due\n"

    console.locator("#functions a", has_text="alfa").focus()
    press("Enter")
    console.locator(".uses-button").focus()
    press("Enter")
    expect(console.locator("#service-menu")).to_be_visible()
    press("Tab", "Tab")
    expect(console.locator(":focus")).to_have_text("Metti in shop")
    press("Enter")
    expect(console.locator("#activation-title")).to_contain_text("versione 3")
    assert active_version(data, "shop") == "1"


@pytest.mark.parametrize("control, title", [(".put-in", "#activation-title"), (".chip", "#deployment-title")])
def test_redrawing_the_header_keeps_the_focus(console, shop, control, title):
    """Coming back to the window reads the function again: Enter must still find the button, or the link, that had the focus."""
    uses(console).locator(control).focus()
    console.evaluate("() => { document.activeElement.dataset.old = ''; window.dispatchEvent(new Event('focus')); }")
    expect(console.locator("[data-old]")).to_have_count(0)
    console.keyboard.press("Enter")
    expect(console.locator(title)).to_contain_text("versione 3" if control == ".put-in" else "shop")


def test_the_focus_comes_back_after_the_work(console, shop, project):
    for button in ("#run", "#publish"):
        console.focus(button)
        console.keyboard.press("Enter")
        expect(console.locator(button)).to_be_enabled()
        expect(console.locator(button)).to_be_focused()
    waiting = []
    console.route("**/functions/alfa/publish", waiting.append)
    draft(project, "handler.py").write_text("def handler(event, context): return 'nuova'\n")
    console.focus("#publish")
    console.keyboard.press("Enter")
    expect(console.locator("#publish")).to_be_disabled()
    console.focus("#open-home")
    waiting[0].continue_()
    expect(console.locator("#publish")).to_be_enabled()
    expect(console.locator("#open-home")).to_be_focused()  # the user has moved on
    console.focus("#publish")
    console.keyboard.press("Enter")
    expect(console.locator("#publish")).to_be_disabled()
    console.click("#open-project")
    console.click("#overview-functions >> text=beta")
    expect(console.locator("#title")).to_have_text("beta")
    waiting[1].continue_()
    expect(console.locator("#toast")).to_contain_text("«alfa»: nulla è cambiato rispetto alla versione 4")
    expect(console.locator("#publish")).not_to_be_focused()  # there it is the button of beta
    console.click("#deployments >> text=shop")
    console.click("#deployment-tabs >> text=Prova")
    console.focus("#run-deployment")
    console.keyboard.press("Enter")
    expect(console.locator("#deployment-outcome")).to_contain_text("OK 200")
    expect(console.locator("#run-deployment")).to_be_focused()


@pytest.mark.parametrize("key", ["Tab", "Shift+Tab"])
def test_the_menu_never_covers_the_focus(console, make, key):
    for number in range(40):
        make(f"funzione-{number:02}", "def handler(event, context): return 1")
    console.reload()
    console.wait_for_selector(".view-line")
    items = console.locator("#functions li [data-id]")
    expect(items).to_have_count(41)
    (items.first if key == "Tab" else items.last).focus()
    covered = """() => { const e = document.activeElement, b = e.getBoundingClientRect();
        return e.closest('#functions') && [b.top + 2, b.bottom - 2].some((y) => !e.contains(document.elementFromPoint(b.left + b.width / 2, y))) ? e.textContent : '' }"""
    found = [console.evaluate(covered)]
    for _ in range(39):
        console.keyboard.press(key)
        found.append(console.evaluate(covered))
    assert [name for name in found if name] == []


def test_the_click_that_comes_back_to_the_window(console, shop):
    """The window takes the focus and reads the function again while the button is still pressed."""
    uses(console).locator(".put-in").hover()
    console.mouse.down()
    with console.expect_response("**/functions/alfa"):
        console.evaluate("() => window.dispatchEvent(new Event('focus'))")
    console.wait_for_timeout(200)
    console.mouse.up()
    expect(console.locator("#activation-title")).to_contain_text("versione 3")


@pytest.mark.parametrize("address", ["functions/alfa/code", "chains/festa/test", "variables/prod"])
def test_coming_back_to_the_window_keeps_what_can_be_clicked(console, shop, address):
    """When nothing changed. One made again while it is pressed would lose the click."""
    console.goto(f"{console.base}/console#/p/{address}")
    console.reload()
    expect(console.locator("#title:visible, #variables-title:visible")).to_have_text(address.split("/")[1])
    console.wait_for_load_state("networkidle")
    controls = "[...document.querySelectorAll('main :is(a, button, select, input)')].filter((c) => c.checkVisibility())"
    assert console.evaluate(f"() => {{ const found = {controls}; for (const c of found) c.seen = true; return found.length; }}") > 5
    with console.expect_response(f"**/{'/'.join(address.split('/')[:2])}"):
        console.evaluate("() => window.dispatchEvent(new Event('focus'))")
    console.wait_for_load_state("networkidle")
    console.wait_for_timeout(200)
    assert console.evaluate(f"() => {controls}.filter((c) => !c.seen).map((c) => c.closest('[id]').id + ': ' + c.textContent)") == []


def test_saving_from_a_field_keeps_the_place(console, prod):
    console.click("#variables-rows .delete-row >> nth=0")
    field(console, 2, "description").click()
    console.keyboard.type("Uno")
    with console.expect_response(lambda r: r.request.method == "PUT"):
        console.keyboard.press("ControlOrMeta+s")
    expect(console.locator("#variables-rows tr")).to_have_count(2)
    expect(field(console, 1, "description")).to_be_focused()
    console.keyboard.press("End")
    console.keyboard.type(" e due")
    expect(field(console, 1, "description")).to_have_value("Uno e due")
    console.click("#add-variable")
    with console.expect_response(lambda r: r.request.method == "PUT"):
        console.keyboard.press("ControlOrMeta+s")
    expect(field(console, 1, "value")).to_have_text("vuoto")
    console.keyboard.type("NUOVA")  # the empty row is still there
    expect(field(console, 2, "name")).to_have_value("NUOVA")


@pytest.mark.parametrize("broken", [None, b"# perch\xe9\nsteps:\n- function: alfa\n"])
def test_put_in_never_drops_a_chain(console, shop, data, project, broken):
    console.click("#chains >> text=festa")
    expect(console.locator(".uses-button")).to_be_visible()
    file = project / "chains/festa.yaml"
    file.write_bytes(broken) if broken else file.unlink()
    put_in(console)
    expect(console.locator("#toast")).to_contain_text("«festa»")
    expect(console.locator("#work")).to_be_visible()
    assert not (data / "deployments/shop/versions/3.yaml").exists()


def test_put_in_through_the_page_makes_no_duplicates(console, shop, data):
    open_chain(console, "festa")
    for press in (console.dblclick, console.click):
        uses(console)
        press("#service-menu .put-in")
        include(console, "gamma", "1")
        console.click("#compose-create")
        expect(console.locator("#activation-title")).to_contain_text("versione 3")
        console.wait_for_timeout(400)  # the second of the two clicks does not open the page again
        expect(console.locator("#activation-page")).to_be_visible()
        console.click("#activation-cancel")
        open_chain(console, "festa")
    assert not (data / "deployments/shop/versions/4.yaml").exists()


def test_put_in_waits_for_the_publication(console, shop):
    waiting = []
    console.route("**/functions/alfa/publish", waiting.append)
    expect(console.locator("#service-menu .put-in")).to_be_enabled()
    with console.expect_request("**/functions/alfa/publish"):
        console.click("#publish")
    expect(console.locator("#service-menu .put-in")).to_be_disabled()  # it would take the version before the new one
    waiting[0].continue_()
    expect(uses(console).get_by_role("img", name="disponibile v3")).to_be_visible()
    expect(console.locator("#service-menu .put-in")).to_be_enabled()


def test_slow_home_does_not_replace_what_was_opened(console):
    waiting = []
    console.route("**/api/home", waiting.append)
    console.goto(f"{console.base}/console")
    with console.expect_request("**/api/home"):
        console.reload()
    console.click("#functions >> text=alfa")
    console.wait_for_timeout(300)
    with console.expect_response("**/api/home"):
        waiting[-1].continue_()
    console.wait_for_timeout(300)
    expect(console.locator("#title")).to_be_visible()
    expect(console).to_have_url(re.compile("#/p/functions/alfa/code$"))


# ---------- addresses and Back ----------


def at(page, address, shown):
    """The page that is shown and the address agree."""
    expect(page.locator("main:visible")).to_have_id(shown)
    expect(page).to_have_url(f"{page.base}/console#{address}")


def history(page):
    """What the browser lists for Back and Forward: the addresses with their titles, and the place we are at."""
    found = page.context.new_cdp_session(page).send("Page.getNavigationHistory")
    return [(entry["url"].partition("#")[2], entry["title"].removesuffix(" – LiteFunc")) for entry in found["entries"]], found["currentIndex"]


def write_address(page, address):
    page.evaluate("address => { location.hash = address }", address)


def type_in_editor(page, text):
    page.click("#editor .view-lines")
    page.keyboard.insert_text(text)


def hold(page, url):
    """Stops the requests to an address of the service. Returns those that arrived: each one goes on with `continue_`."""
    waiting = []
    page.route(url, waiting.append)
    return waiting


def test_back_and_forward(console, shop):
    console.click("#open-home")
    at(console, "/", "home-page")
    console.click("#functions >> text=alfa")
    section(console, "Log")
    at(console, "/p/functions/alfa/log", "work")
    console.click("#deployments >> text=shop")
    at(console, "/p/deployments/shop/versions", "deployment-page")
    open_settings(console)
    pages = [("/", "home-page"), ("/p/functions/alfa/log", "work"), ("/p/deployments/shop/versions", "deployment-page"), ("settings", "settings")]
    titles = ["Home", "alfa · p", "shop · p", "Impostazioni e manutenzione"]
    entries, place = history(console)
    assert entries[-4:] == [(address, title) for (address, _), title in zip(pages, titles, strict=True)] and place == len(entries) - 1  # a tab is not a step

    menu = console.locator("#functions li").first.element_handle()
    for page in pages[-2::-1]:
        console.go_back()
        at(console, *page)
    for page in pages[1:]:
        console.go_forward()
        at(console, *page)
    assert history(console) == (entries, place)
    assert menu.evaluate("item => item.isConnected")  # the menu was not made again
    console.click("#open-settings")  # what is already open is read again, and is not another step
    expect(console.locator("#unused-state")).not_to_be_empty()
    assert history(console) == (entries, place)


@pytest.mark.parametrize("work", ["settings", "function", "variables", "project"])
def test_back_with_unsaved_edits(console, shop, data, work):
    """Cancel stays, as many times as it is chosen, and Discard goes."""
    (data / "projects/altro/functions").mkdir(parents=True)
    shutil.copytree(data / "projects/p/functions/beta", data / "projects/altro/functions/sola")
    console.reload()
    console.wait_for_selector(".view-line")
    if work == "settings":
        console.click("#open-monitor")
        open_settings(console)
        console.fill("#server-name", "da salvare")
        before, here = ("monitor", "monitor"), ("settings", "settings")
    elif work == "function":
        console.click("#functions >> text=beta")
        at(console, "/p/functions/beta/code", "work")
        console.click("#functions >> text=alfa")
        at(console, "/p/functions/alfa/code", "work")
        type_in_editor(console, "da salvare")
        before, here = ("/p/functions/beta/code", "work"), ("/p/functions/alfa/code", "work")
    elif work == "variables":
        console.click("#variables >> text=prova")
        console.click("#variables >> text=prod")
        expect(console.locator("#variables-title")).to_have_text("prod")
        console.locator("#variables-rows [data-field=name]").first.fill("DA_SALVARE")
        before, here = ("/p/variables/prova", "variables-page"), ("/p/variables/prod", "variables-page")
    else:
        console.select_option("#project-choice", "altro")
        console.click("#functions >> text=sola")
        at(console, "/altro/functions/sola/code", "work")
        console.select_option("#project-choice", "p")
        console.click("#functions >> text=alfa")
        at(console, "/p/functions/alfa/code", "work")
        type_in_editor(console, "da salvare")
        console.click("#open-monitor")  # the function stays open behind
        at(console, "monitor", "monitor")
        console.go_back()
        at(console, "/p/functions/alfa/code", "work")
        expect(console.locator("#dialog")).to_be_hidden()
        console.go_back()
        at(console, "/p", "project-page")
        before, here = ("/altro/functions/sola/code", "work"), ("/p", "project-page")

    for stop in ("Escape", "Annulla"):
        console.go_back()
        expect(console.locator("#dialog-title")).to_have_text("Modifiche non salvate")
        console.keyboard.press("Escape") if stop == "Escape" else console.click(f"#dialog-buttons >> text={stop}")
        expect(console.locator("#dialog")).to_be_hidden()
        at(console, *here)
        expect(console.locator("#project-choice")).to_have_value("p")
    if work == "settings":
        expect(console.locator("#server-name")).to_have_value("da salvare")
    elif work == "function":
        expect(console.locator("#editor .view-lines")).to_contain_text("da salvare")
    elif work == "variables":
        expect(console.locator("#variables-rows [data-field=name]").first).to_have_value("DA_SALVARE")
    console.go_back()
    console.click("#dialog-buttons >> text=Scarta")
    at(console, *before)
    expect(console.locator("#project-choice")).to_have_value("altro" if work == "project" else "p")
    if work != "settings":
        title = "#variables-title" if work == "variables" else "#title"
        expect(console.locator(title)).to_have_text({"function": "beta", "variables": "prova", "project": "sola"}[work])
    assert console.evaluate("() => dispatchEvent(new Event('beforeunload', {cancelable: true}))")  # nothing is left to lose


def test_back_saves_what_it_leaves(console, shop, project):
    console.click("#functions >> text=beta")
    at(console, "/p/functions/beta/code", "work")
    console.click("#functions >> text=alfa")
    at(console, "/p/functions/alfa/code", "work")
    section(console, "Impostazioni")
    console.fill("#timeout", "0")
    section(console, "Test")
    console.go_back()
    console.click("#dialog-buttons >> text=Salva")  # it is not valid: the page shows where, and so does the address
    expect(console.locator("#timeout")).to_be_focused()
    at(console, "/p/functions/alfa/settings", "work")
    console.fill("#timeout", "12")
    console.route("**/alfa/settings", lambda route: route.fulfill(status=503, json={"error": {"message": "più tardi"}}))
    console.go_back()
    console.click("#dialog-buttons >> text=Salva")
    expect(console.locator("#toast")).to_have_text("più tardi")
    at(console, "/p/functions/alfa/settings", "work")
    expect(console.locator("#timeout")).to_have_value("12")
    console.unroute("**/alfa/settings")
    console.go_back()  # still to where it went before
    console.click("#dialog-buttons >> text=Salva")
    at(console, "/p/functions/beta/code", "work")
    expect(console.locator("#title")).to_have_text("beta")
    assert "timeout: 12" in draft(project, "function.yaml").read_text()


@pytest.mark.parametrize("where", ["here", "elsewhere"])
def test_back_to_something_deleted(console, project, make, where):
    make("beta")
    console.reload()
    console.click("#open-home")
    console.click("#functions >> text=beta")
    at(console, "/p/functions/beta/code", "work")
    if where == "here":
        more(console, "#delete")
        confirm(console)
        at(console, "/p", "project-page")
    else:
        console.click("#functions >> text=alfa")
        at(console, "/p/functions/alfa/code", "work")
        shutil.rmtree(project / "functions/beta")  # the menu still has it
    console.click("#open-monitor")
    at(console, "monitor", "monitor")
    console.go_back()
    if where == "elsewhere":
        at(console, "/p/functions/alfa/code", "work")
        console.go_back()
        expect(console.locator("#toast")).to_contain_text("beta")
    at(console, "/p", "project-page")
    expect(console.locator("#functions li")).to_have_text(["alfa"])
    addresses = lambda: [address for address, _ in history(console)[0]]  # noqa: E731
    expect(console.locator("#project-title")).to_have_text("p")
    assert "/p/functions/beta/code" not in addresses()
    console.go_back()  # it is not a trap
    at(console, "/", "home-page")


def test_back_closes_a_dialog(console, project, shop):
    console.click("#open-monitor")
    at(console, "monitor", "monitor")
    console.click("#new-function")
    console.fill("#dialog-content input", "nuova")
    console.go_back()
    expect(console.locator("#dialog")).to_be_hidden()
    at(console, "/p/functions/alfa/code", "work")
    assert not (project / "functions/nuova").exists()

    console.click("#deployments >> text=shop")
    console.click("#functions >> text=gamma")
    at(console, "/p/functions/gamma/code", "work")
    console.click("#service .put-in")  # a menu, too
    expect(console.locator("#service-menu")).to_be_visible()
    console.go_back()
    at(console, "/p/deployments/shop/versions", "deployment-page")
    expect(console.locator("#service-menu")).to_be_hidden()

    templates = hold(console, "**/api/templates")
    with console.expect_request("**/api/templates"):
        console.click("#new-function")
    console.go_back()
    templates[0].continue_()  # the dialog was not open yet: it does not open on the page that is being left
    at(console, "/p/functions/alfa/code", "work")
    expect(console.locator("#dialog")).to_be_hidden()

    console.route("**/api/libraries/unused", lambda route: route.fulfill(json={"bytes": 5_000_000}))
    open_settings(console)
    console.fill("#server-name", "da salvare")
    console.click("#clean-libraries")
    expect(console.locator("#dialog-title")).to_contain_text("librerie")
    console.go_back()  # another question takes the place of this one
    expect(console.locator("#dialog-title")).to_have_text("Modifiche non salvate")
    console.click("#dialog-buttons >> text=Annulla")
    expect(console.locator("#dialog")).to_be_hidden()
    at(console, "settings", "settings")
    console.go_back()
    console.click("#dialog-buttons >> text=Scarta")
    at(console, "/p/functions/alfa/code", "work")


def test_an_address_written_by_hand(console, shop, data):
    (data / "projects/altro").mkdir()
    console.click("#open-monitor")
    at(console, "monitor", "monitor")
    for written, address, shown in (
        ("/p/deployments/shop", "/p/deployments/shop/versions", "deployment-page"),
        ("/p/functions/alfa", "/p/functions/alfa/code", "work"),
        ("/p/functions/alfa/versions", "/p/functions/alfa/versions", "work"),
        ("/p/functions/alfa/nowhere", "/p/functions/alfa/versions", "work"),
        ("/p/chains/festa/settings", "/p/chains/festa/code", "work"),
        ("/p/variables/prod", "/p/variables/prod", "variables-page"),
        ("/p/deployments/shop/activate/2", "/p/deployments/shop/activate/2", "activation-page"),
        ("/p/deployments/shop/activate/1", "/p/deployments/shop/versions", "deployment-page"),  # it is already active
        ("/p/deployments/shop/new-version", "/p/deployments/shop/new-version", "compose-page"),
        ("/p/new-deployment", "/p/new-deployment", "compose-page"),
        ("/p/functions/gone/log", "/p", "project-page"),
        ("/altro", "/altro", "project-page"),
        ("/gone/functions/alfa", "/", "home-page"),
        ("tokens/new", "tokens/new", "new-token"),
        ("activity", "activity", "activity"),
        ("nothing", "/", "home-page"),
        ("templates", "templates", "templates"),
        ("", "/", "home-page"),
    ):
        write_address(console, written)
        at(console, address, shown)
        places, place = history(console)
        assert place == len(places) - 1
        console.go_back()  # one step, whatever the address has become
        at(console, "monitor", "monitor")


def test_a_tag_does_not_hide_an_address(console, make):
    make("beta", yaml="tags: [uno]\n")
    console.reload()
    console.click("#functions >> text=beta")
    at(console, "/p/functions/beta/code", "work")
    console.click("#tag-filter >> text=uno")
    expect(console.locator("#functions li")).to_have_text(["beta"])
    console.go_back()
    at(console, "/p/functions/alfa/code", "work")
    expect(console.locator("#functions li")).to_have_count(2)


def test_back_after_creating_a_version(console, shop):
    console.click("#open-monitor")
    at(console, "monitor", "monitor")
    console.click("#new-deployment")
    console.fill("#compose-name", "negozio")
    include(console, "alfa", "1")
    console.click("#compose-create")
    at(console, "/p/deployments/negozio/activate/1", "activation-page")
    console.go_back()  # not to the form, which has already been sent
    at(console, "/p/deployments/negozio/versions", "deployment-page")
    console.go_back()
    at(console, "monitor", "monitor")
    console.go_forward()
    at(console, "/p/deployments/negozio/versions", "deployment-page")

    compose(console, "shop")
    console.uncheck("[data-include='functions/beta']")
    console.click("#compose-create")
    at(console, "/p/deployments/shop/activate/3", "activation-page")
    console.go_back()
    at(console, "/p/deployments/shop/versions", "deployment-page")


def test_back_after_activating(console, shop, data):
    """Back leaves the deployment at once: neither the form nor the page to activate are still there to be crossed."""
    console.click("#open-monitor")
    at(console, "monitor", "monitor")
    compose(console, "shop")
    console.uncheck("[data-include='functions/beta']")
    console.click("#compose-create")
    at(console, "/p/deployments/shop/activate/3", "activation-page")
    console.click("#activation-confirm")
    expect(console.locator("#toast")).to_contain_text("versione 3")
    at(console, "/p/deployments/shop/versions", "deployment-page")
    console.go_back()
    at(console, "monitor", "monitor")

    console.click("#functions >> text=alfa")  # from a page that is not the deployment
    at(console, "/p/functions/alfa/code", "work")
    write_address(console, "/p/deployments/shop/activate/1")
    at(console, "/p/deployments/shop/activate/1", "activation-page")
    console.click("#activation-confirm")
    at(console, "/p/deployments/shop/versions", "deployment-page")
    console.go_back()
    at(console, "/p/functions/alfa/code", "work")
    assert active_version(data, "shop") == "1"


def test_activating_when_the_browser_forgot_the_step_before(console, shop, data):
    """It keeps only the latest steps: going back does nothing then, and the console must not wait for it."""
    console.click("#deployments >> text=shop")
    console.click("#deployment-versions >> text=Attiva")
    at(console, "/p/deployments/shop/activate/2", "activation-page")
    console.evaluate("history.back = () => {}")
    console.click("#activation-confirm")
    expect(console.locator("#toast")).to_contain_text("versione 2")
    at(console, "/p/deployments/shop/versions", "deployment-page")
    console.click("#open-monitor")
    at(console, "monitor", "monitor")


def test_back_while_activating(console, shop, data):
    """The version is activated, and the page is the one that the user has gone back to."""
    console.click("#deployments >> text=shop")
    at(console, "/p/deployments/shop/versions", "deployment-page")
    console.click("#functions >> text=alfa")  # the step before this one is the deployment too
    at(console, "/p/functions/alfa/code", "work")
    console.click("#deployments >> text=shop")
    console.click("#deployment-versions >> text=Attiva")
    at(console, "/p/deployments/shop/activate/2", "activation-page")
    held = hold(console, "**/deployments/shop/activate")
    with console.expect_request("**/deployments/shop/activate"):
        console.click("#activation-confirm")
    console.evaluate("history.go(-2)")
    expect(console).to_have_url(f"{console.base}/console#/p/functions/alfa/code")
    held[0].continue_()
    expect(console.locator("#toast")).to_contain_text("versione 2")
    at(console, "/p/functions/alfa/code", "work")
    assert active_version(data, "shop") == "2"


def test_back_after_not_activating(console, shop):
    console.click("#open-monitor")
    at(console, "monitor", "monitor")
    console.click("#deployments >> text=shop")
    console.click("#deployment-versions >> text=Attiva")
    at(console, "/p/deployments/shop/activate/2", "activation-page")
    console.click("#activation-cancel")
    at(console, "/p/deployments/shop/versions", "deployment-page")
    console.go_back()
    at(console, "monitor", "monitor")


def test_back_after_deleting_what_was_opened_from_the_project(console, make):
    make("beta")
    console.reload()
    console.click("#open-monitor")
    at(console, "monitor", "monitor")
    console.click("#open-project")
    at(console, "/p", "project-page")
    console.click("#functions >> text=beta")
    at(console, "/p/functions/beta/code", "work")
    more(console, "#delete")
    confirm(console)
    at(console, "/p", "project-page")
    console.go_back()
    at(console, "monitor", "monitor")


def test_the_titles_of_the_history_belong_to_their_pages(console, project, data):
    shutil.copytree(project, data / "projects/altro")
    console.reload()
    at(console, "/p/functions/alfa/code", "work")
    expect(console).to_have_title("alfa · p – LiteFunc")
    console.select_option("#project-choice", "altro")
    at(console, "/altro", "project-page")
    expect(console).to_have_title("altro – LiteFunc")
    assert dict(history(console)[0])["/p/functions/alfa/code"] == "alfa · p"


@pytest.mark.parametrize("work", ["save", "create"])
def test_back_before_an_answer_says_what_was_not_done(console, project, make, work):
    """The dialog about a page that is being left does not appear: what it had to say must not get lost."""
    console.click("#open-home")
    at(console, "/", "home-page")
    console.click("#functions >> text=alfa")
    at(console, "/p/functions/alfa/code", "work")
    if work == "save":
        type_in_editor(console, "da salvare ")
        draft(project, "handler.py").write_text("altrove\n")
        held = hold(console, "**/files/handler.py")
        with console.expect_request("**/files/handler.py"):
            console.keyboard.press("ControlOrMeta+s")
        said = "Hai cambiato pagina prima di rispondere a «Quale copia tenere?»: l'operazione si è fermata."
    else:
        held = hold(console, "**/projects/p/functions")
        console.click("#new-function")
        console.fill("#dialog-content input", "alfa")
        with console.expect_request("**/projects/p/functions"):
            confirm(console)
        said = re.compile("esiste già")
    console.evaluate("history.back()")
    expect(console).to_have_url(f"{console.base}/console#/")
    held[0].continue_()
    expect(console.locator("#toast")).to_have_text(said)
    at(console, "/", "home-page")
    expect(console.locator("#dialog")).to_be_hidden()
    if work == "save":
        assert draft(project, "handler.py").read_text() == "altrove\n"


def test_an_error_after_the_page_has_opened_leaves_it_there(console, make):
    make("beta")
    console.reload()
    console.click("#functions >> text=beta")
    at(console, "/p/functions/beta/code", "work")
    console.route("**/alfa/files/handler.py", lambda route: route.fulfill(status=500, json={"error": {"message": "guasto"}}))
    console.go_back()
    expect(console.locator("#toast")).to_have_text("guasto")
    at(console, "/p/functions/alfa/code", "work")
    expect(console.locator("#title")).to_have_text("alfa")


def test_back_closes_a_menu(console, project):
    console.click("#open-project")
    at(console, "/p", "project-page")
    console.click("#functions >> text=alfa")
    at(console, "/p/functions/alfa/code", "work")
    console.click("#more")
    expect(console.locator("#more-menu")).to_be_visible()
    console.go_back()
    at(console, "/p", "project-page")
    console.go_forward()
    at(console, "/p/functions/alfa/code", "work")
    expect(console.locator("#more-menu")).to_be_hidden()


def test_a_start_without_the_projects_can_be_used(console):
    """There is a page, a message says why the menu is empty, and the dialogs open."""
    console.route("**/api/projects", lambda route: route.abort())
    console.reload()
    expect(console.locator("#home-page")).to_be_visible()
    expect(console.locator("#toast")).to_have_text("Il servizio non risponde")
    console.click("#new-project")
    expect(console.locator("#dialog-title")).to_have_text("Nuovo progetto")
    console.keyboard.press("Escape")
    console.unroute("**/api/projects")
    console.click("#home-projects >> text=p")
    at(console, "/p", "project-page")
    expect(console.locator("#functions li")).to_have_text(["alfa"])


def test_the_dashboard_keeps_its_period(console):
    console.click("#open-dashboard")
    at(console, "dashboard", "dashboard")
    console.select_option("#period", "7")
    at(console, "dashboard?days=7", "dashboard")
    console.check("#with-tests")
    at(console, "dashboard?days=7&tests=1", "dashboard")
    expect(console.locator("#chart .band")).to_have_count(7)

    def check(days, tests):
        expect(console.locator("#chart .band")).to_have_count({"1": 24}.get(days, int(days)))
        expect(console.locator("#period")).to_have_value(days)
        expect(console.locator("#with-tests")).to_be_checked(checked=tests)

    console.reload()
    check("7", True)
    console.click("#open-home")
    at(console, "/", "home-page")
    for address, days, tests in (("dashboard?days=30", "30", False), ("dashboard", "1", False)):
        write_address(console, address)
        at(console, address, "dashboard")
        check(days, tests)
    write_address(console, "dashboard?days=99&tests=no")
    at(console, "dashboard", "dashboard")
    check("1", False)
    for _ in range(3):
        console.go_back()
        at(console, console.url.partition("#")[2], "dashboard" if "dashboard" in console.url else "home-page")
    at(console, "/", "home-page")
    console.go_back()
    at(console, "dashboard?days=7&tests=1", "dashboard")
    check("7", True)
    console.go_back()  # the choices were not steps
    at(console, "/p/functions/alfa/code", "work")


def test_the_editor_suggests_the_module(console, project):
    shown = console.locator(".suggest-widget.visible .monaco-list-row")

    def write(text):
        """Key by key: the suggestions come by themselves."""
        console.click("#editor .view-lines")
        console.keyboard.press("ControlOrMeta+a")
        console.keyboard.press("Backspace")
        console.keyboard.type(text)

    write("from litefunc import Resp")
    expect(shown).to_have_count(1)
    expect(shown).to_contain_text("una risposta con stato")
    console.keyboard.press("Enter")
    console.keyboard.type("\n\nevent.pa")
    expect(shown.locator(".label-name")).to_have_text(["param", "params", "path"])
    console.keyboard.press("Enter")
    console.keyboard.type("day")  # in the place to fill
    console.keyboard.press("End")
    console.keyboard.type("\ncontext.last")
    expect(shown.locator(".label-name")).to_have_text(["last_attempt"])
    console.keyboard.press("Enter")
    console.keyboard.type("\nFailure\nResp")  # the first has not been imported
    expect(shown.locator(".label-name")).to_have_text(["Response"])
    console.keyboard.press("Enter")
    console.keyboard.type("1")
    console.keyboard.press("Tab")
    console.keyboard.type("201")
    console.click("#save")
    expect(console.locator("#toast")).to_have_text("Bozza salvata")
    assert draft(project, "handler.py").read_text() == 'from litefunc import Response\n\nevent.param("day")\ncontext.last_attempt\nFailure\nResponse(1, status=201)'


def test_the_dashboard_of_every_project(console, project, make, deploy, calls, data):
    make("beta")
    publish(project, "beta")
    deploy("beta")
    calls.get(f"{console.base}/d/beta")
    shutil.copytree(project, data / "projects/altro")
    create_deployment(data, "altro", "e", {"functions": {"beta": "1"}, "chains": {}, "variables": None})
    activate(data, "e", "1")
    for _ in range(2):
        calls.get(f"{console.base}/e/beta")
    console.reload()
    console.click("#open-dashboard")
    rows = console.locator("#stats-functions tr")
    expect(rows.locator("td:nth-child(-n+4)")).to_have_text(["beta", "altro", "e", "2", "beta", "p", "d", "1"])
    console.select_option("#dashboard-project", "p")
    at(console, "dashboard?project=p", "dashboard")
    expect(rows).to_have_count(1)
    expect(console.locator("#total-calls")).to_have_text("1")
    expect(rows.locator(".of-project")).to_be_hidden()
    console.reload()
    expect(console.locator("#dashboard-project")).to_have_value("p")
    expect(rows).to_have_count(1)
    console.select_option("#dashboard-project", "")
    expect(rows).to_have_count(2)
    rows.first.locator("a").click()  # in the other project
    at(console, "/altro/functions/beta/log", "work")
    expect(console.locator("#project-choice")).to_have_value("altro")
    write_address(console, "dashboard?project=sparito")
    at(console, "dashboard", "dashboard")
    expect(rows).to_have_count(2)


def test_address_after_the_session_expires(console, make):
    make("beta")
    console.reload()
    console.click("#functions >> text=beta")
    at(console, "/p/functions/beta/code", "work")
    console.click("#functions >> text=alfa")
    at(console, "/p/functions/alfa/code", "work")
    expire(console)
    console.go_back()
    expect(console.locator("#login")).to_be_visible()
    log_in_again(console)
    at(console, "/p/functions/beta/code", "work")
    expect(console.locator("#title")).to_have_text("beta")

    type_in_editor(console, "da salvare")
    open_settings(console)
    expire(console)
    console.click("#open-monitor")
    expect(console.locator("#login")).to_be_visible()
    write_address(console, "/p/functions/alfa/log")  # nothing happens until the login
    expect(console.locator("#login")).to_be_visible()
    log_in_again(console)
    console.click("#dialog-buttons >> text=Annulla")
    at(console, "settings", "settings")
    console.go_back()
    console.click("#dialog-buttons >> text=Scarta")
    at(console, "/p/functions/alfa/log", "work")

    console.click("#open-monitor")
    at(console, "monitor", "monitor")
    expire(console)
    console.click("#open-home")
    expect(console.locator("#login")).to_be_visible()
    log_in_again(console)
    at(console, "monitor", "monitor")  # as it was, the address too


def test_back_while_a_page_is_opening(console, shop):
    for place, page in (("#open-home", "home-page"), ("#open-monitor", "monitor"), ("#open-tokens", "tokens"), ("#open-templates", "templates")):
        console.click(place)
        expect(console.locator("main:visible")).to_have_id(page)
    places = history(console)[0]
    waiting = hold(console, "**/api/projects/p/overview")
    with console.expect_request("**/api/projects/p/overview"):
        console.click("#open-project")
    console.go_back()  # the last request wins, as with the links of a site
    waiting[0].continue_()
    at(console, "tokens", "tokens")
    assert history(console) == (places, len(places) - 2)

    waiting = hold(console, "**/api/monitor")
    with console.expect_request("**/api/monitor"):
        console.go_back()
    for _ in range(2):  # in a hurry
        console.go_back()
    waiting[0].continue_()
    at(console, "/p/functions/alfa/code", "work")
    assert history(console) == (places, len(places) - 5)

    console.click("#deployments >> text=shop")
    at(console, "/p/deployments/shop/versions", "deployment-page")
    open_settings(console)
    console.fill("#server-name", "da salvare")
    console.go_back()
    expect(console.locator("#dialog")).to_be_visible()
    console.go_back()  # the question was about the page in the middle: it is asked again
    expect(console.locator("#dialog")).to_be_visible()
    console.click("#dialog-buttons >> text=Annulla")
    at(console, "settings", "settings")
    expect(console.locator("#server-name")).to_have_value("da salvare")
    console.go_back()
    console.click("#dialog-buttons >> text=Scarta")
    at(console, "/p/functions/alfa/code", "work")


@pytest.mark.parametrize("project_of", ["p", "altro"])
@pytest.mark.parametrize("answer", [None, 500])
def test_back_to_a_page_that_does_not_open(console, data, project, make, project_of, answer):
    """Without an answer everything stays as it is. What the service refuses, or is in another project, gives way to its project."""
    make("beta")
    shutil.copytree(project, data / "projects/altro")
    console.reload()
    console.click("#open-home")
    at(console, "/", "home-page")
    if project_of == "altro":
        console.select_option("#project-choice", "altro")
        at(console, "/altro", "project-page")
    console.click("#functions >> text=beta")
    at(console, f"/{project_of}/functions/beta/code", "work")
    if project_of == "altro":
        console.select_option("#project-choice", "p")
        at(console, "/p", "project-page")
    console.click("#functions >> text=alfa")
    at(console, "/p/functions/alfa/code", "work")
    if project_of == "altro":
        console.go_back()
        at(console, "/p", "project-page")
    url = "**/functions/beta"
    console.route(url, lambda route: route.fulfill(status=answer, json={"error": {"message": "guasto"}}) if answer else route.abort())
    console.go_back()
    expect(console.locator("#toast")).to_have_text("guasto" if answer else "Il servizio non risponde")
    stays = project_of == "p" and not answer
    at(console, *(("/p/functions/alfa/code", "work") if stays else (f"/{project_of}", "project-page")))
    console.unroute(url)
    console.go_back()
    if stays:
        at(console, "/p/functions/beta/code", "work")
    elif project_of == "p":
        at(console, "/", "home-page")
    else:
        at(console, "/altro", "project-page")
    console.click("#functions >> text=beta")  # and it works again
    at(console, f"/{project_of}/functions/beta/code", "work")
    expect(console.locator("#editor .view-line").first).to_be_visible()


# ---------- links ----------


@pytest.mark.parametrize("how", [{"modifiers": ["ControlOrMeta"]}, {"button": "middle"}], ids=["key", "middle"])
def test_links_open_in_another_tab(console, shop, calls, how):
    """The page where they are does not change, and does not ask anything."""
    calls.get(f"{console.base}/shop/alfa")

    def check(selector, address, shown):
        here, page = console.url, console.locator("main:visible").get_attribute("id")
        with console.context.expect_page() as opened:
            console.click(selector, **how)
        enter(opened.value, management_token(console.data))  # the token is only in its tab
        expect(opened.value.locator("main:visible")).to_have_id(shown)
        expect(opened.value).to_have_url(f"{console.base}/console#{address}")
        opened.value.close()
        expect(console.locator("main:visible")).to_have_id(page)
        expect(console.locator("#dialog")).to_be_hidden()
        assert console.url == here

    type_in_editor(console, "da salvare")
    check("#functions >> text=beta", "/p/functions/beta/code", "work")
    check("#deployments >> text=shop", "/p/deployments/shop/versions", "deployment-page")
    check("#open-monitor", "monitor", "monitor")
    check("#new-deployment", "/p/new-deployment", "compose-page")
    uses(console)
    check("#service-menu .chip", "/p/deployments/shop/versions", "deployment-page")
    expect(console.locator("#editor .view-lines")).to_contain_text("da salvare")
    console.click("#open-dashboard")
    at(console, "dashboard", "dashboard")
    console.select_option("#period", "7")
    at(console, "dashboard?days=7", "dashboard")
    check("#open-dashboard", "dashboard?days=7", "dashboard")
    check("#stats-functions a", "/p/functions/alfa/log", "work")  # its row can be clicked too, but this click is not for it


def test_every_place_is_a_link(console, shop, calls):
    """In the menu the buttons only do something. A link says where a click goes, in the menu and in the pages."""
    calls.get(f"{console.base}/shop/alfa")
    assert console.evaluate("[...document.querySelectorAll('#sidebar button')].map((b) => b.id)") == [
        "toggle-sidebar", "new-project", "deployments-shortcut", "functions-shortcut", "chains-shortcut", "variables-shortcut", "deployments-toggle",
        "functions-toggle", "upload", "new-function", "chains-toggle", "new-chain", "variables-toggle", "new-group", "new-variables", "server-toggle", "theme", "logout",
    ]  # fmt: skip
    inside = ["#/p/chains/festa", "#/p/deployments/shop", "#/p/functions/alfa", "#/p/functions/beta", "#/p/functions/gamma", "#/p/variables/prod", "#/p/variables/prova"]
    for opener, page, places in (
        (None, "#sidebar", ["#/", "#/p", "#/p/new-deployment", *inside, "#activity", "#dashboard", "#monitor", "#settings", "#templates", "#tokens"]),
        ("#open-home", "#home-page", ["#/p", "#/p/deployments/shop", "#monitor"]),  # the last one in the warning: here nothing is isolated
        ("#open-project", "#project-page", inside),
        ("#open-dashboard", "#dashboard", ["#/p/functions/alfa/log"]),
        ("#functions >> text=alfa", "#work", ["#/p/deployments/shop"]),
        ("#variables >> text=prod", "#variables-page", ["#/p/deployments/shop"]),
        ("#deployments >> text=shop", "#deployment-page", ["#/p/chains/festa", "#/p/functions/alfa", "#/p/functions/beta", "#/p/variables/prod"]),
    ):
        for place in places:
            if opener:
                console.click(opener)
            expect(console.locator(page)).to_be_visible()
            if page == "#work":
                uses(console)
            expect(console.locator(f"{page} a[href='{place}']:visible").first).to_be_visible()
            found = console.locator(f"{page} a.place:visible").evaluate_all("links => [...new Set(links.map((a) => a.getAttribute('href')))].sort()")
            assert found == sorted(places)
            console.locator(f"{page} a[href='{place}']:visible").first.click()
            expect(console).to_have_url(re.compile(re.escape(f"/console{place}") + r"(/\w+)?$"))
    expect(console.get_by_role("link", name="Monitor")).to_have_attribute("href", "#monitor")


def test_the_menu_keeps_the_choices_of_the_dashboard(console, data):
    (data / "projects/altro").mkdir()
    console.reload()
    menu = console.locator("#open-dashboard")
    expect(menu).to_have_attribute("href", "#dashboard")
    menu.click()
    at(console, "dashboard", "dashboard")
    console.select_option("#period", "7")
    console.check("#with-tests")
    at(console, "dashboard?days=7&tests=1", "dashboard")

    def check():
        menu.click()
        at(console, "dashboard?days=7&tests=1", "dashboard")
        expect(console.locator("#period")).to_have_value("7")
        expect(console.locator("#with-tests")).to_be_checked()
        expect(console.locator("#chart .band")).to_have_count(7)

    check()  # already open: it is read again
    waiting = hold(console, "**/dashboard?*")
    with console.expect_request("**/dashboard?*"):
        console.select_option("#period", "30")
    console.select_option("#period", "7")
    menu.click()  # the last choice still waits for its turn
    for number in range(3):
        while len(waiting) <= number:
            console.wait_for_timeout(20)
        waiting[number].continue_()
    console.unroute("**/dashboard?*")
    check()
    console.click("#open-home")
    at(console, "/", "home-page")
    check()
    console.select_option("#project-choice", "altro")
    at(console, "/altro", "project-page")
    expect(menu).to_have_attribute("href", "#dashboard?days=7&tests=1")
    console.route("**/dashboard?*", lambda route: route.abort())
    menu.click()
    expect(console.locator("#toast")).to_have_text("Il servizio non risponde")
    at(console, "/altro", "project-page")
    console.unroute("**/dashboard?*")
    write_address(console, "dashboard")  # an address says it all
    at(console, "dashboard", "dashboard")
    expect(menu).to_have_attribute("href", "#dashboard")


def test_a_link_asks_before_leaving(console, shop):
    beta = console.locator("#functions a", has_text="beta")
    type_in_editor(console, "da salvare")
    places = history(console)
    beta.focus()
    console.keyboard.press("Enter")
    expect(console.locator("#dialog-title")).to_have_text("Modifiche non salvate")
    console.click("#dialog-buttons >> text=Annulla")
    expect(console.locator("#dialog")).to_be_hidden()
    at(console, "/p/functions/alfa/code", "work")
    expect(beta).to_be_focused()
    expect(console.locator("#editor .view-lines")).to_contain_text("da salvare")
    assert history(console) == places
    uses(console).locator(".chip").click()  # the function stays open behind
    at(console, "/p/deployments/shop/versions", "deployment-page")
    console.click("#deployment-service >> text=beta")
    console.click("#dialog-buttons >> text=Scarta")
    at(console, "/p/functions/beta/code", "work")


def test_a_link_waits_for_the_work_in_progress(console, shop, project):
    """The click is not lost, and does not open its page before what was asked first is done."""
    type_in_editor(console, "# prima")
    waiting = hold(console, "**/files/handler.py")
    with console.expect_request("**/files/handler.py"):
        console.click("#save")
    console.click("#functions >> text=beta")
    expect(console.locator("#title")).to_have_text("alfa")
    waiting[0].continue_()
    at(console, "/p/functions/beta/code", "work")
    expect(console.locator("#title")).to_have_text("beta")
    expect(console.locator("#dialog")).to_be_hidden()  # it had been saved
    assert "# prima" in draft(project, "handler.py").read_text()


@pytest.mark.parametrize("closed", [False, True])
def test_the_focus_after_a_link_and_back(console, closed):
    monitor, toggle = console.locator("#open-monitor"), console.locator("#server-toggle")
    if closed:
        console.click("#server-toggle")
        write_address(console, "settings")  # its page opens the section
        at(console, "settings", "settings")
    monitor.focus()
    console.keyboard.press("Enter")
    at(console, "monitor", "monitor")
    expect(monitor).to_be_focused()
    console.go_back()
    if closed:
        at(console, "settings", "settings")
        expect(monitor).to_be_focused()
        console.go_back()
    at(console, "/p/functions/alfa/code", "work")
    expect(monitor).to_be_visible(visible=not closed)
    expect(toggle if closed else monitor).to_be_focused()  # the section is closed again: the focus stays on it


def test_other_links_are_left_to_the_browser(console):
    """Only what opens a page of the console is taken: not a link that a text or an answer can hold."""
    prevented = """(selector) => new Promise((resolve) => {
        addEventListener("click", (e) => { resolve(e.defaultPrevented); e.preventDefault(); }, { once: true });
        document.querySelector(selector).click();
    })"""
    console.evaluate("document.querySelector('#result').insertAdjacentHTML('beforeend', '<a id=other href=\"#/p/functions/alfa\">x</a>')")
    assert not console.evaluate(prevented, "#other")
    assert not console.evaluate(prevented, "#sidebar a.guide")
    assert console.evaluate(prevented, "#open-monitor")


# ---------- functions that start by themselves ----------


def test_simple_and_cron_say_the_same(console):
    """What the simple form writes is read back the same, and the service accepts it."""
    crons, different, refused = console.evaluate("""async () => {
        const { toCron, fromCron } = await import("/console/schedule.js");
        const days = (n) => [1, 2, 3, 4, 5, 6, 0].filter((d, i) => n & (1 << i));
        const forms = [
            ...[1, 2, 3, 4, 5, 6, 10, 12, 15, 20, 30].map((step) => ({ every: "minutes", step })),
            ...[0, 7, 59].map((minute) => ({ every: "hour", minute })),
            ...["00:00", "07:05", "23:59"].map((time) => ({ every: "day", time })),
            ...Array.from({ length: 127 }, (_, i) => ({ every: "week", days: days(i + 1), time: "07:00" })),
            ...[1, 28, 31].map((day) => ({ every: "month", day, time: "06:30" })),
        ];
        const sorted = (form) => JSON.stringify(Object.entries(form ?? {}).sort());
        const wrong = ["*/45 * * * *", "0 7,8 * * *", "0 7 1 * 1", "0 7 * 1 *", "61 * * * *", "0 24 * * *", "0 7 * * 1/2", "0 7 * * 5-1", "0 7 * * 8", "0 7 * *", ""];
        return [forms.map(toCron), forms.filter((f) => sorted(fromCron(toCron(f))) !== sorted(f)), wrong.map(fromCron)];
    }""")
    assert len(set(crons)) == 147 and different == [] and set(refused) == {None}
    for cron in crons:
        assert next_run(cron, "UTC", 0) > 0
    same = """async () => {
        const { fromCron } = await import("/console/schedule.js");
        return ["0 7 * * 1-5", "0 7 * * mon-fri", "00 07 * * MON,2-4,fri", "0 7 * * fri-0", "0 7 * * 5-7"].map((cron) => fromCron(cron).days);
    }"""
    assert console.evaluate(same) == [[1, 2, 3, 4, 5]] * 3 + [[5, 6, 0]] * 2


def write_settings(page):
    """Like save_settings, more than once in a test: the message of the time before is still there."""
    with page.expect_response(re.compile("/functions/alfa/settings$")) as answer:
        save_settings(page)
    assert answer.value.status == 200


def choose_schedule(page):
    section(page, "Impostazioni")
    page.check("#launch-schedule")
    return page.locator("#times .time")


def test_schedule_is_written_from_the_form(console, project):
    draft(project, "function.yaml").write_text("timeout: 30 # secondi\nmemory: 512\n")
    console.reload()
    rows = choose_schedule(console)
    expect(console.locator("#methods")).to_be_hidden()
    console.select_option("#timezone", "Europe/Rome")
    first = rows.first
    first.get_by_label("Ogni").select_option("week")
    for day in ("lun", "mar", "mer", "gio", "ven"):
        first.get_by_label(day, exact=True).check()
    first.get_by_label("alle", exact=True).fill("07:00")
    first.get_by_label("Parametri").fill("cliente=42\nx=1\nx=2")
    console.click("#add-time")
    rows.nth(1).get_by_label("Cron").check()
    rows.nth(1).get_by_label("Espressione").fill("30 6 1 * *")
    write_settings(console)
    schedule = read_settings(draft(project, "")).schedule
    assert schedule.timezone == "Europe/Rome"
    assert schedule.times == (Time("0 7 * * 1,2,3,4,5", {"cliente": "42", "x": ["1", "2"]}), Time("30 6 1 * *"))
    console.reload()
    expect(rows).to_have_count(2)
    expect(first.get_by_label("Parametri")).to_have_value("cliente=42\nx=1\nx=2")
    rows.nth(1).get_by_role("button", name="Elimina l'orario 2").click()
    write_settings(console)
    assert [time.cron for time in read_settings(draft(project, "")).schedule.times] == ["0 7 * * 1,2,3,4,5"]
    console.check("#launch-http")
    expect(console.locator("#methods")).to_be_visible()
    write_settings(console)
    assert draft(project, "function.yaml").read_text() == "timeout: 30 # secondi\nmemory: 512\n"


def test_the_first_schedule_and_then_the_rest(console, project):
    """As it comes, without touching the time. Then the other settings, one save after the other."""
    rows = choose_schedule(console)
    expect(rows.locator(".remove")).to_be_hidden()  # one time is needed
    write_settings(console)
    assert [time.cron for time in read_settings(draft(project, "")).schedule.times] == ["0 7 * * *"]
    console.fill("#timeout", "7")
    write_settings(console)
    console.check("#retry")
    write_settings(console)
    settings = read_settings(draft(project, ""))
    assert (settings.timeout, settings.retry.attempts, len(settings.schedule.times)) == (7, 3, 1)
    console.click("#add-time")
    expect(rows.locator(".remove")).to_have_count(2)
    for button in rows.locator(".remove").all():
        expect(button).to_be_visible()
    rows.nth(0).locator(".remove").click()
    expect(rows).to_have_count(1)
    expect(rows.locator(".remove")).to_be_hidden()


BY_HAND = """timeout: 30
memory: 512
schedule: # scritto a mano
  timezone: Europe/Rome
  times:
    - { cron: "0 7 * * 1-5" }
    - { cron: 0  7 * * mon-fri, params: { note: "a\\nb", one: [1] } }
    - { cron: "0 7,19 * jan *", params: { code: 042 } }
retry: { attempts: 2 }
"""


def test_opening_a_schedule_changes_nothing(console, project, make):
    make("beta")
    draft(project, "function.yaml").write_text(BY_HAND)
    console.reload()
    section(console, "Impostazioni")
    rows = console.locator("#times .time")
    expect(rows).to_have_count(3)
    expect(rows.nth(0).get_by_label("ven", exact=True)).to_be_checked()
    expect(rows.nth(1).get_by_label("Parametri")).to_be_disabled()  # as text they would become others
    expect(rows.nth(1)).to_contain_text("function.yaml")
    expect(rows.nth(2).get_by_label("Espressione")).to_have_value("0 7,19 * jan *")
    expect(rows.nth(2).get_by_label("Semplice")).to_be_disabled()
    save_settings(console)
    assert draft(project, "function.yaml").read_text() == BY_HAND
    console.click("#functions >> text=beta")  # it would ask what to do with unsaved edits
    expect(console.locator("#title")).to_have_text("beta")


def test_next_runs_and_errors_are_shown(console):
    row = choose_schedule(console).first
    console.select_option("#timezone", "Asia/Tokyo")
    row.get_by_label("alle", exact=True).fill("07:00")
    shown = row.locator(".next")
    expect(shown).to_have_text(re.compile(r"^Prossime: (\w+ \d\d/\d\d, 07:00( · |$)){3}"))
    row.get_by_label("Ogni").select_option("month")
    row.get_by_label("il giorno").fill("31")
    expect(shown).to_contain_text("Nei mesi senza il giorno 31 non parte")
    row.get_by_label("Cron").check()
    expect(row.get_by_label("Espressione")).to_have_value("0 7 31 * *")
    row.get_by_label("Espressione").fill("61 * * * *")
    expect(shown).to_contain_text("«61 * * * *» non è un'espressione cron valida")
    row.get_by_label("Espressione").fill("0 7 * * 1")
    expect(shown).to_contain_text("Prossime: lun")
    row.get_by_label("Semplice").check()
    row.get_by_label("lun", exact=True).uncheck()
    expect(shown).to_have_text("Scegli almeno un giorno")
    console.click("#save")
    expect(console.locator("#toast")).to_have_text("")


def test_late_answer_does_not_replace_the_new_one(console):
    row = choose_schedule(console).first
    row.get_by_label("Cron").check()
    held = []
    console.route("**/api/schedule/next", lambda route: held.append(route) if "1 1 1 1 *" in route.request.post_data else route.continue_())
    with console.expect_request("**/api/schedule/next"):
        row.get_by_label("Espressione").fill("1 1 1 1 *")
    row.get_by_label("Espressione").fill("5 5 5 5 *")
    expect(row.locator(".next")).to_contain_text("05/05")
    with console.expect_response("**/api/schedule/next"):
        held[0].continue_()
    console.wait_for_timeout(100)
    expect(row.locator(".next")).to_contain_text("05/05")


def test_retry_from_the_form(console, project):
    section(console, "Impostazioni")
    expect(console.locator("#retry-attempts")).to_be_hidden()
    console.check("#retry")
    console.fill("#retry-attempts", "3")
    console.fill("#retry-wait", "10")
    console.select_option("#retry-policy", "doubling")
    expect(console.locator("#retry-text")).to_contain_text("10, 20, 40")
    write_settings(console)
    assert read_settings(draft(project, "")).retry == Retry(3, 10, "doubling")
    console.reload()
    expect(console.locator("#retry-policy")).to_have_value("doubling")
    console.fill("#retry-attempts", "11")
    console.click("#save")
    expect(console.locator("#retry-attempts")).to_be_focused()
    console.uncheck("#retry")
    write_settings(console)
    assert draft(project, "function.yaml").read_text() == "timeout: 30\nmemory: 512\n"


def test_same_schedule_changed_on_both_sides_asks(console, project):
    rows = choose_schedule(console)
    draft(project, "function.yaml").write_text(BY_HAND)
    console.click("#save")
    expect(console.locator("#dialog-title")).to_have_text("Quale copia tenere?")
    assert draft(project, "function.yaml").read_text() == BY_HAND
    console.click("text=Usa quella su disco")
    expect(console.locator("#toast")).to_have_text("Bozza salvata")
    assert draft(project, "function.yaml").read_text() == BY_HAND
    expect(rows).to_have_count(3)


EVERY_DAY = "schedule: { timezone: Europe/Rome, times: [{ cron: '0 7 * * 1-5', params: { key: secret-1 } }, { cron: '30 6 1 * *' }] }"


@pytest.fixture
def report(console, data, project, make):
    """In shop: report starts by itself, alfa answers to HTTP calls."""
    make("report", yaml=EVERY_DAY)
    for name in ("report", "alfa"):
        publish(project, name)
    create_deployment(data, "p", "shop", {"functions": {"alfa": "1", "report": "1"}, "chains": {}, "variables": None})
    activate(data, "shop", "1")
    console.reload()
    console.wait_for_selector(".view-line")
    return console


def launch(page, row):
    """The icon next to a function, and its text."""
    mark = page.locator(row).locator("[role=img]").first
    return mark.locator("use").get_attribute("href").split("#")[1], mark.get_attribute("title"), mark.get_attribute("aria-label")


HTTP, SCHEDULE = ("http", "Funzione HTTP", "Funzione HTTP"), ("schedule", "Funzione a orario", "Funzione a orario")
NEVER = ("functions", "mai pubblicata", "mai pubblicata")


def test_the_icon_follows_the_latest_version(console, project, make):
    row = "#overview-functions tr:has-text('alfa')"
    assert launch(console, "[data-id='functions/alfa']") == NEVER
    console.click("#open-project")
    assert launch(console, row) == NEVER
    expect(console.locator(f"{row} .access")).to_have_count(0)  # nobody can call it, with or without a token
    console.click("#functions >> text=alfa")
    console.click("#publish")
    expect(console.locator("[data-id='functions/alfa'] use")).to_have_attribute("href", "/console/icons.svg#http")
    edit(console, "function.yaml", "public: true")
    console.click("#open-project")
    expect(console.locator(f"{row} .access")).to_have_attribute("title", re.compile("token"))  # only the draft is open to anyone
    console.click("#functions >> text=alfa")
    console.click("#publish")
    expect(console.locator("#toast")).to_contain_text("creata la versione 2")
    console.click("#open-project")
    expect(console.locator(f"{row} .access.public")).to_be_visible()


def test_icons_tell_how_a_function_starts(report):
    assert launch(report, "[data-id='functions/alfa']") == HTTP and launch(report, "[data-id='functions/report']") == SCHEDULE
    report.click("#open-project")
    assert launch(report, "#overview-functions tr:has-text('alfa')") == HTTP and launch(report, "#overview-functions tr:has-text('report')") == SCHEDULE
    expect(report.locator("#overview-functions tr:has-text('report') .access")).to_have_count(0)  # it has no address
    report.click("#deployments >> text=shop")
    assert launch(report, "#deployment-service tr:has-text('alfa')") == HTTP and launch(report, "#deployment-service tr:has-text('report')") == SCHEDULE
    expect(report.locator("#deployment-service tr:has-text('report') .access")).to_have_count(0)
    report.click("#functions >> text=report")
    expect(report.locator("#kind")).to_have_text("Funzione a orario")
    expect(report.locator("#badge")).to_have_attribute("href", "/console/icons.svg#schedule")
    section(report, "Impostazioni")
    report.check("#launch-http")
    save_settings(report)
    expect(report.locator("#kind")).to_have_text("Funzione HTTP · Con token")
    expect(report.locator("#badge")).to_have_attribute("href", "/console/icons.svg#http")
    assert launch(report, "[data-id='functions/report']") == SCHEDULE  # the latest version still starts by itself
    report.click("#publish")
    expect(report.locator("[data-id='functions/report'] use")).to_have_attribute("href", "/console/icons.svg#http")


PAUSED = ("#home-paused", "#overview-paused", "#deployment-paused", "#function-paused")


def visit(page):
    """Opens in turn the pages that can have a warning."""
    for click, warning in zip(("#open-home", "#open-project", "#deployments >> text=shop", "#functions >> text=report"), PAUSED, strict=True):
        page.click(click)
        expect(page.locator("main:visible h1")).to_have_text({"#home-paused": "Home", "#overview-paused": "p", "#deployment-paused": "shop"}.get(warning, "report"))
        yield page.locator(warning)


def test_pause_is_visible_everywhere(report, data):
    for warning in visit(report):
        expect(warning).to_be_hidden()
    mark = report.locator("[data-id='deployments/shop'] [role=img]")
    expect(mark).to_have_count(0)
    report.click("#deployments >> text=shop")
    row = report.locator("#deployment-service tr:has-text('report')")
    expect(row).to_contain_text("lun, mar, mer, gio, ven alle 07:00")
    expect(row).to_contain_text("il giorno 1 del mese alle 06:30")
    expect(row).to_contain_text("Europe/Rome")
    expect(row).to_contain_text(re.compile(r"prossima: \w+ \d\d/\d\d, 0[67]:[03]0"))
    expect(row.locator(".address")).to_have_count(0)
    expect(row).not_to_contain_text("secret")
    row.get_by_role("button", name="Sospendi").click()
    resume = row.get_by_role("button", name="Riprendi")
    expect(resume).to_be_focused()
    expect(resume.locator(".icon")).to_be_visible()
    expect(row).not_to_contain_text("prossima")
    expect(mark).to_have_attribute("title", "Funzioni a orario sospese")
    assert active_version(data, "shop") == "1"
    for warning in visit(report):
        expect(warning).to_contain_text("Funzioni a orario sospese")
        expect(warning.locator("li")).to_have_text(re.compile(r"report.*shop · dal \d\d/\d\d/\d\d"))
    expect(uses(report).get_by_role("img", name="sospesa")).to_be_visible()
    report.click("#open-home")
    report.click("#home-paused >> text=report")
    expect(report.locator("#deployment-title")).to_have_text("shop")
    resume.press("Enter")
    expect(row.get_by_role("button", name="Sospendi")).to_be_focused()
    expect(mark).to_have_count(0)
    for warning in visit(report):
        expect(warning).to_be_hidden()


def test_unreadable_pauses_are_explained(report, data):
    (data / "deployments/shop/paused.json").write_text("[")
    report.click("#deployments >> text=shop")
    expect(report.locator("#deployment-paused li")).to_have_text(re.compile("report.*l'elenco delle sospensioni non si legge"))
    report.get_by_role("button", name="Riprendi").click()
    expect(report.locator("#deployment-paused")).to_be_hidden()


def test_activation_of_schedules(report, data, project, make):
    draft(project, "function.yaml").write_text(EVERY_DAY)
    make("beta", yaml="schedule: { timezone: UTC, times: [{ cron: '*/15 * * * *' }] }")
    for name in ("alfa", "beta"):
        publish(project, name)
    create_version(data, "shop", {"functions": {"alfa": "2", "beta": "1", "report": "1"}, "chains": {}, "variables": None})
    create_version(data, "shop", {"functions": {"alfa": "1"}, "chains": {}, "variables": None})
    warnings = report.locator("#activation-warnings li")
    report.goto(f"{report.base}/console#/p/deployments/shop/activate/2")
    report.reload()
    expect(warnings.filter(has_text="alfa partirà a orario: lun, mar, mer, gio, ven alle 07:00; il giorno 1 del mese alle 06:30 (Europe/Rome).")).to_have_count(1)
    expect(warnings.filter(has_text="beta partirà a orario: ogni 15 minuti (UTC).")).to_have_count(1)
    expect(warnings.filter(has_text="/shop/alfa smetterà di rispondere")).to_have_count(1)
    expect(warnings.filter(has_text="/shop/beta")).to_have_count(0)
    expect(warnings.filter(has_text="report")).to_have_count(0)  # nothing changes for it
    pause(data, "shop", "report")
    report.reload()
    expect(warnings.filter(has_text="report resterà sospesa.")).to_have_count(1)
    report.goto(f"{report.base}/console#/p/deployments/shop/activate/3")
    report.reload()
    expect(warnings.filter(has_text="report non partirà più a orario.")).to_have_count(1)
    expect(warnings.filter(has_text="/shop/report")).to_have_count(0)  # it never had an address


def test_log_says_schedule_and_attempt(report, data):
    log = CallLog(data / "calls.db")
    caller = {"token": "0a1b2c3d", "token_name": "caller"}
    for id, extra in (("a", {}), ("b", {"schedule": 1}), ("c", {"schedule": 2, "attempt": 3}), ("d", {"attempt": 2, **caller})):
        log.add(id, "report", "1", time.time(), Outcome(200, None, {}, b"", None, "", 1), project="p", deployment="shop", deployment_version="1", **extra)
    report.click("#functions >> text=report")
    section(report, "Log")
    expect(report.locator("#calls tr td:nth-child(2)")).to_have_text(["shop v1 · tentativo 2 · caller", "shop v1 · orario 2 · tentativo 3", "shop v1 · orario 1", "shop v1"])
    for id, line in (("a", "Chiamata a"), ("d", "Chiamata d · Token: caller (0a1b2c3d)")):
        report.locator("#calls tr", has=report.get_by_text(id, exact=True)).get_by_role("button").click()
        expect(report.locator("#call-log > .muted")).to_have_text(line)
    report.click("#deployments >> text=shop")
    section_of = report.locator("#deployment-tabs >> text=Log")
    section_of.click()
    expect(report.locator("#deployment-calls tr td:nth-child(2)")).to_have_text(["report v1 · tentativo 2 · caller", "report v1 · orario 2 · tentativo 3", "report v1 · orario 1", "report v1"])


@pytest.fixture
def failed(console, make, data, project, write_chain, deploy):
    """A deployment called d, with a public function and a public chain that fail."""
    write_chain("festa", text="public: true\nsteps:\n- function: alfa\n")
    deploy("alfa", "def handler(event, context): raise ValueError('a-word-that-is-too-long-for-a-column-of-the-table' * 3)", "public: true")
    console.reload()
    console.wait_for_selector(".view-line")
    return console


LOGS = {"functions/alfa/log": "#calls", "chains/festa/log": "#calls", "deployments/d/log": "#deployment-calls"}


@pytest.mark.parametrize("address", LOGS)
def test_the_number_a_stranger_receives_is_in_the_log(browser, failed, address):
    stranger = browser.new_context()
    r = stranger.request.post(f"{failed.base}/d/{'festa' if 'festa' in address else 'alfa'}")
    number = r.headers["x-call-id"]
    assert r.json()["error"] == {"code": 500, "message": t("call.failed"), "call": number}
    stranger.close()
    failed.goto(f"{failed.base}/console#/p/{address}")
    failed.reload()
    expect(failed.locator(f"{LOGS[address]} td:first-child code").filter(has_text=number)).to_be_visible()
    assert failed.evaluate("number => window.find(number)", number)  # as the search of the browser does
    failed.click(f"{LOGS[address]} tr:has-text('{number}') button")
    expect(failed.locator(".call-log:visible")).to_have_text(re.compile(rf"^Chiamata {number}\s"))  # whole, to be copied


@pytest.mark.parametrize("address", LOGS)
def test_only_errors_in_the_log(failed, data, address):
    log = CallLog(data / "calls.db")
    name = {"functions/alfa/log": "alfa", "chains/festa/log": "chains/festa", "deployments/d/log": "alfa"}[address]

    def add(id, status, ago):
        log.add(id, name, "1", time.time() - ago, Outcome(status, None, {}, b"", None, "", 1), project="p", deployment="d", deployment_version="1")

    for i in range(120):
        add(f"fine-{i}", 200, 1000 + i)
    failed.goto(f"{failed.base}/console#/p/{address}")
    failed.reload()
    rows, caption = failed.locator(f"{LOGS[address]} tr"), failed.locator(".bar:has(+ .split.calls):visible .muted")
    trials = "escluse le prove" if "deployments" in address else "comprese le prove"
    expect(rows).to_have_count(100)
    expect(caption).to_have_text(f"Chiamate, {trials}")
    only = failed.get_by_role("checkbox", name="Solo errori")
    only.focus()
    failed.keyboard.press("Space")
    expect(rows).to_have_text(["Nessun errore."])
    expect(caption).to_have_text(f"Errori, {trials}")
    add("old", 404, 5000)
    failed.click("button[data-tip='log.refresh']:visible")
    expect(rows.locator("code")).to_have_text(["old"])

    failed.click("#functions >> text=alfa" if "festa" in address else "#chains >> text=festa")  # another log: the choice stays, and it is seen
    failed.click("#tabs >> text=Log")
    if "deployments" in address:
        expect(failed.locator("#only-errors")).not_to_be_checked()  # it has its own
        failed.click("#deployments >> text=d")
        failed.click("#deployment-tabs >> text=Log")
        expect(rows.locator("code")).to_have_text(["old"])
    else:
        expect(rows).to_have_text(["Nessun errore."])
    expect(only).to_be_checked()
    only.uncheck()
    expect(caption).to_have_text(f"Chiamate, {trials}")


@pytest.mark.parametrize("address", LOGS)
def test_the_log_goes_back_in_time(failed, data, address):
    log = CallLog(data / "calls.db")
    name = {"functions/alfa/log": "alfa", "chains/festa/log": "chains/festa", "deployments/d/log": "alfa"}[address]
    noon = datetime.combine(date.today() - timedelta(1), datetime.min.time()).timestamp() + 43200  # of yesterday

    def add(number, status=200):
        """One every 30 seconds: number 0 is at noon."""
        log.add(f"n{number}", name, "1", noon + number * 30, Outcome(status, None, {}, b"", f"log {number}", "", 1), project="p", deployment="d", deployment_version="1")

    def names(start, stop):
        """Those on the page, from the latest."""
        return [f"n{number}" for number in range(start, stop - 1, -1)]

    for number in range(250):
        add(number)
    failed.goto(f"{failed.base}/console#/p/{address}")
    failed.reload()
    rows = failed.locator(f"{LOGS[address]} tr")
    ids = rows.locator("td:first-child code")
    newer, older = (failed.get_by_role("button", name=f"Mostra 100 più {which}") for which in ("recenti", "vecchie"))
    until, box = failed.locator("#deployment-log-until" if "deployments" in address else "#log-until"), failed.locator(".split.calls:visible > .scroll")
    expect(ids).to_have_text(names(249, 150))
    expect(newer).to_be_hidden()  # these are the latest

    rows.nth(50).locator("button").click()
    add(250)  # a new call does not move the others
    older.focus()
    failed.keyboard.press("Enter")
    expect(ids).to_have_text(names(249, 50))
    expect(rows.nth(100).locator("button")).to_be_focused()
    expect(rows.nth(100)).to_be_in_viewport()
    expect(rows.nth(50)).to_have_attribute("aria-current", "true")  # its log is still open
    older.click()
    expect(ids).to_have_text(names(249, 0))
    expect(older).to_be_hidden()

    until.fill(datetime.fromtimestamp(noon + 3600).strftime("%Y-%m-%dT%H:%M"))  # at one: number 120 and 121, in the same minute
    expect(ids).to_have_text(names(121, 22))
    expect(older).to_be_visible()
    newer.click()
    expect(ids).to_have_text(names(221, 22))
    expect(rows.nth(99).locator("button")).to_be_focused()
    expect(rows.nth(100)).to_be_in_viewport()  # where the reading was
    assert box.evaluate("box => box.scrollTop") > 0
    newer.click()
    expect(ids).to_have_text(names(250, 22))
    expect(newer).to_be_hidden()
    older.click()
    expect(ids).to_have_text(names(250, 0))

    until.fill(datetime.fromtimestamp(noon - 3600).strftime("%Y-%m-%dT%H:%M"))
    expect(rows).to_have_text(["Niente fino a quel momento."])
    expect(older).to_be_hidden()
    newer.click()
    expect(ids).to_have_text(names(99, 0))
    add(-1, 500)
    failed.get_by_role("checkbox", name="Solo errori").check()
    until.fill(datetime.fromtimestamp(noon + 3600).strftime("%Y-%m-%dT%H:%M"))
    expect(ids).to_have_text(["n-1"])
    expect(older).to_be_hidden()
    expect(newer).to_be_hidden()  # no errors after it
    until.fill("")
    failed.get_by_role("checkbox", name="Solo errori").uncheck()
    expect(ids).to_have_text(names(250, 151))
    expect(newer).to_be_hidden()


@pytest.mark.parametrize("width", [1280, 800])
def test_the_log_does_not_scroll_sideways(failed, data, width):
    log = CallLog(data / "calls.db")
    outcome = Outcome(500, None, {}, b"", "a-word-that-is-too-long-for-a-column-of-the-table" * 3, "", 123456, 12345, 512 << 20)
    html = "<b>" + "x" * 57 + "</b>"
    called = (("alfa", "1"), ("chains/festa", "1, 2, 3, 4, 5, 6, 7, 8"), ("x" * 63, "1"))
    for i, (name, version, caller) in enumerate((*function, caller) for function in called for caller in ("w" * 64, html)):
        extra = {"schedule": 2, "attempt": 3, "token": "0a1b2c3d", "token_name": caller}
        log.add(f"{i}" * 32, name, version, time.time(), outcome, project="p", deployment="d", deployment_version="1", **extra)
    failed.set_viewport_size({"width": width, "height": 700})
    for address, rows in LOGS.items():
        failed.goto(f"{failed.base}/console#/p/{address}")
        failed.reload()
        expect(failed.locator(f"{rows} td:first-child code").first).to_be_visible()
        assert failed.locator(".split.calls:visible > .scroll").evaluate("box => box.scrollWidth <= box.clientWidth"), address
        # the number is on the line of the date, however long it is
        assert failed.locator(f"{rows} td:first-child").evaluate_all("""cells => cells.every(cell => {
            const [date, number] = [...cell.children].map(part => part.getBoundingClientRect());
            return number.left >= date.right && number.top < date.bottom && number.bottom > date.top && number.width < 100;
        })"""), address
        failed.locator(f"{rows} tr", has_text=html).last.get_by_role("button").click()
        shown = failed.locator(".call-log:visible")
        expect(shown.locator(".muted")).to_contain_text(f"Token: {html} (0a1b2c3d)")
        assert shown.evaluate("box => box.scrollWidth <= box.clientWidth"), address
        assert failed.evaluate("document.documentElement.scrollWidth <= innerWidth"), address


# ---------- the debug of a function ----------

# answers with what it receives; the parameter `fail` makes it fail
MIRROR = """
from litefunc import Response
def handler(event, context):
    print("un messaggio")
    if event.param("fail", int, 0):
        raise ValueError("rotta")
    return Response(event.body, event.headers.get("content-type"), headers={"set-cookie": "a=segreto", "x-other": event.param("other", str, "y")})
"""


@pytest.fixture
def mirror(console, deploy):
    """A deployment called d with alfa, which answers with what it receives. Its page is open."""
    deploy("alfa", MIRROR)
    console.goto(f"{console.base}/console#/p/deployments/d")
    console.reload()
    expect(console.locator("#deployment-service tr")).to_have_count(1)
    return console


@pytest.fixture
def recorded(mirror, data):
    """Like `mirror`, with the debug of alfa on."""
    recordings.start(data, "d", "alfa", 60, 100)
    return mirror


def call_id(response):
    return response.headers["x-call-id"]


def open_log(page):
    page.goto(f"{page.base}/console#/p/deployments/d/log")
    page.reload()
    expect(page.locator("#deployment-calls td:first-child code").first).to_be_visible()


def choose_call(page, id):
    page.locator("#deployment-calls tr", has_text=id).get_by_role("button").click()
    expect(page.locator("#deployment-call-log")).to_contain_text(f"Chiamata {id}")


def recording_tab(page, name):
    page.locator("#recording-tabs").get_by_role("tab", name=name).click()


def readings(page):
    return [request.url for request in page.sent if request.url.endswith("/recording")]


def test_debug_from_the_dialog_to_the_end(mirror, calls, data):
    row, home, notice = mirror.locator("#deployment-service"), mirror.locator("#home-paused"), mirror.locator("#deployment-paused")
    expect(notice).to_be_hidden()
    before = call_id(calls.post(f"{mirror.base}/d/alfa"))
    row.get_by_role("button", name="Debug").click()
    dialog = mirror.get_by_role("dialog", name="Di quali funzioni di d accendere il debug?")
    expect(dialog).to_contain_text("password")
    expect(dialog.get_by_role("checkbox", name="alfa")).to_be_checked()  # there is no other one
    time_, most = dialog.get_by_role("combobox", name="Per"), dialog.get_by_role("spinbutton", name="oppure fino a")
    expect(time_.locator("option")).to_have_text(["15 minuti", "1 ora", "3 ore", "6 ore", "12 ore"])
    expect(time_).to_have_value("60")
    expect(most).to_have_value("100")
    time_.select_option("15 minuti")
    most.fill("3")
    mirror.keyboard.press("Enter")
    expect(dialog).to_be_hidden()
    expect(row.get_by_role("button", name="Debug")).to_be_focused()
    expect(row.locator("tr", has_text="alfa").get_by_role("img", name="Debug acceso")).to_be_visible()
    debug = recordings.debugging(data, "d")["alfa"]
    assert debug.calls == 3 and 14 * 60 < debug.until - time.time() <= 15 * 60
    end = r"fino alle \d\d:\d\d( del \d\d/\d\d/\d\d)?"
    expect(notice).to_have_text(re.compile(rf"^Debug accesoalfa · d · {end} · 0 chiamate su 3 ?Spegni$"))

    fine = call_id(calls.post(f"{mirror.base}/d/alfa", data="ciao"))
    mirror.click("#open-home")
    expect(home).to_have_text(re.compile(rf"^Debug accesoalfa · p · d · {end} · 1 chiamata su 3 ?Spegni$"))
    home.get_by_role("link", name="alfa").click()
    expect(mirror.locator("#deployment-title")).to_have_text("d")
    mirror.click("#deployment-tabs >> text=Log")
    marks = mirror.get_by_role("img", name="dati di debug: richiesta e risposta")
    expect(marks).to_have_count(1)
    expect(mirror.locator("#deployment-calls tr", has=marks)).to_contain_text(fine)
    tabs, panel = mirror.locator("#recording-tabs [role=tab]"), mirror.locator("#deployment-call-log")
    choose_call(mirror, before)
    expect(panel).to_contain_text("un messaggio")
    expect(mirror.locator("#recording-bar")).to_be_hidden()
    choose_call(mirror, fine)
    expect(tabs).to_have_text(["Messaggi", "Richiesta", "Risposta"])

    notice.get_by_role("button", name="Spegni il debug alfa · d").click()  # from the log: it stays open
    expect(notice).to_be_hidden()
    expect(mirror.locator("#deployment-page")).to_be_focused()
    assert recordings.debugging(data, "d") == {}
    expect(marks).to_have_count(1)
    expect(mirror.locator("#recording-bar")).to_be_hidden()  # the list has been read again

    recordings.start(data, "d", "alfa", 60, 100)
    mirror.click("#open-home")
    home.get_by_role("button", name="Spegni").click()
    expect(home).to_be_hidden()
    expect(mirror.locator("#home-page")).to_be_visible()
    assert recordings.debugging(data, "d") == {}


def test_debug_limits_are_checked_in_the_dialog(mirror, data):
    mirror.click("#debug-deployment")
    dialog, most = mirror.locator("#dialog"), mirror.locator("#dialog").get_by_role("spinbutton")
    for wrong in ("0", "501", "1.5", ""):
        most.fill(wrong)
        mirror.keyboard.press("Enter")
        expect(dialog).to_be_visible()
        expect(most).to_be_focused()
        assert most.evaluate("field => field.validationMessage"), wrong  # the browser shows it
    assert [request for request in mirror.sent if request.method == "PUT"] == []
    dialog.get_by_role("combobox").select_option("12 ore")
    most.fill("500")
    delete_deployment(data, "d")
    mirror.click("#dialog-buttons >> text=Accendi il debug")
    expect(dialog.get_by_role("alert")).to_contain_text("«d» non esiste")
    expect(most).to_be_focused()
    expect(most).to_have_value("500")
    expect(dialog.get_by_role("combobox")).to_have_value("720")
    mirror.click("#dialog-buttons >> text=Annulla")
    expect(dialog).to_be_hidden()


def test_enter_pressed_twice_turns_the_debug_on_once(mirror, data):
    held = hold(mirror, "**/debug/alfa")
    mirror.click("#debug-deployment")
    with mirror.expect_request("**/debug/alfa"):
        mirror.keyboard.press("Enter")
    mirror.keyboard.press("Enter")  # on the button, which has the focus again
    held[0].continue_()
    expect(mirror.locator("#debug-deployment")).to_be_focused()
    expect(mirror.locator("#dialog")).to_be_hidden()
    assert len(held) == 1 and "alfa" in recordings.debugging(data, "d")


def test_the_debug_of_several_functions(report, data):
    report.click("#deployments >> text=shop")
    dialog, service = report.locator("#dialog"), report.locator("#deployment-service")
    on = lambda: {name: debug.calls for name, debug in recordings.debugging(data, "shop").items()}
    box = lambda name: dialog.get_by_role("checkbox", name=name)
    marks = service.get_by_role("img", name="Debug acceso")
    report.click("#debug-deployment")
    expect(dialog.get_by_role("checkbox", checked=True)).to_have_count(0)
    report.click("#dialog-buttons >> text=Accendi il debug")
    expect(dialog.get_by_role("alert")).to_have_text("scegli almeno una funzione")
    box("alfa").check()
    box("report").check()
    dialog.get_by_role("spinbutton").fill("7")
    report.click("#dialog-buttons >> text=Accendi il debug")
    expect(marks).to_have_count(2)
    assert on() == {"alfa": 7, "report": 7}

    recordings.stop(data, "shop", "report")
    report.click("#deployments >> text=shop")
    expect(marks).to_have_count(1)
    until = recordings.debugging(data, "shop")["alfa"].until
    report.click("#debug-deployment")
    expect(dialog.locator("fieldset")).to_contain_text("0 chiamate su 7")
    box("report").check()
    report.click("#dialog-buttons >> text=Salva")
    expect(marks).to_have_count(2)
    assert on() == {"alfa": 7, "report": 100} and recordings.debugging(data, "shop")["alfa"].until == until  # it goes on as it was
    report.click("#debug-deployment")
    box("alfa").uncheck()
    report.click("#dialog-buttons >> text=Salva")
    expect(marks).to_have_count(1)
    assert on() == {"report": 100}


def test_a_debug_refused_halfway_does_not_start_again(report, data):
    """Trying again sends only what is still missing."""
    report.click("#deployments >> text=shop")
    report.route("**/debug/report", lambda route: route.abort(), times=1)
    report.click("#debug-deployment")
    for name in ("alfa", "report"):
        report.locator("#dialog").get_by_role("checkbox", name=name).check()
    report.click("#dialog-buttons >> text=Accendi il debug")
    expect(report.locator("#dialog").get_by_role("alert")).to_have_text("Il servizio non risponde")
    until = recordings.debugging(data, "shop")["alfa"].until
    report.click("#dialog-buttons >> text=Accendi il debug")
    expect(report.locator("#deployment-service").get_by_role("img", name="Debug acceso")).to_have_count(2)
    assert recordings.debugging(data, "shop")["alfa"].until == until


def test_a_suspended_function_with_the_debug(report, data):
    report.click("#deployments >> text=shop")
    row = report.locator("#deployment-service tr:has-text('report')")
    expect(row.get_by_role("button")).to_have_text(["Sospendi"])
    pause(data, "shop", "report")
    recordings.start(data, "shop", "report", 60, 100)
    report.click("#deployments >> text=shop")
    expect(row.get_by_role("button")).to_have_text(["Riprendi"])
    notices = report.locator("#deployment-paused .warnings")
    expect(notices.locator("h3")).to_have_text(["Funzioni a orario sospese", "Debug acceso"])
    first, second = (notice.bounding_box() for notice in notices.all())
    assert second["y"] - first["y"] - first["height"] >= 8
    notices.get_by_role("button", name="Spegni").click()
    expect(notices.locator("h3")).to_have_text(["Funzioni a orario sospese"])


def test_a_chain_has_no_debug(console, deploy, write_chain):
    write_chain("festa", "alfa")
    deploy("alfa")
    console.goto(f"{console.base}/console#/p/deployments/d")
    console.reload()
    expect(console.locator("#deployment-service tr")).to_have_count(2)
    console.click("#debug-deployment")
    expect(console.locator("#dialog").get_by_role("checkbox")).to_have_count(1)


def test_the_day_is_shown_only_if_it_is_another(console):
    lines = console.evaluate("""async () => {
        const { debugNotice } = await import("/console/overview.js");
        const end = new Date();
        end.setHours(23, 59, 0, 0);
        const until = end.getTime() / 1000;
        const limits = { deployment: "d", name: "f", calls: 2, recorded: 1 };
        return [...debugNotice([{ ...limits, until }, { ...limits, until: until + 3600 }]).querySelectorAll("li")].map((line) => line.textContent);
    }""")
    tomorrow = (date.today() + timedelta(1)).strftime("%d/%m/%y")
    assert [line.split(" · ")[2] for line in lines] == ["fino alle 23:59", f"fino alle 00:59 del {tomorrow}"]


def test_the_recording_of_a_call(recorded, calls):
    headers = {"content-type": "application/json", "cookie": "topsecret", "x-uno": "1"}
    fine = call_id(calls.post(f"{recorded.base}/d/alfa/ordini?sconto=10&nome=A%26B%20%C3%A8&sconto=20", data='{"customer":  "Ada"}', headers=headers))
    failed = call_id(calls.post(f"{recorded.base}/d/alfa?fail=1"))
    open_log(recorded)
    panel = recorded.locator("#deployment-call-log")
    choose_call(recorded, fine)
    messages = panel.inner_text()
    assert messages.startswith(f"Chiamata {fine} · Token: caller") and "un messaggio" in messages
    assert readings(recorded) == []
    recording_tab(recorded, "Richiesta")
    expect(panel).to_contain_text("POST /ordini?sconto=10&sconto=20&nome=A%26B è")
    expect(panel).to_contain_text(f"Chiamata {fine}")
    expect(panel).to_contain_text('{"customer":  "Ada"}')  # as it is
    expect(panel).not_to_contain_text("un messaggio")
    expect(panel).not_to_contain_text("topsecret")
    value = lambda name: panel.locator("dt", has_text=re.compile(f"^{name}$")).locator("+ dd")  # noqa: E731
    expect(value("x-uno")).to_have_text("1")
    expect(value("cookie")).to_have_text("•••")
    expect(value("cookie").get_by_role("img", name="valore nascosto")).to_be_visible()
    recording_tab(recorded, "Risposta")
    expect(panel).to_contain_text("Esito: 200")
    expect(value("content-type")).to_have_text("application/json")
    expect(value("set-cookie")).to_have_text("•••")
    expect(value("x-other")).to_have_text("y")
    expect(panel).not_to_contain_text("segreto")
    recording_tab(recorded, "Messaggi")
    assert panel.inner_text() == messages
    recording_tab(recorded, "Richiesta")
    expect(value("x-uno")).to_have_text("1")
    assert len(readings(recorded)) == 1  # each one leaves a row in the log of the actions
    choose_call(recorded, failed)
    expect(recorded.locator("#recording-tabs [aria-selected=true]")).to_have_text("Messaggi")
    recording_tab(recorded, "Risposta")
    expect(panel).to_contain_text("Esito: 500")
    expect(panel.locator("p.error").last).to_contain_text("ValueError: rotta (handler.py, riga 6)")
    expect(panel).not_to_contain_text("Corpo vuoto")  # who called has received something
    recording_tab(recorded, "Richiesta")
    expect(panel).to_contain_text("Corpo vuoto.")


def test_the_mark_and_the_tabs_are_only_in_the_log_of_the_deployment(recorded, calls):
    calls.post(f"{recorded.base}/d/alfa")
    recorded.click("#functions >> text=alfa")
    section(recorded, "Log")
    recorded.locator("#calls button").click()
    expect(recorded.locator("#call-log")).to_contain_text("un messaggio")
    expect(recorded.locator("#calls .sign")).to_have_count(0)
    expect(recorded.locator("[role=tab]:visible")).to_have_text(["Codice", "Test", "Impostazioni", "Log", "Versioni"])


def test_the_type_of_the_response_is_the_one_received(console, deploy, calls, data):
    """That of the headers of the function, if it is there, wins over the other: the caller never receives two."""
    deploy("alfa", """
from litefunc import Response
def handler(event, context):
    return Response(b"\\xff\\xd8\\xff", headers={"Content-Type": "image/png"} if event.param("own", int, 0) else {})
""")
    recordings.start(data, "d", "alfa", 60, 100)
    own, other = calls.post(f"{console.base}/d/alfa?own=1"), calls.post(f"{console.base}/d/alfa")
    assert (own.headers["content-type"], other.headers["content-type"]) == ("image/png", "application/octet-stream")
    open_log(console)
    panel = console.locator("#deployment-call-log")
    for answer, type in ((own, "image/png"), (other, "application/octet-stream")):
        choose_call(console, call_id(answer))
        recording_tab(console, "Risposta")
        expect(panel).to_contain_text(f"Non è testo: {type}, 3 byte")
        expect(panel.locator("dt", has_text=re.compile("^content-type$", re.IGNORECASE))).to_have_count(1)
        expect(panel.locator("dd")).to_have_text([type])


def test_reading_the_log_again_also_updates_the_notice(mirror, calls, data):
    recordings.start(data, "d", "alfa", 60, 3)
    calls.post(f"{mirror.base}/d/alfa")
    open_log(mirror)
    notice, rows, refresh = mirror.locator("#deployment-paused"), mirror.locator("#deployment-calls tr"), mirror.locator("#refresh-deployment-log")
    expect(notice).to_contain_text("1 chiamata su 3")
    mirror.locator("#only-deployment-errors").check()
    calls.post(f"{mirror.base}/d/alfa?fail=1")
    refresh.click()
    expect(notice).to_contain_text("2 chiamate su 3")
    expect(rows).to_have_count(1)
    expect(rows).to_contain_text("500")
    calls.post(f"{mirror.base}/d/alfa?fail=1")
    refresh.click()
    expect(notice).to_be_hidden()
    expect(rows).to_have_count(2)
    expect(refresh).to_be_focused()
    expect(mirror.locator("#only-deployment-errors")).to_be_checked()
    expect(mirror.locator("#deployment-tabs [aria-selected=true]")).to_have_text("Log")


def test_the_recorded_calls_are_found_among_many(recorded, calls, data):
    """The list has the latest 100 calls of the whole deployment: later ones do not hide the recordings, nor how to delete them."""
    page, url = recorded, f"{recorded.base}/d/alfa"
    failed, fine = call_id(calls.post(f"{url}?fail=1")), call_id(calls.post(url, data="ciao"))
    log = CallLog(data / "calls.db")

    def add(id, status):
        log.add(id, "beta", "1", time.time() + 1, Outcome(status, None, {}, b"", None, "", 1), project="p", deployment="d", deployment_version="1")

    for i in range(105):
        add(f"later-{i}", 200)
    open_log(page)
    rows, caption = page.locator("#deployment-calls tr"), page.locator("#deployment-log-caption")
    errors, only = page.get_by_role("checkbox", name="Solo errori"), page.get_by_role("checkbox", name="Solo con debug")
    expect(rows).to_have_count(100)
    expect(rows.locator(".sign")).to_have_count(0)
    expect(caption).to_have_text("Chiamate, escluse le prove")
    only.focus()
    page.keyboard.press("Space")
    expect(rows.locator("code")).to_have_text([fine, failed])
    expect(page.locator("#deployment-log-until")).to_be_hidden()  # they are all there
    expect(page.locator(".beyond:visible")).to_have_count(0)
    expect(rows.locator(".sign")).to_have_count(2)
    expect(caption).to_have_text("Tutte le chiamate con debug")
    errors.check()
    expect(rows.locator("code")).to_have_text([failed])
    expect(caption).to_have_text("Tutte le chiamate con debug e con un errore")
    another = call_id(calls.post(f"{url}?fail=1"))
    page.click("#refresh-deployment-log")
    expect(rows.locator("code")).to_have_text([another, failed])
    expect(only).to_be_checked()
    only.uncheck()
    expect(caption).to_have_text("Errori, escluse le prove")
    add("not-saved", 500)
    page.click("#refresh-deployment-log")
    expect(rows.locator("code")).to_have_text(["not-saved", another, failed])
    only.check()
    errors.uncheck()

    choose_call(page, fine)
    recording_tab(page, "Richiesta")
    expect(page.locator("#deployment-call-log")).to_contain_text("ciao")
    page.click("#delete-recordings")
    page.click("#dialog-buttons .primary")
    expect(rows).to_have_text(["Nessuna chiamata con debug."])
    assert recordings.ids(data, "d") == set()
    errors.check()
    expect(rows).to_have_text(["Nessuna chiamata con debug e con un errore."])


@pytest.mark.parametrize("locale", ["it-IT", "en-GB"])
def test_the_bar_of_the_log_of_a_deployment_on_a_phone(service, deploy, locale):
    deploy("alfa")
    page = service(locale=locale)
    log_in(page)
    page.set_viewport_size({"width": 390, "height": 800})
    page.click("#toggle-sidebar")
    page.goto(f"{page.base}/console#/p/deployments/d/log")
    page.reload()
    page.locator("#only-deployment-errors").check()
    page.locator("#only-recorded").check()
    expect(page.locator("#deployment-log-caption")).to_have_text(re.compile("con debug e con un errore|debug data and an error"))
    bar = page.locator("#deployment-tab-log > .bar")
    assert bar.evaluate("""bar => {
        const boxes = [...bar.querySelectorAll("#deployment-log-caption, label, button")].map(part => part.getBoundingClientRect());
        const apart = (a, b) => a.right <= b.left || b.right <= a.left || a.bottom <= b.top || b.bottom <= a.top;
        const oneLine = [...bar.querySelectorAll("label")].every(label => label.offsetHeight < 30);
        return bar.scrollWidth <= bar.clientWidth && oneLine && boxes.every((a, i) => boxes.slice(i + 1).every(b => apart(a, b)));
    }""")
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")


def test_a_double_click_opens_a_call_once(recorded, calls):
    id = call_id(calls.post(f"{recorded.base}/d/alfa", data="ciao"))
    open_log(recorded)
    held, panel = hold(recorded, f"**/calls/{id}"), recorded.locator("#deployment-call-log")

    def arrive(request):
        with recorded.expect_response(f"**/calls/{id}"):
            request.continue_()
        recorded.wait_for_timeout(200)

    recorded.locator("#deployment-calls tr button").dblclick()
    recorded.wait_for_timeout(200)
    first, second = held
    arrive(second)
    recording_tab(recorded, "Richiesta")
    expect(panel).to_contain_text("ciao")
    arrive(first)
    expect(recorded.locator("#recording-tabs [aria-selected=true]")).to_have_text("Richiesta")
    expect(panel).to_contain_text("ciao")
    recording_tab(recorded, "Risposta")
    expect(panel).to_contain_text("Esito: 200")
    assert len(readings(recorded)) == 1


def test_a_body_that_is_not_shown_says_why(recorded, calls, data):
    url = f"{recorded.base}/d/alfa"
    image = call_id(calls.post(url, data=b"\xff\xd8\xff" * 500, headers={"content-type": "image/jpeg"}))
    long = call_id(calls.post(url, data="riga\n" * 60_000, headers={"content-type": "text/plain"}))
    upload = {"name": "listino.csv", "mimeType": "text/csv", "buffer": b"x" * 1500}
    form = call_id(calls.post(url, multipart={"campo": "valore", "file": upload}))
    huge = call_id(calls.post(url, multipart={"campo": "x" * 300_000, "file": upload}))
    empty = call_id(calls.post(f"{url}?{'a&' * 27_000}"))  # what does not fit is in the parameters
    whole = recordings.find(data, "d", "alfa", huge)["request"]["size"]
    assert whole > 301_500
    size = f"{whole // 1000}.{whole % 1000:03} byte"
    open_log(recorded)
    panel = recorded.locator("#deployment-call-log")
    for id, shown, hidden in (
        (image, ["Non è testo: image/jpeg, 1500 byte"], ["Corpo vuoto", "Manca"]),
        (long, ["Manca una parte: era troppo lunga. Il corpo intero è di 300.000 byte.", "riga"], ["Non è testo"]),
        (form, ["?campo=valore", "Allegati", "listino.csv · text/csv, 1500 byte", "I campi del modulo sono tra i parametri"], ["Non è testo", "Manca"]),
        (huge, [f"Manca una parte: era troppo lunga. Il corpo intero è di {size}.", "I campi del modulo sono tra i parametri"], ["Non è testo"]),
        (empty, ["Manca una parte: era troppo lunga.", "Corpo vuoto"], ["Il corpo intero"]),
    ):
        choose_call(recorded, id)
        recording_tab(recorded, "Richiesta")
        for text in shown:
            expect(panel).to_contain_text(text)
        for text in hidden:
            expect(panel).not_to_contain_text(text)


@pytest.mark.parametrize("damage, reason", [("expired", "la chiamata non ha dati di debug o sono scaduti"), ("offline", "Il servizio non risponde")])
def test_a_recording_that_cannot_be_read_says_why(recorded, calls, data, damage, reason):
    id = call_id(calls.post(f"{recorded.base}/d/alfa"))
    open_log(recorded)
    choose_call(recorded, id)
    if damage == "expired":
        recordings.delete(data, "d", "alfa")
    else:
        recorded.route("**/recording", lambda route: route.abort())
    panel = recorded.locator("#deployment-call-log")
    for name in ("Richiesta", "Risposta"):
        recording_tab(recorded, name)
        expect(panel.locator(".error")).to_have_text(reason)
        expect(recorded.locator("#save-recording")).to_be_disabled()
        expect(recorded.locator("#no-test")).to_have_text(reason)
        expect(recorded.locator("#no-test")).to_have_class("error")
    recording_tab(recorded, "Messaggi")
    expect(panel).to_contain_text("un messaggio")
    expect(recorded.locator("#toast")).to_be_hidden()
    assert len(readings(recorded)) == 1


def test_a_late_recording_does_not_fill_another_panel(recorded, calls):
    slow, fast = (call_id(calls.post(f"{recorded.base}/d/alfa", data=body)) for body in ("corpo-lento", "corpo-veloce"))
    open_log(recorded)
    panel = recorded.locator("#deployment-call-log")
    held = hold(recorded, f"**/calls/{slow}/recording")

    def arrive():
        with recorded.expect_response(f"**/calls/{slow}/recording"):
            held.pop().continue_()
        recorded.wait_for_timeout(200)

    choose_call(recorded, slow)
    recording_tab(recorded, "Richiesta")
    expect(panel).to_contain_text("In corso")
    recording_tab(recorded, "Messaggi")
    arrive()
    expect(panel).not_to_contain_text("corpo-lento")
    recording_tab(recorded, "Richiesta")
    expect(panel).to_contain_text("corpo-lento")

    choose_call(recorded, fast)  # choosing again forgets
    choose_call(recorded, slow)
    recording_tab(recorded, "Richiesta")
    choose_call(recorded, fast)
    recording_tab(recorded, "Richiesta")
    expect(panel).to_contain_text("corpo-veloce")
    arrive()
    expect(panel).to_contain_text("corpo-veloce")
    expect(panel).not_to_contain_text("corpo-lento")

    choose_call(recorded, slow)
    recording_tab(recorded, "Richiesta")
    recorded.click("#refresh-deployment-log")
    expect(panel).to_have_text("Scegli una chiamata per vederne il log.")
    arrive()
    expect(panel).to_have_text("Scegli una chiamata per vederne il log.")
    expect(recorded.locator("#recording-bar")).to_be_hidden()


def test_late_messages_do_not_fill_another_panel(recorded, calls):
    slow, fast = (call_id(calls.post(f"{recorded.base}/d/alfa")) for _ in range(2))
    open_log(recorded)
    held = hold(recorded, f"**/calls/{slow}")

    def arrive():
        with recorded.expect_response(f"**/calls/{slow}"):
            held.pop().continue_()
        recorded.wait_for_timeout(200)

    pressed = recorded.locator("#deployment-calls tr", has_text=slow).get_by_role("button")
    pressed.click()
    choose_call(recorded, fast)
    recording_tab(recorded, "Richiesta")
    arrive()
    expect(recorded.locator("#deployment-call-log")).to_contain_text(f"Chiamata {fast}")
    expect(recorded.locator("#recording-tabs [aria-selected=true]")).to_have_text("Richiesta")
    expect(recorded.locator("#deployment-calls [aria-current=true]")).to_contain_text(fast)
    pressed.click()
    recorded.click("#refresh-deployment-log")
    expect(recorded.locator("#recording-bar")).to_be_hidden()
    arrive()
    expect(recorded.locator("#deployment-call-log")).to_have_text("Scegli una chiamata per vederne il log.")


def test_another_deployment_does_not_show_the_open_recording(recorded, calls, data):
    parts = {"functions": {"alfa": "1"}, "chains": {}, "variables": None}
    create_deployment(data, "p", "e", parts)
    id = call_id(calls.post(f"{recorded.base}/d/alfa", data="ciao"))
    open_log(recorded)
    choose_call(recorded, id)
    recording_tab(recorded, "Richiesta")
    expect(recorded.locator("#deployment-call-log")).to_contain_text("ciao")
    recorded.route("**/deployments/e/calls*", lambda route: route.abort())
    recorded.click("#deployments >> text=e")
    recorded.click("#deployment-tabs >> text=Log")
    expect(recorded.locator("#toast")).to_have_text("Il servizio non risponde")
    expect(recorded.locator("#deployment-title")).to_have_text("e")
    for box in ("#recording-bar", "#deployment-calls tr"):
        expect(recorded.locator(box)).to_be_hidden()
    expect(recorded.locator("#deployment-call-log")).to_be_empty()


def test_the_tabs_of_a_recording_from_the_keyboard(recorded, calls):
    id = call_id(calls.post(f"{recorded.base}/d/alfa", data="ciao"))
    open_log(recorded)
    recorded.locator("#deployment-calls button").focus()
    recorded.keyboard.press("Enter")
    expect(recorded.locator("#recording-bar")).to_be_visible()
    recorded.keyboard.press("Tab")
    panel = recorded.locator("#deployment-call-log")
    for key, name, shown in (("ArrowRight", "Richiesta", "POST"), ("ArrowRight", "Risposta", "Esito: 200"), ("ArrowRight", "Messaggi", "un messaggio"), ("ArrowLeft", "Risposta", "Esito: 200")):
        recorded.keyboard.press(key)
        tab = recorded.locator("#recording-tabs").get_by_role("tab", name=name)
        expect(tab).to_be_focused()
        expect(tab).to_have_attribute("aria-selected", "true")
        expect(panel).to_contain_text(shown)
    recorded.keyboard.press("Tab")
    expect(recorded.get_by_role("button", name="Salva come test")).to_be_focused()
    recorded.keyboard.press("Tab")
    expect(recorded.locator("#delete-recordings")).to_be_focused()
    recorded.keyboard.press("Tab")
    expect(recorded.get_by_role("region", name="Log della chiamata")).to_be_focused()
    assert readings(recorded) == [f"{recorded.base}/api/calls/{id}/recording"]


@pytest.mark.parametrize("menu, width", [("open", 1280), ("open", 800), ("closed", 390)])
def test_what_is_recorded_is_only_text(recorded, calls, menu, width):
    """It is not run, and it does not make the page wider, however long it is."""
    recorded.set_viewport_size({"width": width, "height": 800})
    script, long = "<img src=x onerror=\"document.title='run'\"><script>document.title='run'</script>", "w" * 5000
    headers = {"content-type": "text/html", "x-long": long, "x-html": script}
    url = f"{recorded.base}/d/alfa/{long[:500]}"
    call = call_id(calls.post(url, params={"p": script, "other": long}, data=script + long, headers=headers))
    if menu == "closed":
        recorded.click("#toggle-sidebar")
    wide = """() => [document.scrollingElement, ...document.querySelectorAll("#deployment-page, #deployment-tab-log, #deployment-tab-log > *, #deployment-tab-log .split > *, #recording-bar, #deployment-call-log, #deployment-paused *")]
        .filter((box) => box.checkVisibility() && box.scrollWidth > box.clientWidth + 1 && getComputedStyle(box).display !== "inline").map((box) => box.id || box.className || box.tagName)"""
    open_log(recorded)
    assert recorded.evaluate(wide) == []
    choose_call(recorded, call)
    panel = recorded.locator("#deployment-call-log")
    for name, line in (("Richiesta", f"p={script}".replace("&", "%26")), ("Risposta", "Esito: 200")):
        recording_tab(recorded, name)
        expect(panel).to_contain_text(line)
        expect(panel).to_contain_text(script + long)
        assert recorded.evaluate(wide) == [], name
        assert panel.evaluate("box => { const top = box.scrollTop; box.scrollTop = box.scrollHeight; return top; }") == 0  # each tab from its beginning
        assert panel.evaluate("box => box.clientHeight") >= 100
    expect(panel.locator("img, script")).to_have_count(0)
    assert "run" not in recorded.title()


def test_recordings_are_deleted(recorded, calls, data):
    url = f"{recorded.base}/d/alfa"
    first, _ = call_id(calls.post(url)), call_id(calls.post(url))
    open_log(recorded)
    marks, notice = recorded.locator("#deployment-calls .sign"), recorded.locator("#deployment-paused")
    expect(marks).to_have_count(2)
    expect(notice).to_contain_text("2 chiamate su 100")
    choose_call(recorded, first)
    recorded.click("#delete-recordings")
    dialog = recorded.get_by_role("dialog", name="Eliminare i dati di debug di alfa in d?")
    expect(dialog).to_contain_text("Se il debug è acceso, si spegne")
    recorded.click("#dialog-buttons >> text=Annulla")
    expect(dialog).to_be_hidden()
    expect(marks).to_have_count(2)
    recorded.click("#delete-recordings")
    confirm = recorded.locator("#dialog-buttons .primary")
    expect(confirm).to_have_text("Elimina")
    expect(confirm).to_have_css("background-color", "rgb(179, 38, 30)")
    confirm.click()
    expect(marks).to_have_count(0)
    expect(notice).to_be_hidden()
    expect(recorded.locator("#recording-bar")).to_be_hidden()
    expect(recorded.locator("#deployment-call-log")).to_be_focused()
    expect(recorded.locator("#deployment-calls tr")).to_have_count(2)  # the log stays
    assert recordings.ids(data, "d") == set() and recordings.debugging(data, "d") == {}


@pytest.mark.parametrize("scheme", ["light", "dark"])
def test_the_buttons_of_the_debug_are_readable(recorded, calls, scheme):
    recorded.emulate_media(color_scheme=scheme)
    call = call_id(calls.post(f"{recorded.base}/d/alfa"))
    open_log(recorded)
    choose_call(recorded, call)
    assert contrast(recorded, "#delete-recordings", "color", "backgroundColor", under="body") >= 4.5
    assert contrast(recorded, "#deployment-calls .sign", "color", "backgroundColor", under="body") >= 3
    actions_ = "#delete-recordings, #deployment-paused button, #debug-deployment"
    for button in recorded.locator(actions_).all():
        expect(button.locator(".icon")).to_have_count(1)
        expect(button).not_to_be_empty()
    recorded.click("#delete-recordings")
    assert contrast(recorded, "#dialog-buttons .primary", "color", "backgroundColor") >= 4.5


# ---------- a recorded call becomes a test ----------

# answers with all that it receives
ECHO = """
def handler(event, context):
    body = event.body.decode(errors="replace")
    return {"method": event.method, "path": event.path, "params": event.params, "body": body, "type": event.headers.get("content-type"), "files": list(event.files)}
"""
WEB_FORM = "application/x-www-form-urlencoded"
UPLOAD = "".join(
    f"--xx\r\nContent-Disposition: form-data; name={head}\r\n\r\n{text}\r\n"
    for head, text in (('"campo"', "1"), ('"vuoto"', ""), ('"campo"', " è = 2"), ('"listino"; filename="a.csv"\r\nContent-Type: text/csv', "x;y"))
) + "--xx--\r\n"


@pytest.fixture
def echo(recorded, deploy):
    """Like `recorded`, with a function that answers with its request."""
    deploy("alfa", ECHO, "methods: [GET, POST, PUT, DELETE]")
    return recorded


def send(page, method, rest="", type=None, body=None, name="alfa"):
    """A call as it is written here: a browser, or a library, would add a type or correct the address. Its id and its answer."""
    connection = http.client.HTTPConnection(page.base.removeprefix("http://"))
    headers = {TOKEN_HEADER: call_token(page.data)} | ({"content-type": type} if type else {})
    connection.request(method, f"/d/{name}{rest}", body.encode() if isinstance(body, str) else body, headers)
    with connection.getresponse() as response:
        assert response.status == 200, response.read()
        return response.headers["x-call-id"], response.read()


def save_test(page):
    return page.locator("#save-recording")


def ask_for_a_test(page, id):
    """The dialog for a recorded call, whose log is opened first."""
    open_log(page)
    choose_call(page, id)
    save_test(page).click()
    dialog = page.get_by_role("dialog", name="Salvare la richiesta come test di alfa?")
    expect(dialog).to_be_visible()
    return dialog


def write_test(project, name, **test):
    folder = project / "functions/alfa/tests"
    folder.mkdir(exist_ok=True)
    (folder / f"{name}.json").write_text(json.dumps(test))


@pytest.mark.parametrize("call, changed", [
    pytest.param(("POST", "/ordini%20nuovi/a%2Fb%25?sconto=10&nome=A%26B+%C3%A8&sconto=20&vuoto=", "application/json; charset=utf-8", '{"customer":  "Ada"}\n'), {}, id="json"),
    pytest.param(("POST", "?campo=1&altro=x", WEB_FORM, "campo=2&&campo=3+%26&vuoto&altro=x&campo=1"), {}, id="form"),
    pytest.param(("POST", "", WEB_FORM.upper(), "?a=1&b=%E8"), {}, id="odd form"),
    pytest.param(("GET", "/a//b/?b=1&a=&b=2", None, None), {}, id="no body"),
    pytest.param(("DELETE", "?x=1", "application/json", None), {}, id="only the type"),
    pytest.param(("GET", "?x=1", "multipart/form-data; boundary=xx", None), {"type": None}, id="only the type of a form"),
    pytest.param(("PUT", "", None, "\n  due\n\nrighe \u00e8\n"), {"type": "application/octet-stream"}, id="no type"),
])  # fmt: skip
def test_a_recorded_call_becomes_a_test(echo, call, changed):
    id, answer = send(echo, *call)
    dialog = ask_for_a_test(echo, id)
    expect(dialog).not_to_contain_text("allegati")
    expect(dialog.get_by_label("Nome")).to_have_value(f"{call[0]} 1")
    dialog.get_by_label("Nome").fill(" ordine ")
    echo.keyboard.press("Enter")
    at(echo, "/p/functions/alfa/test", "work")
    expect(echo.locator("#test-choice")).to_have_value("ordine")
    expect(echo.locator("#toast")).to_have_text("Test «ordine» salvato")
    expect_marks(echo)
    echo.click("#run")
    expect(echo.locator("#outcome")).to_contain_text("OK 200")
    again = json.loads(echo.locator("#result-body pre").inner_text())
    assert again == json.loads(answer) | changed
    assert list(again["params"]) == list(json.loads(answer)["params"])
    assert len(readings(echo)) == 1


def test_a_form_with_attachments_becomes_a_test_without_them(echo, project):
    id, answer = send(echo, "POST", "/x?campo=0", "multipart/form-data; boundary=xx", UPLOAD)
    dialog = ask_for_a_test(echo, id)
    expect(dialog).to_contain_text("allegati")
    dialog.get_by_label("Nome").fill("modulo")
    dialog.get_by_role("button", name="Salva").click()
    expect(echo.locator("#test-type")).to_have_value("multipart/form-data")
    expect(echo.locator("#test-params")).to_have_value("")
    expect(echo.locator("#test-body")).to_have_value("campo=0\ncampo=1\ncampo= è = 2\nvuoto=")
    expect(echo.locator("#test-files li")).to_have_count(0)
    assert saved_test(project, "modulo")["files"] == []
    echo.fill("#test-file-field", "listino")
    echo.set_input_files("#test-file", {"name": "a.csv", "mimeType": "text/csv", "buffer": b"x;y"})
    expect(echo.locator("#test-files li")).to_have_count(1)
    echo.click("#run")
    expect(echo.locator("#outcome")).to_contain_text("OK 200")
    first, again = json.loads(answer), json.loads(echo.locator("#result-body pre").inner_text())
    for same in ("method", "path", "params", "files"):
        assert again[same] == first[same]
    assert first["params"] == {"campo": ["0", "1", " è = 2"], "vuoto": ""} and first["files"] == ["listino"]


def test_a_request_that_a_test_cannot_repeat_says_why(echo):
    lines, path = "un parametro cambierebbe nel modulo dei test", "il percorso ha «.», «..», un ritorno a capo o, in fondo, uno spazio"
    cases = [
        (("POST", "", "image/png", b"\x89PNG\r\n\x1a\n\x00"), "il corpo non è testo"),
        (("POST", "", "multipart/mixed; boundary=xx", UPLOAD), "il corpo non è testo"),
        (("POST", "", "text/plain", "riga\n" * 60_000), "ne manca una parte perché era troppo lunga"),
        (("POST", "?" + "a&" * 27_000), "ne manca una parte perché era troppo lunga"),
        (("GET", "", "application/json", "{}"), "il browser non manda un corpo con GET"),
        (("GET", "", WEB_FORM, "a=1"), "il browser non manda un corpo con GET"),
        (("POST", "", "text/csv", "a;b\r\n1;2\r\n"), "il corpo va a capo come su Windows"),
        (("POST", "?nota=due%0Arighe"), lines),
        (("POST", "?nota=due%0Drighe"), lines),
        (("POST", "?a%3Db=1"), lines),
        (("POST", "?%20a=1"), lines),
        (("POST", "", WEB_FORM, "ok=1&nota=due%0D%0Arighe"), None),  # in the body as it is
        (("POST", "", "multipart/form-data; boundary=xx", UPLOAD.replace(" è = 2", "due\r\nrighe")), lines),
        (("POST", "", "multipart/form-data; boundary=xx", UPLOAD.replace('"campo"', '"c\\"d"')), lines),
        (("POST", "/a%20"), path),
        (("POST", "/a%0Db"), path),
        (("POST", "/a/%2E%2E/b"), path),
    ]
    sent = [(send(echo, *call)[0], reason) for call, reason in cases]
    open_log(echo)
    button = save_test(echo)
    for id, reason in sent:
        choose_call(echo, id)
        expect(button).to_be_enabled()
        expect(echo.locator("#no-test")).to_be_empty()
        button.click()
        if reason is None:
            expect(echo.locator("#dialog")).to_be_visible()
            echo.keyboard.press("Escape")
            expect(button).to_be_focused()
            continue
        expect(echo.locator("#no-test")).to_have_text(re.compile(f"^Non può diventare un test: {re.escape(reason)}"))
        expect(button).to_be_disabled()
        expect(button).to_have_accessible_description(re.compile(re.escape(reason)))
        expect(echo.get_by_role("status").filter(has_text=reason)).to_be_visible()
        expect(button).to_be_focused()  # who does not see the page is still on it, and hears why
        expect(echo.locator("#recording-tabs [aria-selected=true]")).to_have_text("Messaggi")
        echo.keyboard.press("Enter")
        expect(echo.locator("#dialog")).to_be_hidden()
    assert len(readings(echo)) == len(cases)


def test_the_reason_is_there_as_soon_as_a_tab_has_read(echo):
    image, text = send(echo, "POST", "", "image/png", b"\xff\x00")[0], send(echo, "POST", "", "text/plain", "ciao")[0]
    open_log(echo)
    choose_call(echo, image)
    expect(save_test(echo)).to_be_enabled()
    recording_tab(echo, "Risposta")
    expect(save_test(echo)).to_be_disabled()
    expect(echo.locator("#no-test")).to_contain_text("il corpo non è testo")
    recording_tab(echo, "Messaggi")
    expect(echo.locator("#no-test")).to_be_visible()

    held = hold(echo, f"**/calls/{image}/recording")
    for arrive in ("continue_", "abort"):  # it is read, or it cannot be
        choose_call(echo, image)
        expect(echo.locator("#no-test")).to_be_empty()
        recording_tab(echo, "Richiesta")
        choose_call(echo, text)
        getattr(held.pop(), arrive)()
        echo.wait_for_timeout(300)
        expect(save_test(echo)).to_be_enabled()  # the reason was about the other one
        expect(echo.locator("#no-test")).to_be_empty()


def test_a_step_of_a_chain_becomes_a_test(echo, deploy, write_chain, make, project):
    for name, code, yaml in (("prima", "from litefunc import Response\ndef handler(event, context): return Response(event.body, event.headers['content-type'])", ""), ("lettura", ECHO, "methods: [GET]")):
        make(name, code, yaml)
        publish(project, name)
    write_chain("festa", "prima", {"function": "alfa", "params": {"a": ["1", "2"], "b": "3"}}, "lettura")
    write_chain("modulo", {"function": "alfa", "params": {"a": "9"}})
    deploy()
    recordings.start(echo.data, "d", "lettura", 60, 100)

    def step(name, chain, type, body):
        """The call of a function made by a chain."""
        found = lambda: {file.stem for file in (engine_folder(echo.data) / "debug/d" / name).glob("*/*.json")}
        before = found()
        send(echo, "POST", "", type, body, name=chain)
        [id] = found() - before
        return id

    fine = step("alfa", "festa", "application/json", '{"x": 1}')
    changed = {
        step("alfa", "festa", WEB_FORM, "a=1"): "i parametri non sono i campi del modulo",  # only the first step reads them
        step("alfa", "modulo", WEB_FORM, "a=1"): "i parametri non sono i campi del modulo",  # the chain has changed one
        step("lettura", "festa", "text/plain", "ciao"): "il browser non manda un corpo con GET",
    }
    open_log(echo)
    for id, reason in changed.items():
        choose_call(echo, id)
        save_test(echo).click()
        expect(echo.locator("#no-test")).to_contain_text(reason)
    ask_for_a_test(echo, fine).get_by_label("Nome").fill("passo")
    echo.keyboard.press("Enter")
    expect(echo.locator("#test-choice")).to_have_value("passo")
    echo.click("#run")
    expect(echo.locator("#outcome")).to_contain_text("OK 200")
    again = json.loads(echo.locator("#result-body pre").inner_text())
    assert (again["method"], again["path"], again["params"], again["type"], again["body"]) == ("POST", "", {"a": ["1", "2"], "b": "3"}, "application/json", '{"x": 1}')


def test_the_name_of_the_test_is_checked_in_the_dialog(echo, project):
    write_test(project, "ordine", method="GET")
    id, _ = send(echo, "POST", "?a=1")
    dialog = ask_for_a_test(echo, id)
    name, confirm, problem = dialog.get_by_label("Nome"), dialog.get_by_role("button", name="Salva"), echo.locator("#dialog-error")
    expect(name).to_be_focused()
    for shown in ("non scade", "«read»", "Git", "dati personali"):
        expect(dialog).to_contain_text(shown)
    for empty in ("", "   "):
        name.fill(empty)
        confirm.click()
        expect(dialog).to_be_visible()
        assert not name.evaluate("field => field.validity.valid")
    expect(problem).to_have_count(0)
    for wrong, reason in (("ordine", "Esiste già un test di nome «ordine»."), ("a/b", "Il nome di un test non può contenere «/»")):
        name.fill(wrong)
        confirm.click()
        expect(problem).to_have_text(reason)
        expect(name).to_be_focused()
        expect(name).to_have_value(wrong)
    assert saved_test(project, "ordine") == {"method": "GET"}  # nothing is replaced
    expect(name).to_have_attribute("maxlength", "60")  # as in the form of the tests
    name.fill("altro")
    confirm.click()
    expect(echo.locator("#test-choice")).to_have_value("altro")
    expect(echo.locator("#test-choice option")).to_have_text(["altro", "ordine", "+ Nuovo test"])
    expect(echo.locator("#test-choice hr + option")).to_have_text("+ Nuovo test")  # it is not one of the tests: a line sets it apart
    assert saved_test(project, "altro") == {"method": "POST", "path": "", "params": [["a", "1"]], "type": "", "body": "", "fields": [], "files": []}


@pytest.mark.parametrize("damage, reason", [("expired", "la chiamata non ha dati di debug o sono scaduti"), ("offline", "Il servizio non risponde")])
def test_a_recording_that_cannot_be_read_does_not_become_a_test(echo, data, project, damage, reason):
    id, _ = send(echo, "POST")
    open_log(echo)
    choose_call(echo, id)
    if damage == "expired":
        recordings.delete(data, "d", "alfa")
    else:
        echo.route("**/recording", lambda route: route.abort())
    save_test(echo).click()
    expect(echo.locator("#no-test")).to_have_text(reason)
    expect(echo.locator("#no-test")).to_have_class("error")
    expect(save_test(echo)).to_be_disabled()
    expect(echo.locator("#dialog")).to_be_hidden()
    expect(echo.locator("#toast")).to_be_empty()
    recording_tab(echo, "Richiesta")
    expect(echo.locator("#deployment-call-log .error")).to_have_text(reason)
    assert len(readings(echo)) == 1 and not (project / "functions/alfa/tests").exists()


def test_a_function_that_is_gone_is_said_in_the_dialog(echo, project):
    id, _ = send(echo, "POST")
    dialog = ask_for_a_test(echo, id)
    shutil.rmtree(project / "functions/alfa")
    dialog.get_by_label("Nome").fill("ordine")
    echo.keyboard.press("Enter")
    expect(echo.locator("#dialog-error")).to_contain_text("alfa")
    echo.keyboard.press("Escape")
    expect(dialog).to_be_hidden()
    at(echo, "/p/deployments/d/log", "deployment-page")
    assert not (project / "functions/alfa").exists()


def test_a_double_click_asks_for_one_test(echo, project):
    id, _ = send(echo, "POST")
    open_log(echo)
    choose_call(echo, id)
    held = hold(echo, "**/recording")
    save_test(echo).dblclick()
    echo.wait_for_timeout(200)
    [reading] = held
    reading.continue_()
    dialog = echo.locator("#dialog")
    expect(dialog).to_be_visible()
    echo.click("#dialog-buttons >> text=Annulla")
    echo.wait_for_timeout(200)
    expect(dialog).to_be_hidden()
    expect(save_test(echo)).to_be_focused()

    save_test(echo).click()  # it can still be asked again
    echo.locator("#dialog input").fill("ordine")
    echo.keyboard.press("Enter")
    echo.keyboard.press("Enter")
    expect(echo.locator("#test-choice")).to_have_value("ordine")
    echo.wait_for_timeout(200)
    expect(dialog).to_be_hidden()
    expect(echo.locator("#work")).to_be_focused()
    expect(echo.locator("#outcome")).to_be_empty()  # and nothing has run
    assert len(readings(echo)) == 1


@pytest.mark.parametrize("elsewhere", ["#functions >> text=alfa", "#deployment-tabs >> text=Versioni"])
def test_a_late_recording_does_not_ask_on_another_page(echo, elsewhere):
    id, _ = send(echo, "POST")
    open_log(echo)
    choose_call(echo, id)
    held = hold(echo, "**/recording")
    save_test(echo).click()
    echo.click(elsewhere)
    expect(echo.locator("#deployment-tab-log")).to_be_hidden()
    with echo.expect_response("**/recording"):
        held.pop().continue_()
    echo.wait_for_timeout(300)
    expect(echo.locator("#dialog")).to_be_hidden()


def write_a_test(page, project):
    """alfa is open, with two saved tests, and the first has something more, not saved. Then the log of d is opened without leaving the console."""
    write_test(project, "uno", method="GET")
    write_test(project, "zeta", method="GET")
    page.goto(f"{page.base}/console#/p/functions/alfa/test")
    page.reload()
    expect(page.locator("#test-choice")).to_have_value("uno")
    page.fill("#test-params", "mio=1")
    page.click("#deployments >> text=d")
    page.click("#deployment-tabs >> text=Log")


def name_the_test(page, id, name="ordine"):
    choose_call(page, id)
    save_test(page).click()
    page.locator("#dialog input").fill(name)
    page.keyboard.press("Enter")


@pytest.mark.parametrize("answer", ["Annulla", "Scarta", "Salva"])
def test_the_test_being_written_is_not_lost(echo, project, answer):
    id, _ = send(echo, "POST", "?a=1")
    write_a_test(echo, project)
    name_the_test(echo, id)
    expect(echo.locator("#dialog-content")).to_have_text("«uno» ha modifiche non salvate.")
    assert saved_test(project, "ordine")["params"] == [["a", "1"]]  # already there, whatever the answer
    echo.click(f"#dialog-buttons >> text={answer}")
    choice, params = echo.locator("#test-choice"), echo.locator("#test-params")
    if answer == "Annulla":
        expect(echo.locator("#toast")).to_have_text("Test «ordine» salvato")
        at(echo, "/p/deployments/d/log", "deployment-page")
        expect(save_test(echo)).to_be_focused()
        echo.click("#functions >> text=alfa")
        expect(choice).to_have_value("uno")
        expect(params).to_have_value("mio=1")
        expect_marks(echo, "Test")
    else:
        at(echo, "/p/functions/alfa/test", "work")
        expect(choice).to_have_value("ordine")
        expect(params).to_have_value("a=1")
        expect_marks(echo)
    expect(choice.locator("option")).to_have_text(["ordine", "uno", "zeta", "+ Nuovo test"])
    assert saved_test(project).get("params") == ([["mio", "1"]] if answer == "Salva" else None)


def test_the_files_being_written_stay_open_behind_the_new_test(echo, project):
    id, _ = send(echo, "POST", "?a=1")
    echo.click("#functions >> text=alfa")
    echo.click("#editor .view-lines")
    echo.keyboard.press("ControlOrMeta+a")
    echo.keyboard.insert_text("handler = 'mio'")
    expect_marks(echo, "Codice")
    echo.click("#deployments >> text=d")
    echo.click("#deployment-tabs >> text=Log")
    name_the_test(echo, id)
    at(echo, "/p/functions/alfa/test", "work")
    expect(echo.locator("#test-choice")).to_have_value("ordine")
    expect(echo.locator("#test-params")).to_have_value("a=1")
    expect_marks(echo, "Codice")  # nothing was lost, so nothing was asked
    section(echo, "Codice")
    expect(echo.locator("#editor .view-lines")).to_contain_text("mio")


def test_another_function_being_written_is_not_lost(echo, project, make):
    make("beta")
    id, _ = send(echo, "POST")
    echo.goto(f"{echo.base}/console#/p/functions/beta/test")
    echo.reload()
    expect(echo.locator("#title")).to_have_text("beta")
    echo.fill("#test-params", "mio=1")
    echo.click("#deployments >> text=d")
    echo.click("#deployment-tabs >> text=Log")
    name_the_test(echo, id)
    expect(echo.locator("#dialog-content")).to_have_text("«beta» ha modifiche non salvate.")
    echo.click("#dialog-buttons >> text=Annulla")
    at(echo, "/p/deployments/d/log", "deployment-page")
    expect(echo.locator("#toast")).to_have_text("Test «ordine» salvato")
    assert saved_test(project, "ordine")["method"] == "POST"
    echo.click("#functions >> text=beta")
    expect(echo.locator("#test-params")).to_have_value("mio=1")
    expect(echo.locator("#test-choice option")).to_have_text(["(senza nome)"])


@pytest.mark.parametrize("scheme", ["light", "dark"])
def test_the_dialog_of_a_recorded_test_is_only_text(echo, scheme):
    """What strangers have sent is not run in the form of the tests either."""
    echo.emulate_media(color_scheme=scheme)
    echo.set_viewport_size({"width": 390, "height": 800})
    script = "<img src=x onerror=\"document.title='run'\"><script>document.title='run'</script>"
    image, page_ = send(echo, "POST", "", "image/png", b"\xff\x00")[0], send(echo, "POST", f"/{quote(script)}?p={quote(script)}", f"text/html;x={script}", script)[0]
    echo.click("#toggle-sidebar")
    open_log(echo)
    choose_call(echo, image)
    assert contrast(echo, "#save-recording", "color", "backgroundColor", under="body") >= 4.5
    save_test(echo).click()
    expect(echo.locator("#no-test")).to_be_visible()
    assert contrast(echo, "#no-test", "color", "backgroundColor", under="body") >= 4.5
    assert echo.locator("#deployment-call-log").evaluate("box => box.clientHeight") >= 100  # there is still room to read
    assert echo.evaluate("document.documentElement.scrollWidth <= innerWidth")
    name_the_test(echo, page_, "x" * 60)
    expect(echo.locator("#test-body")).to_have_value(script)
    expect(echo.locator("#test-path")).to_have_value(f"/{script}")
    expect(echo.locator("#test-type")).to_have_value(f"text/html;x={script}")
    expect(echo.locator("#work img, #work script")).to_have_count(0)
    assert "run" not in echo.title()


def day(days=0) -> str:
    """As the list shows it in Italian."""
    return (date.today() + timedelta(days)).strftime("%d/%m/%Y")


def open_tokens(page):
    page.click("#open-tokens")
    expect(page.locator("#tokens")).to_be_visible()


def new_token(page, name):
    open_tokens(page)
    page.click("#add-token")
    expect(page.locator("#token-grants tbody tr").first).to_be_visible()
    page.fill("#token-name", name)


def grant(page, permission, place):
    return page.get_by_role("checkbox", name=f"{permission} su {place}", exact=True)


def create_token(page, copied=True):
    """The secret of the token that the form describes. Until it is copied, leaving the page asks first."""
    page.click("#token-form button.primary")
    expect(page.locator("#token-created")).to_be_visible()
    if copied:
        page.locator("#token-secret").dispatch_event("copy")
    return page.locator("#token-secret").text_content()


def status_with(browser, page, secret):
    context = browser.new_context(extra_http_headers={TOKEN_HEADER: secret})
    status = context.request.get(f"{page.base}/api/projects").status
    context.close()
    return status


def test_create_a_token(browser, console, data, project):
    create_deployment(data, "p", "negozio", {"functions": {"alfa": publish(project, "alfa")}, "chains": {}, "variables": None})
    expect(console.locator("#open-monitor + #open-tokens")).to_have_text("Token")
    new_token(console, "ci")
    expect(console.locator("#open-tokens")).to_have_attribute("aria-current", "true")
    expect(console).to_have_title("Nuovo token – LiteFunc")
    grant(console, "deploy", "p/negozio").check()
    expect(console.locator("#token-expiry option:checked")).to_have_text("90 giorni")
    secret = create_token(console)
    expect(console.locator("#token-done")).to_have_text("Token «ci» creato. Copialo adesso: non potrai più vederlo.")
    expect(console.locator("#copy-token")).to_be_focused()
    assert secret.startswith("lf_") and status_with(browser, console, secret) == 200
    console.context.grant_permissions(["clipboard-read", "clipboard-write"])
    console.click("#copy-token")
    expect(console.locator("#toast")).to_have_text("Token copiato")
    assert console.evaluate("navigator.clipboard.readText()") == secret
    assert secret not in console.url + console.evaluate("JSON.stringify([localStorage, sessionStorage])")

    console.click("#create-token")  # another one takes the place of the first secret
    expect(console.locator("#token-secret")).not_to_have_text(secret)
    assert secret not in console.content()
    console.click("#copy-token")
    open_tokens(console)
    assert "lf_" not in console.content()
    row = console.locator("#token-rows tr").filter(has_text="p/negozio").first
    expect(row.locator("td").nth(2)).to_have_text("p/negozio: deploy")
    expect(row.locator("td").nth(4)).to_have_text(day(90))


@pytest.mark.parametrize("leave", ["#open-monitor", "#open-tokens", "pagehide", "expired session"])
def test_secret_leaves_the_document(console, leave):
    new_token(console, "ci")
    grant(console, "read", "tutti i progetti").check()
    create_token(console)
    if leave == "pagehide":  # the Back button of the browser can bring the page back from its cache
        console.evaluate("dispatchEvent(new PageTransitionEvent('pagehide'))")
    elif leave == "expired session":  # found by what the page does by itself, when the window comes back
        expire(console)
        console.evaluate("dispatchEvent(new Event('focus'))")
        expect(console.locator("#login")).to_be_visible()
    else:
        console.click(leave)
    expect(console.locator("#token-secret")).to_have_text("")
    assert "lf_" not in console.content()


def test_secret_without_a_clipboard(console, data):
    """As from another computer over http: the secret is reached and copied from the keyboard."""
    for number in range(20):  # the result is below the fold
        (data / f"projects/project-{number}").mkdir()
    console.add_init_script("Object.defineProperty(Navigator.prototype, 'clipboard', {get: () => undefined})")
    console.reload()
    new_token(console, "ci")
    grant(console, "read", "tutti i progetti").check()
    secret = create_token(console)
    shown = console.locator("#token-secret")
    expect(console.locator("#copy-token")).to_be_hidden()
    expect(shown).to_be_focused()
    expect(shown).to_be_in_viewport()
    expect(shown).to_have_accessible_description("Token «ci» creato. Copialo adesso: non potrai più vederlo.")
    assert console.evaluate("getSelection().toString()") == secret
    console.keyboard.press("Shift+Tab")
    console.keyboard.press("Tab")
    expect(shown).to_be_focused()


def test_rows_of_the_deployments(console, data, project):
    create_deployment(data, "p", "negozio", {"functions": {"alfa": publish(project, "alfa")}, "chains": {}, "variables": None})
    (data / "projects/vuoto").mkdir()
    new_token(console, "ci")
    rows = console.locator("#token-grants tbody tr")
    expect(rows.locator("th")).to_have_text(["Tutti i progetti (anche futuri)", "p", "solo negozio", "vuoto"])
    expect(rows.nth(2).locator("input")).to_have_count(2)
    expect(grant(console, "call", "p/negozio")).to_be_visible()
    expect(grant(console, "read", "p/negozio")).to_have_count(0)
    expect(rows.nth(2).locator("[aria-hidden=true]")).to_have_count(4)
    expect(rows.nth(3).locator("input")).to_have_count(5)
    expect(rows.nth(0).locator("input")).to_have_count(6)
    # the deployments of a project cannot be read: its row stays
    console.route("**/api/projects/p/deployments", lambda route: route.fulfill(status=500, json={"error": {"message": "no"}}))
    console.click("#open-tokens")
    console.click("#dialog-buttons >> text=Scarta")
    new_token(console, "ci")
    expect(rows.locator("th")).to_have_text(["Tutti i progetti (anche futuri)", "p", "vuoto"])


def test_monitor_token_from_the_keyboard(console, data, project):
    create_deployment(data, "p", "negozio", {"functions": {"alfa": publish(project, "alfa")}, "chains": {}, "variables": None})
    new_token(console, "zabbix")
    expect(console.locator("#token-grants thead th").last).to_contain_text("monitor")
    expect(console.locator("#token-grants input[value=monitor]")).to_have_count(1)  # not on a project or a deployment
    box = grant(console, "monitor", "tutti i progetti")
    for _ in range(12):
        console.keyboard.press("Tab")
        if box.evaluate("box => box === document.activeElement"):
            break
    expect(box).to_be_focused()
    console.keyboard.press("Space")
    console.locator("#token-form button.primary").focus()
    console.keyboard.press("Enter")
    expect(console.locator("#token-created")).to_be_visible()
    assert [token.permissions for token in Tokens(data).list() if token.name == "zabbix"] == [{"*": ["monitor"]}]
    assert not console.locator("#token-strong").is_visible()


def test_every_project_includes_the_others(console, data, project):
    create_deployment(data, "p", "negozio", {"functions": {"alfa": publish(project, "alfa")}, "chains": {}, "variables": None})
    new_token(console, "ci")
    every, one, only = (grant(console, "call", place) for place in ("tutti i progetti", "p", "p/negozio"))
    one.check()
    expect(every).not_to_be_checked()  # it would be also about the projects to come
    every.check()
    for box in (one, only):
        expect(box).to_be_checked()
        expect(box).to_be_disabled()
    expect(grant(console, "read", "p")).to_be_enabled()
    every.uncheck()
    expect(one).to_be_checked()
    expect(only).not_to_be_checked()
    for box in (one, only):
        expect(box).to_be_enabled()
    every.check()
    grant(console, "read", "p").check()
    create_token(console)
    [token] = [token for token in Tokens(data).list() if token.name == "ci"]
    assert token.permissions == {"*": ["call"], "p": ["read"]}


def test_the_list_of_tokens_can_be_sorted(console, data):
    for name, expires in (("beta", None), ("Alfa", "2030-01-01T00:00:00Z"), ("gamma", "2029-01-01T00:00:00Z")):
        Tokens(data).create(name, "management", {}, expires)
    file = data / "tokens.json"
    entries = json.loads(file.read_text())
    for day_, entry in enumerate(entries.values(), 1):
        entry["created"] = f"2026-01-0{day_}T00:00:00Z"
    file.write_text(json.dumps(entries))
    open_tokens(console)
    names = console.locator("#token-rows td:first-child")
    sort = lambda name: console.locator("#token-list thead").get_by_role("button", name=name).click()
    expect(names).to_have_text(["gamma", "Alfa", "beta", "console"])
    expect(console.locator("#token-filter")).to_be_hidden()  # none has expired
    sort("Nome")
    expect(names).to_have_text(["Alfa", "beta", "console", "gamma"])
    expect(console.locator("[data-sort=name]")).to_have_attribute("aria-sort", "ascending")
    sort("Nome")
    expect(names).to_have_text(["gamma", "console", "beta", "Alfa"])
    sort("Scade")
    expect(names).to_have_text(["gamma", "Alfa", "beta", "console"])  # the last two never expire
    expect(console.locator("[aria-sort]")).to_have_count(1)
    sort("Creato")
    expect(names).to_have_text(["console", "beta", "Alfa", "gamma"])


@pytest.mark.parametrize("scheme", ["light", "dark"])
@pytest.mark.parametrize("locale", ["it-IT", "en-US"])
def test_the_table_of_permissions_fits(service, data, locale, scheme):
    name = "x" * 63
    (data / "projects" / name).mkdir()
    page = service(locale=locale)
    page.emulate_media(color_scheme=scheme)
    page.set_viewport_size({"width": 800, "height": 900})
    log_in(page)
    page.click("#open-tokens")
    page.click("#add-token")
    expect(page.locator("#token-grants tbody tr")).to_have_count(3)
    assert page.locator("#token-grants").evaluate("""table => {
        const edge = table.closest(".content").getBoundingClientRect().right;
        const cells = [...table.rows].map(row => [...row.cells].map(cell => cell.getBoundingClientRect()));
        return table.getBoundingClientRect().right <= edge && document.documentElement.scrollWidth <= innerWidth
            && cells.every(row => row.every((cell, i) => i === 0 || cell.left >= row[i - 1].right - 1));
    }""")


@pytest.mark.parametrize("locale", ["it-IT", "en-US"])
def test_every_permission_is_explained(service, locale):
    """With the words of the guide, and a screen reader finds them from the table."""
    page = service(locale=locale)
    page.set_viewport_size({"width": 800, "height": 900})
    log_in(page)
    page.click("#open-tokens")
    page.click("#add-token")
    expect(page.locator("#token-grants tbody tr").first).to_be_visible()
    meaning = page.locator("#token-grants + dl")
    assert meaning.get_attribute("id") == page.get_attribute("#token-grants", "aria-describedby")
    heads = page.locator("#token-grants thead th")
    assert meaning.locator("dt").all_inner_texts() == heads.locator("span").all_inner_texts() == list(PERMISSIONS)
    assert page.evaluate("[...document.querySelectorAll('#token-grants thead span, #token-grants + dl dt')].every(name => !name.translate)")
    guide = html.unescape((STATIC / f"guide/{locale[:2]}.html").read_text(encoding="utf-8"))
    told = dict(re.findall(r"<tr><td><code>(\w+)</code></td><td>(.*?)</td>", guide))
    everything = {
        "it-IT": "solo in quel progetto se l'isolamento delle funzioni è attivo. Altrimenti arriva a tutto",
        "en-US": "only in that project if function isolation is active, otherwise everywhere",
    }[locale]
    for name, text in zip(PERMISSIONS, heads.evaluate_all("heads => heads.map(head => head.title)"), strict=True):
        assert text.startswith(told[name]) and (everything in text) == (name in ("secrets", "write")), name
    expect(page.locator("#token-permissions a.guide")).to_have_attribute("href", f"/console/guide/{locale[:2]}.html#tokens")
    expect(heads.locator("small").first).to_be_hidden()  # no room here: the list below says the same
    short = meaning.locator("dd").all_inner_texts()
    page.set_viewport_size({"width": 1280, "height": 900})
    expect(meaning).to_be_hidden()
    assert heads.locator("small").all_inner_texts() == short and all(short)
    page.set_viewport_size({"width": 800, "height": 900})
    assert meaning.evaluate("list => list.scrollWidth <= list.clientWidth && document.documentElement.scrollWidth <= innerWidth")


def test_strong_permissions_warn(console):
    new_token(console, "ci")
    warning = console.locator("#token-strong")
    grant(console, "deploy", "p").check()
    expect(warning).to_be_hidden()
    for permission in ("secrets", "write"):
        grant(console, permission, "p").check()
        expect(warning).to_have_text("Con secrets o write si può eseguire codice: se l'isolamento delle funzioni non è attivo, il token arriva anche agli altri progetti.")
        grant(console, permission, "p").uncheck()
        expect(warning).to_be_hidden()
    console.check("#token-management")
    expect(console.locator("#token-permissions")).to_be_hidden()
    create_token(console)  # the boxes that were chosen are not sent
    open_tokens(console)
    expect(console.locator("#token-rows tr").filter(has_text="ci")).to_contain_text("gestione: può fare tutto")


@pytest.mark.parametrize("leave", ["back", "menu"])
def test_a_secret_not_copied_is_not_lost(console, leave):
    new_token(console, "ci")
    grant(console, "read", "tutti i progetti").check()
    secret = create_token(console, copied=False)
    go = console.go_back if leave == "back" else lambda: console.click("#open-monitor")
    go()
    expect(console.locator("#dialog-title")).to_have_text("Hai copiato il segreto?")
    expect(console.locator("#dialog-buttons .primary")).to_have_css("background-color", "rgb(179, 38, 30)")  # something is lost
    console.click("#dialog-buttons >> text=Annulla")
    at(console, "tokens/new", "new-token")
    expect(console.locator("#token-secret")).to_have_text(secret)
    go()
    console.click("#dialog-buttons >> text=Prosegui")
    at(console, *(("tokens", "tokens") if leave == "back" else ("monitor", "monitor")))
    assert secret not in console.content()


def test_another_token_does_not_replace_a_secret_not_copied(console):
    new_token(console, "ci")
    grant(console, "read", "tutti i progetti").check()
    secret = create_token(console, copied=False)
    console.fill("#token-name", "altro")  # what is written meanwhile does not hide the question about the secret
    console.click("#create-token")
    expect(console.locator("#dialog-title")).to_have_text("Hai copiato il segreto?")
    console.click("#dialog-buttons >> text=Annulla")
    expect(console.locator("#token-secret")).to_have_text(secret)
    expect(console.locator("#copy-token")).to_be_focused()
    console.click("#create-token")
    console.click("#dialog-buttons >> text=Prosegui")
    expect(console.locator("#token-done")).to_contain_text("«altro»")
    expect(console.locator("#token-secret")).not_to_have_text(secret)


def test_a_copied_secret_does_not_ask(console):
    console.context.grant_permissions(["clipboard-read", "clipboard-write"])
    new_token(console, "ci")
    grant(console, "read", "tutti i progetti").check()
    create_token(console, copied=False)
    console.click("#copy-token")
    expect(console.locator("#toast")).to_have_text("Token copiato")
    console.click("#open-monitor")
    at(console, "monitor", "monitor")


def test_token_refused_by_the_service(console):
    new_token(console, "ci")
    console.click("#token-form button.primary")
    expect(console.locator("#token-error")).to_have_text(t("token.no_permissions"))
    expect(console.locator("#token-created")).to_be_hidden()
    expect(console.locator("#token-form button.primary")).to_be_focused()


@pytest.mark.parametrize("choice, shown", [("30", 30), ("90", 90), ("year", None), ("date", 10), ("never", "mai")])
def test_expiry_choices(console, choice, shown):
    new_token(console, "ci")
    grant(console, "call", "tutti i progetti").check()
    console.select_option("#token-expiry", choice)
    expect(console.locator("#token-date")).to_be_visible(visible=choice == "date")
    if choice == "date":
        expect(console.locator("#token-date")).to_have_attribute("min", date.today().isoformat())
        console.fill("#token-date", (date.today() + timedelta(10)).isoformat())
    create_token(console)
    open_tokens(console)
    expected = shown if isinstance(shown, str) else day(shown) if shown else f"{day()[:6]}{date.today().year + 1}"
    cells = console.locator("#token-rows tr").filter(has_text="ci").locator("td")
    expect(cells.nth(4)).to_have_text(expected)
    expect(cells.nth(2)).to_have_text("tutti i progetti: call")


def test_revoke_a_token(browser, console, data):
    first, secret = Tokens(data).create("vecchio", "client", {"*": ["read"]}, None)
    Tokens(data).create("altro", "management", {}, None)
    open_tokens(console)
    assert status_with(browser, console, secret) == 200
    button = console.get_by_role("button", name=f"Revoca il token «vecchio» ({first.id})")
    button.click()
    expect(console.locator("#dialog")).to_contain_text("vecchio")
    expect(console.locator("#dialog")).to_contain_text(first.id)
    console.click("#dialog-buttons >> text=Annulla")
    expect(console.locator("#token-rows tr")).to_have_count(3)
    button.click()
    console.click("#dialog-buttons >> text=Revoca")
    expect(console.locator("#token-rows tr")).to_have_count(2)
    expect(console.locator("#token-rows button:focus")).to_have_count(1)
    assert status_with(browser, console, secret) == 401
    console.get_by_role("button", name="Revoca il token «console»").click()  # the one of this page
    console.click("#dialog-buttons >> text=Revoca")
    expect(token_field(console)).to_be_visible()


def test_expired_and_orphan_tokens(console, data):
    (data / "projects/sparito").mkdir()
    Tokens(data).create("<b>orfano</b>", "client", {"sparito": ["read", "write"], "p": ["call"]}, None)
    old = Tokens(data).create("vecchio", "management", {}, None)[0]
    file = data / "tokens.json"
    entries = json.loads(file.read_text())
    entries[old.id]["expires"] = "2026-01-01T00:00:00Z"
    file.write_text(json.dumps(entries))
    shutil.rmtree(data / "projects/sparito")
    open_tokens(console)
    expect(console.locator("#token-rows tr").filter(has_text="vecchio").locator("td").nth(4)).to_have_text("scaduto")
    hide = console.get_by_role("checkbox", name="Nascondi quelli scaduti")
    hide.check()
    expect(console.locator("#token-rows tr")).to_have_count(2)
    console.reload()
    expect(hide).to_be_checked()
    expect(console.locator("#token-rows tr")).to_have_count(2)
    hide.uncheck()
    expect(console.locator("#token-rows tr")).to_have_count(3)
    orphan = console.locator("#token-rows tr").filter(has_text="<b>orfano</b>")
    expect(orphan.locator("td").nth(2).locator("div")).to_have_text(["sparito: read, write", "p: call"])
    orphan.locator("button").click()
    console.click("#dialog-buttons >> text=Revoca")
    expect(console.locator("#token-rows tr")).to_have_count(2)


def test_damaged_token_file(console, data):
    (data / "tokens.json").write_text("{")
    open_tokens(console)
    expect(console.locator("#tokens-error")).to_contain_text(t("token.damaged"))
    expect(console.locator("#add-token")).to_be_disabled()


@pytest.mark.parametrize("address, page", [("tokens", "#tokens"), ("tokens/new", "#new-token")])
def test_token_addresses(console, address, page):
    open_tokens(console)
    if address == "tokens/new":
        console.click("#add-token")
    expect(console.locator(page)).to_be_visible()
    assert console.url.endswith(f"#{address}")
    console.reload()
    expect(console.locator(page)).to_be_visible()


# ---------- the page Activity ----------


def open_activity(page):
    page.click("#open-activity")
    expect(page.locator("#activity")).to_be_visible()


def act(data, action="deployment.activate", status=204, **about):
    actions.add(data, action, status, **about)


def month(data):
    [file] = (data / "actions").iterdir()
    return file


def test_activity_shows_who_did_what(browser, console, shop, data, monkeypatch):
    expect(console.locator("#open-tokens + #open-activity")).to_have_text("Attività")
    token, secret = Tokens(data).create("release script", "client", {"p": ["deploy"]}, None)
    release, who = browser.new_context(extra_http_headers={TOKEN_HEADER: secret}), f"release script {token.id}"
    assert release.request.post(f"{console.base}/api/deployments/shop/activate", data={"version": "2", "active": "1"}).status == 204
    open_activity(console)
    expect(console.locator("#open-activity")).to_have_attribute("aria-current", "true")
    rows = console.locator("#action-rows tr")
    activated = [re.compile(r"^\d\d/\d\d/\d\d, \d\d:\d\d:\d\d$"), who, "Versione attivata v1 → v2", "p / shop", "OK"]
    expect(rows).to_have_count(1)
    expect(rows.locator("td")).to_have_text(activated, use_inner_text=True)
    expect(rows.locator("td:nth-child(2) .muted")).to_have_text(token.id)

    assert release.request.get(f"{console.base}/api/projects/p/variables/prod").status == 403
    assert release.request.post(f"{console.base}/api/deployments/shop/activate", data={"version": "2", "active": "1"}).status == 409
    release.close()
    monkeypatch.setenv("LITEFUNC_DATA", str(data))
    main(["token", "create", "portatile"])
    console.click("#refresh-activity")
    expect(rows).to_have_count(4)
    made, failed, refused = (rows.nth(i).locator("td") for i in range(3))
    expect(made).to_have_text([re.compile(","), "Terminale", re.compile(r"^Token creato\s+portatile \(\w{8}\): management$"), "–", "OK"], use_inner_text=True)
    expect(failed).to_have_text([re.compile(","), who, "Versione attivata", "p / shop", "Non riuscita 409"], use_inner_text=True)
    expect(refused).to_have_text([re.compile(","), who, "Variabili lette", "p / prod", "Rifiutata 403"], use_inner_text=True)
    expect(rows.nth(3).locator("td")).to_have_text(activated, use_inner_text=True)
    for cells, red in ((made, False), (failed, True), (refused, True)):
        expect(cells.last).to_have_css("color", "rgb(179, 38, 30)" if red else "rgb(29, 33, 31)")


def test_activity_hides_saves_and_trials(console, data):
    edit(console, "handler.py", "def handler(event, context):\n    return 1 / 0\n")
    console.click("#run")
    expect(console.locator("#outcome")).to_contain_text("500")
    open_activity(console)
    rows = console.locator("#action-rows tr")
    expect(rows).to_have_text(["Nessuna azione."])
    console.check("#activity-minor")
    expect(rows).to_have_count(2)
    [call] = CallLog(data / "calls.db").recent()
    expect(rows.nth(0).locator("td").nth(2)).to_have_text(f"Prova di una funzione Chiamata {call['id']}", use_inner_text=True)
    expect(rows.nth(0).locator("td").nth(3)).to_have_text("p / alfa")
    expect(rows.nth(1).locator("td").nth(2)).to_have_text("File salvato handler.py", use_inner_text=True)
    expect(console.locator("#action-rows a")).to_have_count(0)  # a refused trial has a number that is not in the log
    act(data, action="function.run", status=403, project="p", target="alfa", detail="abc")  # answered by the function
    act(data, action="function.run", status=403, project="p", target="alfa")
    console.click("#open-monitor")
    expect(console.locator("#monitor")).to_be_visible()
    open_activity(console)
    expect(console.locator("#activity-minor")).to_be_checked()
    expect(rows.locator("td:last-child")).to_have_text(["Rifiutata 403", "Non riuscita 403", "Non riuscita 500", "OK"])
    console.uncheck("#activity-minor")
    expect(rows.locator("td:last-child")).to_have_text(["Rifiutata 403"])


def test_activity_filters(console, data):
    first, second = (Tokens(data).create("ci", "management", {}, None)[0] for _ in range(2))
    act(data, action="function.publish", token=first, project="blog", target="uno")
    act(data, token=first, project="p", target="due")
    act(data, token=second, project="p", target="tre")
    act(data, action="token.revoke", token=second, target=first.id, detail="ci")
    act(data, action="token.create", detail="x")
    Tokens(data).revoke(first.id)
    open_activity(console)
    places, kind, project, token = console.locator("#action-rows td:nth-child(4)"), *(console.locator(f"#activity-{name}") for name in ("kind", "project", "token"))
    expect(places).to_have_text(["–", first.id, "p / tre", "p / due", "blog / uno"])
    expect(kind.locator("option")).to_have_text(["Tutti", "Progetti", "Deployment", "Debug", "Funzioni", "Catene", "Variabili", "Token", "Server"])
    expect(project.locator("option")).to_have_text(["Tutti", "blog", "p"])
    expect(token.locator("option")).to_have_text(["Tutti", "Terminale", f"ci ({second.id})", f"ci ({first.id})"])
    token.select_option(f"ci ({first.id})")
    expect(places).to_have_text(["p / due", "blog / uno"])
    project.select_option("p")
    expect(places).to_have_text(["p / due"])
    kind.select_option("Funzioni")
    expect(console.locator("#action-rows")).to_have_text("Nessuna azione.")
    kind.select_option("Tutti")
    expect(places).to_have_text(["p / due"])
    console.click("#open-home")
    expect(console.locator("#home-page")).to_be_visible()
    month(data).unlink()  # too old
    open_activity(console)
    expect(console.locator("#action-rows")).to_have_text("Nessuna azione.")
    expect(project).to_have_value("p")
    expect(token.locator("option")).to_have_text(["Tutti", f"ci ({first.id})"])
    token.select_option("Tutti")
    expect(token.locator("option")).to_have_text(["Tutti"])
    act(data, action="token.create", detail="x")
    project.select_option("Tutti")
    expect(token.locator("option")).to_have_text(["Tutti", "Terminale"])
    token.select_option("Terminale")
    expect(places).to_have_text(["–"])


def test_activity_goes_back_in_time(console, data):
    for number in range(150):
        act(data, project="p", target=f"d{number}")
    open_activity(console)
    rows, more = console.locator("#action-rows tr"), console.locator("#more-actions")
    expect(more).to_have_text("Mostra 100 più vecchie")
    expect(rows).to_have_count(100)
    act(data, project="p", target="nuova")  # it moves the others down
    more.focus()
    console.keyboard.press("Enter")
    expect(rows).to_have_count(150)
    expect(rows.locator("td:nth-child(4)")).to_have_text([f"p / d{number}" for number in reversed(range(150))])
    expect(more).to_be_hidden()
    expect(rows.nth(100)).to_be_focused()
    expect(rows.nth(100)).to_be_in_viewport()
    console.click("#refresh-activity")
    expect(rows).to_have_count(100)
    expect(rows.first).to_contain_text("p / nuova")
    expect(more).to_be_visible()


def test_the_previous_actions_that_cannot_be_read(console, data):
    for number in range(101):
        act(data, project="p", target=f"d{number}")
    open_activity(console)
    rows, more = console.locator("#action-rows tr"), console.locator("#more-actions")
    expect(rows).to_have_count(100)
    month(data).chmod(0o000)
    more.click()
    expect(console.locator("#toast")).to_contain_text("Permission denied")
    expect(rows).to_have_count(100)
    expect(more).to_be_visible()
    month(data).chmod(0o600)
    more.click()
    expect(rows).to_have_count(101)


def test_activity_that_cannot_be_read(console, data):
    act(data, project="p", target="shop")
    with month(data).open("ab") as file:
        file.write(b"rovinata\n")
    month(data).chmod(0o000)
    open_activity(console)
    error, damaged, rows = (console.locator(f"#{id}") for id in ("activity-error", "activity-damaged", "action-rows"))
    expect(error).to_contain_text("Permission denied")
    expect(damaged).to_be_hidden()
    expect(console.locator("#activity")).not_to_contain_text("Nessuna azione")
    expect(console.locator("#action-list")).to_be_hidden()
    month(data).chmod(0o600)
    console.click("#refresh-activity")
    expect(rows).to_contain_text("p / shop")
    expect(error).to_be_empty()
    expect(damaged).to_have_text("Righe del registro che non si leggono: 1")


@pytest.mark.parametrize("width", [1280, 800, 520, 390])
def test_activity_with_strange_names(console, data, width):
    html, long = "<b>orfano</b>", "x" * 64
    for name in (long, html):
        token = Tokens(data).create(name, "client", {"p": ["read"]}, None)[0]
        act(data, status=403, token=token, project="<img src=x onerror=alert(1)>" if name == html else "p" * 300, target="riga\naltra" if name == html else "t" * 300)
        act(data, token=token, project="p" * 63, target="shop", detail="d" * 1000)
    console.set_viewport_size({"width": width, "height": 700})
    open_activity(console)
    rows = console.locator("#action-rows tr")
    expect(rows).to_have_count(4)
    expect(rows.nth(1).locator("td").nth(1)).to_have_text(f"{html} {token.id}")
    expect(rows.nth(1).locator("td").nth(3)).to_have_text("<img src=x onerror=alert(1)> / riga altra")
    expect(rows.nth(3).locator("td").nth(1)).to_have_text(re.compile(rf"^{long} \w{{8}}$"))
    expect(console.locator("#activity :is(b, img)")).to_have_count(0)
    for chosen in ("", token.id, console.locator("#activity-token option", has_text=long).get_attribute("value")):
        console.select_option("#activity-token", chosen)
        expect(rows).to_have_count(2 if chosen else 4)
        assert console.evaluate("""[document.scrollingElement, ...document.querySelectorAll("#activity, #activity > *")]
            .filter((box) => box.scrollWidth > box.clientWidth).map((box) => box.className || box.tagName)""") == []
    expect(console.locator("#refresh-activity")).to_be_in_viewport()


def test_activity_after_the_session_expires(console, data):
    act(data, project="p", target="shop")
    expire(console)
    console.click("#open-activity")
    expect(console.locator("#login")).to_be_visible()
    log_in_again(console)
    at(console, "/p/functions/alfa/code", "work")  # what was open
    open_activity(console)
    expire(console)
    console.click("#refresh-activity")
    expect(console.locator("#login")).to_be_visible()
    log_in_again(console)
    at(console, "activity", "activity")
    expect(console.locator("#action-rows")).to_contain_text("p / shop")


# ---------- the door ----------


def token_field(page):
    return page.locator("#login").get_by_label("Token")


def enter(page, secret):
    token_field(page).fill(secret)
    page.click("#login-form button")


def management(data, name="casa"):
    return Tokens(data).create(name, "management", {}, None)


def stored_token(page):
    return page.evaluate("sessionStorage.getItem('litefunc-token')")


def test_enter_with_a_token(outside, data, monkeypatch, capsys):
    monkeypatch.setenv("LITEFUNC_DATA", str(data))
    main(["token", "create", "casa"])
    secret = capsys.readouterr().out.strip()
    expect(token_field(outside)).to_have_attribute("type", "password")
    expect(token_field(outside)).to_have_attribute("autocomplete", "current-password")
    expect(outside.locator("#login-text")).to_contain_text("litefunc token create")
    enter(outside, f"  {secret} \n")
    outside.wait_for_selector(".view-line")
    assert stored_token(outside) == secret
    edit(outside, "handler.py", "def handler(event, context): return 'da fuori'")
    outside.click("#run")
    expect(outside.locator("#result-body")).to_contain_text("da fuori")
    outside.reload()
    outside.wait_for_selector(".view-line")
    expect(outside.locator("#login")).to_be_hidden()
    outside.click("#open-monitor")
    at(outside, "monitor", "monitor")
    outside.go_back()
    at(outside, "/p/functions/alfa/code", "work")
    assert secret not in str(history(outside))
    with outside.context.expect_page() as opened:
        outside.click("#open-monitor", modifiers=["ControlOrMeta"])
    expect(token_field(opened.value)).to_be_visible()  # the guide says so: the token is only in its tab
    enter(opened.value, secret)
    expect(opened.value.locator("#monitor")).to_be_visible()
    opened.value.close()

    other = outside.context.new_page()
    other.goto(f"{outside.base}/console")
    expect(token_field(other)).to_be_visible()


@pytest.mark.parametrize("secret, message", [
    ("inventato", "token sconosciuto o revocato"),
    ("   ", "token sconosciuto o revocato"),
    ("lf_è_€_\u200b", "token sconosciuto o revocato"),
    (None, "Per la console serve un token di gestione"),
])
def test_wrong_tokens_at_the_door(outside, data, secret, message):
    enter(outside, secret or call_token(data))
    expect(outside.locator("#login-error")).to_contain_text(message)
    expect(outside.locator("#app")).to_be_hidden()
    assert stored_token(outside) is None


def test_revoked_while_working(outside, data):
    token, secret = management(data)
    enter(outside, secret)
    outside.wait_for_selector(".view-line")
    outside.click("#editor .view-lines")
    outside.keyboard.press("ControlOrMeta+a")
    outside.keyboard.insert_text("# ancora da salvare")
    Tokens(data).revoke(token.id)
    outside.click("#save")
    expect(token_field(outside)).to_be_visible()
    assert stored_token(outside) is None
    enter(outside, management(data, "nuovo")[1])
    expect(outside.locator("#app")).to_be_visible()
    expect(outside.locator("#editor .view-lines")).to_contain_text("ancora da salvare")
    expect(outside.locator("#files .unsaved")).to_have_count(1)


@pytest.mark.parametrize("damage", ["tokens.json", "proxy"])
def test_the_service_does_not_answer_at_the_start(outside, data, damage):
    """The page says why, and keeps the token: it works again as soon as the service does."""
    secret = management(data)[1]
    enter(outside, secret)
    outside.wait_for_selector(".view-line")
    file = data / "tokens.json"
    content = file.read_text()
    if damage == "proxy":
        outside.route("**/api/status", lambda route: route.fulfill(status=502, body="Bad Gateway"))
    else:
        file.write_text("{")
    outside.reload()
    expect(outside.locator("#boot-error")).to_contain_text("502" if damage == "proxy" else t("token.damaged"))
    assert stored_token(outside) == secret
    outside.unroute("**/api/status")
    file.write_text(content)
    outside.click("#boot-retry")
    outside.wait_for_selector(".view-line")
    expect(outside.locator("#login")).to_be_hidden()


def test_a_token_revoked_before_the_start_asks_for_another(outside, data):
    token, secret = management(data)
    enter(outside, secret)
    outside.wait_for_selector(".view-line")
    Tokens(data).revoke(token.id)
    outside.reload()
    expect(token_field(outside)).to_be_visible()
    expect(outside.locator("#boot")).to_be_hidden()
    assert stored_token(outside) is None


@pytest.mark.parametrize("held, start, done", [
    ("**/api/projects/p/overview", "#open-project", None),
    ("**/api/projects/p/functions/alfa/run*", "#run", "#run"),
    ("**/api/deployments/d/versions/1/run/alfa*", "#run-deployment", "#run-deployment"),
], ids=["page", "trial of a draft", "trial of a version"])  # fmt: skip
def test_a_late_refusal_keeps_the_new_token(outside, data, deploy, held, start, done):
    """The answer is about the token of before: it says nothing about the one in use."""
    deploy("alfa")
    token, secret = management(data)
    enter(outside, secret)
    outside.wait_for_selector(".view-line")
    if start == "#run-deployment":
        outside.click("#deployments >> text=d")
        outside.click("#deployment-tabs >> text=Prova")
    waiting = []
    outside.route(held, lambda route: route.fallback() if waiting else waiting.append(route))
    with outside.expect_request(held):
        outside.click(start)
    Tokens(data).revoke(token.id)
    outside.evaluate("dispatchEvent(new Event('focus'))" if start != "#open-project" else "document.querySelector('#save').click()")
    expect(token_field(outside)).to_be_visible()
    new = management(data, "nuovo")[1]
    enter(outside, new)
    expect(outside.locator("#app")).to_be_visible()
    with outside.expect_response(lambda r: r.status == 401):
        waiting[0].continue_()
    if done:
        expect(outside.locator(done)).to_be_enabled()  # the answer has been read
    outside.click("#open-monitor")
    expect(outside.locator("#disk tr")).to_have_count(3)
    expect(outside.locator("#login")).to_be_hidden()
    assert stored_token(outside) == new


def test_a_network_error_keeps_the_token(outside, data):
    secret = management(data)[1]
    enter(outside, secret)
    outside.wait_for_selector(".view-line")
    outside.route("**/api/**", lambda route: route.abort())
    outside.click("#open-monitor")
    expect(outside.locator("#toast")).to_have_text(t("error.offline"))
    expect(outside.locator("#login")).to_be_hidden()
    assert stored_token(outside) == secret


def test_leave_from_outside(outside, data):
    secret = management(data)[1]
    enter(outside, secret)
    outside.wait_for_selector(".view-line")
    outside.click("#logout")
    expect(token_field(outside)).to_be_visible()
    assert stored_token(outside) is None
    assert Tokens(data).check(secret).name == "casa"


def test_nothing_works_without_the_token(outside, data, project):
    def api_requests():
        return [r for r in outside.sent if "/api/" in r.url]

    def without_token():
        return [r.url for r in api_requests() if "x-litefunc-token" not in r.headers]

    def only_languages():
        assert all(url.endswith("/api/languages") for url in without_token()), without_token()

    expect(token_field(outside)).to_be_visible()
    assert [r.url for r in api_requests()] == [f"{outside.base}/api/languages"]
    publish(project, "alfa")
    create_deployment(data, "p", "negozio", {"functions": {"alfa": "1"}, "chains": {}, "variables": None})
    activate(data, "negozio", "1")
    token, secret = management(data)
    enter(outside, secret)
    outside.wait_for_selector(".view-line")
    outside.click("#run")
    expect(outside.locator("#outcome")).to_contain_text("OK 200")
    outside.goto(f"{outside.base}/console#/p/deployments/negozio")
    outside.reload()
    outside.click("#deployment-tabs >> text=Prova")
    outside.click("#run-deployment")
    expect(outside.locator("#deployment-outcome")).to_contain_text("OK 200")

    Tokens(data).revoke(token.id)
    outside.click("#run-deployment")
    expect(token_field(outside)).to_be_visible()
    before = len(api_requests())
    outside.evaluate("window.dispatchEvent(new Event('focus'))")
    outside.wait_for_timeout(300)
    assert len(api_requests()) == before
    only_languages()


@pytest.mark.parametrize("functions_url", ["https://functions.example.com/", None])
def test_functions_address(service, data, project, functions_url):
    page = service(functions_url=functions_url)
    log_in(page)
    address = f"{'https://functions.example.com' if functions_url else 'http://localhost:8080'}/negozio/"
    publish(project, "alfa")
    create_deployment(data, "p", "negozio", {"functions": {"alfa": "1"}, "chains": {}, "variables": None})
    page.goto(f"{page.base}/console#/p/deployments/negozio")
    page.reload()
    expect(page.locator("#deployment-address")).to_contain_text(address)
    page.click("#deployment-versions >> text=Attiva")
    expect(page.locator("#activation-now")).to_contain_text(address)
    activate(data, "negozio", "1")
    page.goto(f"{page.base}/console#/p/deployments/negozio")
    page.reload()
    expect(page.locator("#deployment-service")).to_contain_text(f"{address}alfa")
    page.click("#open-project")
    expect(page.locator("#overview-deployments")).to_contain_text(address)


# some say they are an image and are a page: opened by itself it would run with the console's address, next to the token
@pytest.mark.parametrize("content_type, blob_type", [
    ("application/x-page", "application/octet-stream"),
    ("image/png, text/html", "application/octet-stream"),
    ("image/png;x=y, text/html", "image/png"),
    ("image/png; charset=utf-8, text/html", "image/png"),
])
def test_a_response_cannot_be_opened_as_a_page(console, content_type, blob_type):
    console.evaluate("""() => {
        const make = URL.createObjectURL;
        window.blobs = [];
        URL.createObjectURL = (blob) => {
            const url = make(blob);
            blobs.push([blob.type, url]);
            return url;
        };
    }""")
    edit(console, "handler.py", f"from litefunc import Response\ndef handler(event, context): return Response('<p>x</p>', {content_type!r})")
    console.click("#run")
    expect(console.locator("#result-body :is(a[download], img)")).to_have_count(1)
    [[found, url]] = console.evaluate("blobs")
    assert found == blob_type
    if blob_type.startswith("image/"):  # as "open image in new tab" does
        tab = console.context.new_page()
        tab.goto(url)
        assert tab.evaluate("document.contentType") == blob_type


# ---------- templates of functions ----------


def test_save_use_and_delete_a_template(console, project):
    more(console, "#save-template")
    expect(console.locator("#dialog input").first).to_have_value("alfa")
    console.locator("#dialog input").first.fill("mio")
    console.locator("#dialog input").nth(1).fill("Dice <b>ciao</b>")
    console.click("#dialog-buttons .primary")
    expect(console.locator("#toast")).to_have_text("Modello «mio» salvato")

    console.click("#new-function")
    groups = console.locator("#dialog optgroup")
    assert [groups.nth(i).get_attribute("label") for i in range(2)] == ["Di LiteFunc", "Tuoi"]
    expect(console.locator("#template-about")).to_have_text(t("template.json.about"))
    console.select_option("#dialog select", "mio")
    expect(console.locator("#template-about")).to_have_text("Dice <b>ciao</b>")
    console.fill("#dialog input", "beta")
    console.click("#dialog-buttons .primary")
    expect(console.locator("#title")).to_have_text("beta")

    console.click("#open-templates")
    expect(console).to_have_title("Modelli – LiteFunc")
    expect(console.locator("#template-rows-builtin tr")).to_have_count(9)
    expect(console.locator("#template-rows-builtin button")).to_have_count(0)
    expect(console.locator("#template-rows-own")).to_contain_text("Dice <b>ciao</b>")
    console.reload()
    console.click("#server-toggle")
    console.click("#template-rows-own >> text=Elimina")
    console.click("#dialog-buttons .primary")
    expect(console.locator("#no-templates")).to_be_visible()
    expect(console.locator("#server-toggle")).to_be_focused()  # the entry of the menu that takes the focus is closed
    assert draft(project, "handler.py", "beta").read_text() == draft(project, "handler.py").read_text()


def test_without_saved_templates_there_is_one_group(console):
    console.click("#new-function")
    expect(console.locator("#dialog optgroup")).to_have_count(1)


def test_a_long_name_does_not_widen_the_dialog(console, data, project):
    save_template(data, project, "alfa", "a" * 63, "")
    console.click("#new-function")
    expect(console.locator("#dialog optgroup")).to_have_count(2)
    assert console.evaluate("(() => { const d = document.getElementById('dialog'); return d.scrollWidth <= d.clientWidth })()")


def test_a_chain_cannot_become_a_template(chain):
    chain.click("#more")
    expect(chain.locator("#duplicate")).to_be_visible()
    expect(chain.locator("#save-template")).to_be_hidden()
    chain.click("#functions >> text=alfa")
    expect(chain.locator("#title")).to_have_text("alfa")
    chain.click("#more")
    expect(chain.locator("#save-template")).to_be_visible()


# ---------- options of the server and maintenance ----------


def open_settings(page):
    page.click("#open-settings")
    expect(page.locator("#settings")).to_be_visible()
    expect(page.locator("#clean-libraries, #settings-failure:not(:empty)").first).to_be_visible()


def test_options_are_saved_with_the_keyboard(console, data):
    expect(console.locator("#open-templates + #open-settings")).to_have_text("Impostazioni e manutenzione")
    open_settings(console)
    expect(console.locator("#open-settings")).to_have_attribute("aria-current", "true")
    expect(console).to_have_title("Impostazioni e manutenzione – LiteFunc")
    expect(console.locator("#brand-name")).to_be_hidden()
    expect(console.locator("#server-memory")).to_contain_text("2 GB")
    console.focus("#server-name")
    for keys in ("Produzione", None, "https://functions.example.com"):
        if keys:
            console.keyboard.insert_text(keys)
        console.keyboard.press("Tab")
    expect(console.locator("#server-concurrent")).to_be_focused()
    console.keyboard.insert_text("8")
    expect(console.locator("#server-memory")).to_contain_text("4 GB")
    console.keyboard.press("Enter")
    expect(console.locator("#toast")).to_have_text("Impostazioni salvate")
    assert json.loads((data / "settings.json").read_text()) == {
        "name": "Produzione", "language": "it", "functions_url": "https://functions.example.com", "concurrent": 8,
    }  # fmt: skip
    expect(console.locator("#brand-name")).to_have_text("Produzione")
    expect(console).to_have_title("Impostazioni e manutenzione – Produzione · LiteFunc")

    console.reload()  # the address opens it again
    expect(console.locator("#settings")).to_be_visible()
    expect(console.locator("#server-name")).to_have_value("Produzione")
    expect(console.locator("#server-concurrent")).to_have_value("8")
    expire(console)
    console.click("#open-monitor")
    expect(console.locator("#login-name")).to_have_text("Produzione")
    expect(console).to_have_title("Produzione · LiteFunc")
    console.reload()
    expect(token_field(console)).to_be_visible()
    expect(console.locator("#login-name")).to_be_empty()  # without a token the service does not say it


def test_a_wrong_option_is_explained(console, data):
    open_settings(console)
    console.fill("#server-url", "https://functions.example.com/path")
    console.click("#save-server")
    expect(console.locator("#server-error")).to_contain_text("https://functions.example.com, senza altro dopo il nome")
    expect(console.locator("#server-url")).to_have_value("https://functions.example.com/path")
    assert not (data / "settings.json").exists()


def test_shortening_the_log_asks_first(console, data):
    open_settings(console)
    console.select_option("#server-log", "365")
    console.click("#save-server")
    expect(console.locator("#toast")).to_have_text("Impostazioni salvate")
    log = CallLog(data / "calls.db", 365)
    for days in (1, 40, 50, 200):
        log.add(f"{days}", "alfa", "1", time.time() - days * 86400, Outcome(200, None, {}, b"", None, "", 1), project="p")
    console.select_option("#server-log", "30")
    console.click("#save-server")
    expect(console.locator("#dialog-content")).to_contain_text("Chiamate che spariranno: 3.")
    console.click("#dialog-buttons >> text=Annulla")
    expect(console.locator("#dialog")).to_be_hidden()
    assert len(log.recent()) == 4 and json.loads((data / "settings.json").read_text())["log_days"] == 365
    expect(console.locator("#save-server")).to_be_focused()
    console.click("#save-server")
    with console.expect_response(lambda response: response.request.method == "PUT"):
        console.click("#dialog-buttons .primary")
    console.reload()
    expect(console.locator("#server-log")).to_have_value("30")
    assert [row["id"] for row in log.recent()] == ["1"]


LEAVE = ["#open-home", "#open-project", "#open-dashboard", "#open-monitor", "#open-tokens", "#open-activity", "#open-templates", "#open-settings", "#functions >> text=alfa", "#variables >> text=prod", "#deployments >> text=shop"]  # fmt: skip


@pytest.mark.parametrize("form", ["settings", "new-token"])
def test_leaving_an_edited_form_asks(console, shop, form):
    def edit_form():
        if form == "settings":
            open_settings(console)
            console.fill("#server-name", "da salvare")
        else:
            new_token(console, "ci")

    edit_form()
    field = console.locator({"settings": "#server-name", "new-token": "#token-name"}[form])
    written, buttons = field.input_value(), console.locator("#dialog-buttons button")
    for leave in LEAVE:
        console.click(leave)
        expect(buttons).to_have_text(["Annulla", "Scarta", "Salva"] if form == "settings" else ["Annulla", "Scarta"])
        console.keyboard.press("Escape")
        expect(console.locator("#dialog")).to_be_hidden()
        expect(field).to_have_value(written)
    console.click("#open-monitor")
    console.click("#dialog-buttons >> text=Scarta")
    expect(console.locator("#monitor")).to_be_visible()
    console.click("#open-home")  # nothing left to lose
    expect(console.locator("#home-page")).to_be_visible()
    if form == "settings":
        open_settings(console)
        expect(field).to_have_value("")


def test_settings_are_saved_when_leaving(console, data):
    open_settings(console)
    console.fill("#server-name", "Produzione")
    console.route("**/api/settings", lambda route: route.fulfill(status=422, json={"error": {"message": "no"}}) if route.request.method == "PUT" else route.fallback())
    console.click("#open-home")
    console.click("#dialog-buttons >> text=Salva")
    expect(console.locator("#server-error")).to_have_text("no")
    expect(console.locator("#server-name")).to_have_value("Produzione")
    console.unroute("**/api/settings")
    console.click("#open-home")
    console.click("#dialog-buttons >> text=Salva")
    expect(console.locator("#home-page")).to_be_visible()
    assert json.loads((data / "settings.json").read_text())["name"] == "Produzione"


def test_an_edited_form_survives_the_end_of_the_session(console):
    console.click("#open-home")
    expect(console.locator("#home-page")).to_be_visible()  # and the address no longer names the function
    console.reload()  # no function open behind
    open_settings(console)
    console.fill("#server-name", "da salvare")
    expire(console)
    console.click("#save-server")
    log_in_again(console)
    expect(console.locator("#settings")).to_be_visible()
    expect(console.locator("#server-name")).to_have_value("da salvare")
    expect(console.locator("#dialog")).to_be_hidden()
    console.click("#save-server")  # after whatever the login started: the page was not opened again
    expect(console.locator("#brand-name")).to_have_text("da salvare")


def test_an_edited_form_is_not_lost_in_other_ways(console, data):
    """The project, the language and the logout ask as for a function, and the browser asks before closing the tab."""
    (data / "projects/altro").mkdir()
    console.reload()
    console.wait_for_selector(".view-line")
    open_settings(console)
    warned = "() => !dispatchEvent(new Event('beforeunload', {cancelable: true}))"
    assert not console.evaluate(warned)
    console.fill("#server-name", "da salvare")
    assert console.evaluate(warned)
    leave = [
        lambda: console.select_option("#project-choice", "altro"),
        lambda: console.select_option("#sidebar select.language", "en"),
        lambda: console.click("#logout"),
    ]
    for start in leave:
        start()
        expect(console.locator("#dialog")).to_be_visible()
        expect(console.locator("#dialog-buttons button")).to_have_text(["Annulla", "Scarta", "Salva"])
        console.keyboard.press("Escape")
        expect(console.locator("#dialog")).to_be_hidden()
        expect(console.locator("#server-name")).to_have_value("da salvare")
    console.select_option("#project-choice", "altro")
    console.click("#dialog-buttons >> text=Salva")
    expect(console.locator("#project-title")).to_have_text("altro")
    assert json.loads((data / "settings.json").read_text())["name"] == "da salvare"
    open_settings(console)
    console.fill("#server-name", "prima di uscire")
    console.click("#logout")
    console.click("#dialog-buttons >> text=Salva")
    expect(console.locator("#login")).to_be_visible()
    assert json.loads((data / "settings.json").read_text())["name"] == "prima di uscire"


def test_a_language_not_chosen_does_not_stay_in_the_menu(console):
    """Saving before leaving can be refused: then the page stays, in the language it had."""
    section(console, "Impostazioni")
    console.fill("#tags", "x" * 40)
    console.select_option("#sidebar select.language", "en")
    console.click("#dialog-buttons >> text=Salva")
    expect(console.locator("#toast")).to_contain_text("30 caratteri")
    expect(console.locator("#sidebar select.language")).to_have_value("it")


def test_discarding_the_options_does_not_touch_the_schedules(console, data):
    open_settings(console)
    console.fill("#server-name", "bozza")
    console.click("#stop-schedules")
    expect(console.locator("#stop-schedules")).to_have_text("Riprendi gli orari")
    console.click("#new-project")
    console.click("#dialog-buttons >> text=Scarta")
    expect(console.locator("#dialog-title")).to_have_text("Nuovo progetto")
    console.keyboard.press("Escape")
    expect(console.locator("#server-name")).to_have_value("")
    expect(console.locator("#stop-schedules")).to_have_text("Riprendi gli orari")


def test_discarded_edits_do_not_stay_in_the_form(console):
    """After Discard the user can still stop at the next question: the page stays, and shows what is saved."""
    open_settings(console)
    console.fill("#server-name", "da scartare")
    console.click("#new-project")
    console.click("#dialog-buttons >> text=Scarta")
    expect(console.locator("#dialog-title")).to_have_text("Nuovo progetto")
    console.keyboard.press("Escape")
    expect(console.locator("#server-name")).to_have_value("")
    new_token(console, "ci")
    console.route("**/api/monitor", lambda route: route.abort())
    console.click("#open-monitor")
    console.click("#dialog-buttons >> text=Scarta")
    expect(console.locator("#toast")).to_have_text("Il servizio non risponde")
    expect(console.locator("#token-name")).to_have_value("")


def test_the_console_does_not_scroll_as_a_whole(console, data, project):
    """What only screen readers read must not lengthen the page, in a low window or with the text enlarged."""
    save_template(data, project, "alfa", "mio", "")
    console.set_viewport_size({"width": 853, "height": 533})
    console.click("#open-templates")
    expect(console.locator("#own-templates")).to_be_visible()
    assert console.evaluate("document.scrollingElement.scrollHeight <= innerHeight")


def test_what_is_written_while_waiting(console):
    """While it is saved a form cannot be changed; what is written while another page arrives does not follow the user there."""
    open_settings(console)
    held = []
    console.route("**/api/settings", lambda route: held.append(route) if route.request.method == "PUT" else route.fallback())
    console.fill("#server-name", "uno")
    with console.expect_request(lambda request: request.method == "PUT"):
        console.keyboard.press("Enter")
    expect(console.locator("#save-server")).to_be_disabled()
    console.keyboard.insert_text("due")
    held[0].continue_()
    expect(console.locator("#toast")).to_have_text("Impostazioni salvate")
    expect(console.locator("#server-name")).to_have_value("uno")
    expect(console.locator("#server-name")).to_be_focused()
    pages = []
    console.route("**/api/home", pages.append)
    with console.expect_request("**/api/home"):
        console.click("#open-home")
    console.fill("#server-name", "tardi")
    pages[0].continue_()
    expect(console.locator("#home-page")).to_be_visible()
    console.click("#open-monitor")
    expect(console.locator("#monitor")).to_be_visible()


def test_a_failed_publication_does_not_leave_another_page(console):
    section(console, "Impostazioni")
    held = []
    console.route("**/functions/alfa/publish", held.append)
    with console.expect_request("**/functions/alfa/publish"):
        console.click("#publish")
    new_token(console, "ci")
    grant(console, "read", "tutti i progetti").check()
    secret = create_token(console)
    held[0].fulfill(status=422, json={"error": {"message": "libreria inesistente"}})
    expect(console.locator("#toast")).to_contain_text("libreria inesistente")
    expect(console.locator("#token-secret")).to_have_text(secret)
    console.click("#functions >> text=alfa")
    expect(console.locator("#result-body")).to_contain_text("libreria inesistente")


def test_saved_forms_do_not_ask(console):
    open_settings(console)
    console.fill("#server-name", "Prove")
    console.click("#save-server")
    expect(console.locator("#toast")).to_have_text("Impostazioni salvate")
    new_token(console, "ci")
    grant(console, "read", "tutti i progetti").check()
    create_token(console)
    console.click("#open-home")
    expect(console.locator("#home-page")).to_be_visible()


def test_stopping_every_schedule_is_visible(report, data):
    open_settings(report)
    report.fill("#server-name", "ancora da salvare")
    state, button = report.locator("#schedules-state"), report.locator("#stop-schedules")
    expect(state).to_have_text("Funzioni a orario online: 1. Deployment: 1.")
    expect(button).to_have_text("Sospendi tutti gli orari")
    button.press("Enter")
    expect(button).to_have_text("Riprendi gli orari")
    expect(button).to_be_focused()
    expect(state).to_contain_text(re.compile(r"Sospesi dal \d\d/\d\d/\d\d"))
    expect(report.locator("#server-name")).to_have_value("ancora da salvare")
    report.click("#open-home")
    report.click("#dialog-buttons >> text=Scarta")
    for warning in list(PAUSED)[:3]:
        report.click({"#home-paused": "#open-home", "#overview-paused": "#open-project", "#deployment-paused": "#deployments >> text=shop"}[warning])
        expect(report.locator(warning)).to_contain_text(re.compile(r"Tutti gli orari sono sospesi.*dal \d\d/\d\d/\d\d", re.DOTALL))
    row = report.locator("#deployment-service tr:has-text('report')")
    expect(row).not_to_contain_text("prossima")
    expect(row.get_by_role("button", name="Sospendi")).to_be_visible()  # it is not stopped by itself
    report.click("#deployment-paused >> text=Impostazioni e manutenzione")
    button.click()
    expect(state).to_contain_text("online: 1")
    report.click("#open-home")
    expect(report.locator("#home-page")).to_be_visible()
    expect(report.locator("#home-paused")).to_be_hidden()


def test_no_warning_where_nothing_is_scheduled(console, data, project):
    create_deployment(data, "p", "negozio", {"functions": {"alfa": publish(project, "alfa")}, "chains": {}, "variables": None})
    (data / "settings.json").write_text('{"schedules_stopped": "2026-12-27T10:00:00Z"}')
    console.reload()
    for button, page in {"#open-project": "#project-page", "#deployments >> text=negozio": "#deployment-page"}.items():
        console.click(button)
        expect(console.locator(page)).to_be_visible()
        expect(console.locator(f"{page} .paused")).to_be_hidden()


def test_damaged_options_are_explained_and_repaired(service, data):
    data.mkdir(exist_ok=True)
    (data / "settings.json").write_text("{")
    page = service()
    log_in(page)
    page.click("#open-home")
    expect(page.locator("#home-paused")).to_contain_text("data/settings.json non si legge")
    page.click("#home-paused >> text=Impostazioni e manutenzione")
    expect(page.locator("#settings-failure")).to_contain_text("data/settings.json non si legge")
    expect(page.locator("#schedules-state")).to_have_text("Sospesi.")
    expect(page.locator("#stop-schedules")).to_be_disabled()  # first the file, which only Save writes again
    page.click("#save-server")
    expect(page.locator("#toast")).to_have_text("Impostazioni salvate")
    expect(page.locator("#settings-failure")).to_be_empty()
    page.click("#stop-schedules")
    expect(page.locator("#schedules-state")).to_contain_text("online: 0")
    page.click("#open-home")
    expect(page.locator("#home-page")).to_be_visible()
    expect(page.locator("#home-paused")).to_be_hidden()


def test_unused_libraries_are_deleted(console, monkeypatch):
    found, cleaned = [1300 << 20], []

    async def clean(*folders):
        cleaned.append(folders)
        found[0] = 0

    monkeypatch.setattr("litefunc.console.unused", lambda *folders: found[0])
    monkeypatch.setattr("litefunc.console.clean", clean)
    open_settings(console)
    button = console.locator("#clean-libraries")
    expect(console.locator("#unused-state")).to_have_text("Non usati: 1,3 GB.")
    button.click()
    expect(console.locator("#dialog-content")).to_contain_text("1,3 GB")
    console.click("#dialog-buttons >> text=Annulla")
    expect(console.locator("#dialog")).to_be_hidden()
    assert cleaned == []
    button.click()
    console.click("#dialog-buttons .primary")
    expect(console.locator("#unused-state")).to_have_text("Niente da eliminare.")
    expect(button).to_be_disabled()
    assert len(cleaned) == 1


@pytest.mark.parametrize("console", ["it-IT", "en-GB"], indirect=True)
def test_settings_fit_the_window(console):
    console.click("#open-settings")
    expect(console.locator("#clean-libraries")).to_be_visible()
    console.fill("#server-name", "W" * 40)
    console.click("#save-server")
    expect(console.locator("#brand-name")).to_have_text("W" * 40)
    for width in (800, 1400):
        console.set_viewport_size({"width": width, "height": 700})
        sideways = "[...document.querySelectorAll('#settings .content, #sidebar, .brand')].filter(box => box.scrollWidth > box.clientWidth).map(box => box.id || box.className)"
        assert console.evaluate(sideways) == [], width
        boxes = "[...document.querySelectorAll('#settings :is(input, select, button)')].filter(b => b.checkVisibility()).map(b => b.getBoundingClientRect().toJSON())"
        found = console.evaluate(boxes)
        assert len(found) == 10
        for i, a in enumerate(found):
            for b in found[i + 1:]:
                assert a["right"] <= b["left"] or b["right"] <= a["left"] or a["bottom"] <= b["top"] or b["bottom"] <= a["top"], (width, a, b)


# ---------- the files of the draft ----------

ORDER, CUSTOMS = "rules/ordine.yaml", "rules/estero/dogana.yaml"


@pytest.fixture
def files(console, project):
    """alfa with nine files: two are not text."""
    contents = {"config.py": b"SOGLIA = 3\n", ORDER: b"ordine: 1\n", CUSTOMS: b"dogana: 1\n", "img/ordine.yaml": b"immagine: 1\n",
                "wheels/mialib.whl": b"PK\xff\x00", "listino.xlsx": b"PK\xff\x01"}  # fmt: skip
    for path, content in contents.items():
        file = draft(project, path)
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_bytes(content)
    console.reload()
    console.wait_for_selector(".view-line")
    return console


def open_files(page):
    page.click("#open-files")
    expect(page.locator("#files-dialog")).to_be_visible()


def row(page, path):
    return page.locator(f'#files-list li[data-path="{path}"]')


def pick(page, *paths):
    for path in paths:
        row(page, path).get_by_role("checkbox").click()


def open_from_list(page, *paths):
    """One after the other: at each click the window closes."""
    for path in paths:
        open_files(page)
        row(page, path).get_by_role("button").click()
        expect(page.locator("#files-dialog")).to_be_hidden()


def file_tabs(page):
    return page.locator("#files [role=tab]")


def current_tab(page):
    return page.locator("#files [aria-selected=true]")


def picked(page):
    """The rows with the box ticked, and those with the box halfway."""
    found = "(state) => [...document.querySelectorAll('#files-list li')].filter((li) => li.querySelector('input')[state]).map((li) => li.dataset.path)"
    return page.evaluate(found, "checked"), page.evaluate(found, "indeterminate")


def window(page, name):
    """Presses a button of the window."""
    page.locator("#files-dialog").get_by_role("button", name=name, exact=True).click()


def answer(page, value=None):
    if value is not None:
        page.fill("#dialog-content input", value)
    page.click("#dialog-buttons .primary")


def on_disk(project):
    folder = project / "functions/alfa/draft"
    return sorted(str(file.relative_to(folder)) for file in folder.rglob("*") if file.is_file())


def upload(page, **contents):
    """As if they had been chosen with Carica file. The names have __ in place of the dot."""
    page.set_input_files("#files-input", [{"name": name.replace("__", "."), "mimeType": "", "buffer": content} for name, content in contents.items()])


def drop(page, target, *paths, last="drop"):
    """Drags files and folders of the disk over the page, as the Finder does."""
    box = page.locator(target).bounding_box() if isinstance(target, str) else target.bounding_box()
    at = {"x": box["x"] + box["width"] / 2, "y": box["y"] + box["height"] / 2}
    data = {"items": [], "files": [str(path) for path in paths], "dragOperationsMask": 1}
    session = page.context.new_cdp_session(page)
    for kind in ("dragEnter", "dragOver", last):
        session.send("Input.dispatchDragEvent", {"type": kind, "data": data, **at})


def drag(page, path, onto):
    """The mouse must move, also from a row to itself, or it is a click."""
    row(page, path).drag_to(row(page, onto), source_position={"x": 200, "y": 10}, target_position={"x": 300, "y": 20})


def write_in_editor(page, text):
    page.click("#editor .view-lines")
    page.keyboard.press("ControlOrMeta+a")
    page.keyboard.insert_text(text)


FIXED = ["function.yaml", "handler.py", "requirements.txt"]


def test_only_the_open_files_have_a_tab(files):
    expect(file_tabs(files)).to_have_text(FIXED)
    expect(files.locator("#open-files")).to_have_text("File (9)")
    open_from_list(files, "config.py")
    expect(file_tabs(files)).to_have_text([*FIXED, "config.py"])
    expect(current_tab(files)).to_have_text("config.py")
    expect(files.locator("#editor .view-lines")).to_contain_text("SOGLIA")
    open_files(files)
    expect(row(files, "config.py")).to_contain_text("aperto")
    expect(row(files, ORDER)).not_to_contain_text("aperto")
    expect(row(files, "config.py").locator(".size")).to_have_text("11 B")  # small, but not nothing


def test_no_tooltip_without_a_text(files):
    """A title that is not there must not become the word undefined."""
    open_files(files)
    assert files.evaluate("[...document.querySelectorAll('[title]')].filter((e) => ['', 'undefined', 'null'].includes(e.title)).map((e) => e.textContent)") == []


def test_close_a_tab(files, project):
    close = files.locator("#files").get_by_role("button", name="Chiudi")
    expect(close).to_have_count(0)  # the three beside the code stay
    open_from_list(files, "config.py", ORDER, CUSTOMS)
    expect(close).to_have_count(3)
    files.click("#files >> text=ordine.yaml")
    files.get_by_role("button", name=f"Chiudi {ORDER}").click()
    expect(file_tabs(files)).to_have_text([*FIXED, "config.py", "dogana.yaml"])
    expect(current_tab(files)).to_have_text("dogana.yaml")
    expect(files.locator("#editor .view-lines")).to_contain_text("dogana")
    files.focus("#files [aria-selected=true]")
    files.keyboard.press("Delete")
    expect(current_tab(files)).to_have_text("config.py")
    expect(current_tab(files)).to_be_focused()
    files.click("#files >> text=handler.py")
    files.keyboard.press("Delete")
    files.get_by_role("button", name="Chiudi config.py").click()  # not the active one: what is open stays
    expect(file_tabs(files)).to_have_text(FIXED)
    expect(current_tab(files)).to_have_text("handler.py")
    assert draft(project, "config.py").exists() and draft(project, ORDER).exists() and draft(project, CUSTOMS).exists()


def test_close_a_tab_with_edits(files, project):
    close = files.get_by_role("button", name="Chiudi config.py")
    open_from_list(files, "config.py")
    write_in_editor(files, "SOGLIA = 4")
    close.click()
    expect(files.locator("#dialog-content")).to_contain_text("«config.py»")
    files.click("#dialog-buttons >> text=Annulla")
    expect(files.locator("#files .unsaved")).to_have_text("config.py")
    close.click()
    files.click("#dialog-buttons >> text=Salva")
    expect(file_tabs(files)).to_have_text(FIXED)
    assert draft(project, "config.py").read_text() == "SOGLIA = 4"

    open_from_list(files, "config.py")
    write_in_editor(files, "SOGLIA = 5")
    close.click()
    files.click("#dialog-buttons >> text=Scarta")
    expect(file_tabs(files)).to_have_text(FIXED)
    expect(files.locator("#save")).not_to_have_class(re.compile("unsaved"))
    open_from_list(files, "config.py")
    expect(files.locator("#editor .view-lines")).to_have_text(re.compile("SOGLIA.=.4"))
    assert draft(project, "config.py").read_text() == "SOGLIA = 4"


def test_short_names_of_the_tabs(files):
    open_from_list(files, ORDER)
    expect(current_tab(files)).to_have_text("ordine.yaml")
    expect(current_tab(files)).to_have_attribute("title", ORDER)
    open_from_list(files, "img/ordine.yaml")
    expect(file_tabs(files)).to_have_text([*FIXED, ORDER, "img/ordine.yaml"])
    files.get_by_role("button", name=f"Chiudi {ORDER}").click()
    expect(current_tab(files)).to_have_text("ordine.yaml")
    expect(current_tab(files)).to_have_attribute("title", "img/ordine.yaml")


def test_many_tabs(files, project):
    draft(project, "un-nome-piuttosto-lungo.txt").write_text("x")
    files.set_viewport_size({"width": 800, "height": 600})
    open_files(files)
    files.check("#files-all")
    files.click("#files-selection >> text=Apri")
    expect(file_tabs(files)).to_have_count(8)
    expect(files.locator("#files-dialog")).to_be_hidden()

    def visible():
        row, tab, button = (files.locator(s).bounding_box() for s in ("#files", "#files [aria-selected=true]", "#open-files"))
        assert row["x"] <= tab["x"] and tab["x"] + tab["width"] <= row["x"] + row["width"] + 1
        assert button["x"] >= row["x"] + row["width"] and button["x"] + button["width"] <= 800
        assert files.evaluate("document.documentElement.scrollWidth") <= 800

    visible()
    files.focus("#files [aria-selected=true]")
    for _ in range(8):  # all around
        files.keyboard.press("ArrowRight")
        files.wait_for_timeout(200)  # the browser scrolls too, a little later, if it is not told not to
        visible()
    assert files.locator("#files").evaluate("e => e.scrollWidth > e.clientWidth")


def test_selection_counts_only_what_is_ticked(files):
    open_files(files)
    pick(files, "wheels/mialib.whl")
    assert picked(files) == (["wheels/mialib.whl"], ["wheels"])
    expect(files.locator("#files-selection")).to_contain_text("1 di 9")
    pick(files, "wheels/mialib.whl", "rules")
    assert picked(files) == (["rules", "rules/estero", CUSTOMS, ORDER], [])
    pick(files, ORDER)
    assert picked(files) == (["rules/estero", CUSTOMS], ["rules"])
    files.click("#files-all")
    assert len(picked(files)[0]) == 9 + 4 and picked(files)[1] == []
    expect(files.locator("#files-selection")).to_contain_text("9 di 9")
    files.click("#files-all")
    assert picked(files) == ([], [])
    pick(files, "config.py")
    files.keyboard.press("Escape")
    open_files(files)
    assert picked(files) == ([], [])  # each time from the start


def test_folders_open_and_close(files):
    open_files(files)
    folder = row(files, "rules").get_by_role("button")
    expect(folder).to_have_attribute("aria-expanded", "true")
    folder.click()
    expect(row(files, ORDER)).to_have_count(0)
    expect(row(files, CUSTOMS)).to_have_count(0)
    expect(folder).to_have_attribute("aria-expanded", "false")
    expect(row(files, "rules")).to_contain_text("2 file")
    pick(files, "rules")
    expect(files.locator("#files-selection")).to_contain_text("2 di 9")
    files.keyboard.press("Escape")
    open_files(files)
    expect(row(files, ORDER)).to_have_count(0)  # as it was left
    folder.click()
    expect(row(files, ORDER)).to_be_visible()


def test_open_several_files(files):
    opening = files.locator("#files-selection").get_by_role("button", name="Apri")
    open_files(files)
    row(files, "listino.xlsx").get_by_role("button").click()  # it is not text: chosen, not opened
    expect(row(files, "listino.xlsx").get_by_role("checkbox")).to_be_checked()
    expect(files.locator("#files-message")).to_contain_text("Non è testo")
    expect(opening).to_be_disabled()
    pick(files, "config.py", ORDER)
    opening.click()
    expect(files.locator("#files-dialog")).to_be_hidden()
    expect(file_tabs(files)).to_have_text([*FIXED, "config.py", "ordine.yaml"])


def test_fixed_files_are_marked(files):
    open_files(files)
    expect(files.locator("#files-list li", has_text="fisso")).to_have_count(3)
    message = files.locator("#files-message")
    pick(files, "handler.py")
    expect(message).to_contain_text("handler.py")
    expect(message).to_contain_text("non si elimina")
    pick(files, "requirements.txt")
    expect(message).to_contain_text("handler.py, requirements.txt")
    pick(files, "handler.py", "requirements.txt", "config.py")
    expect(message).not_to_contain_text("handler.py")


@pytest.mark.parametrize("scheme", ["light", "dark"])
def test_types_of_files(files, project, scheme):
    files.emulate_media(color_scheme=scheme)
    for name in ("LOGO.PNG", "senza", ".nascosto", "archivio.tar.gz", "font.woff2"):
        draft(project, name).write_bytes(b"\xff")
    open_files(files)

    def look(path):
        label = f'#files-list li[data-path="{path}"] [data-type]'
        assert contrast(files, label, "color", "backgroundColor", under="#files-dialog") >= 4.5, path
        return files.locator(label).evaluate("e => [e.dataset.type, e.innerText, getComputedStyle(e).color]")

    looks = {path: look(path) for path in ("handler.py", ORDER, "listino.xlsx", "LOGO.PNG", "archivio.tar.gz", "font.woff2", "senza", ".nascosto")}
    assert {path: found[:2] for path, found in looks.items()} == {
        "handler.py": ["py", "PY"], ORDER: ["yaml", "YAML"], "listino.xlsx": ["xlsx", "XLSX"], "LOGO.PNG": ["png", "PNG"],
        "archivio.tar.gz": ["gz", "GZ"], "font.woff2": ["woff2", "WOFF"], "senza": ["", "–"], ".nascosto": ["", "–"],
    }  # fmt: skip
    assert len({looks[path][2] for path in ("handler.py", ORDER, "listino.xlsx", "LOGO.PNG", "archivio.tar.gz")}) == 5


def test_the_files_from_the_keyboard(files):
    files.focus("#open-files")
    files.keyboard.press("Enter")
    expect(files.locator("#files-dialog")).to_be_visible()
    first, second = (files.locator("#files-list li").nth(i) for i in (0, 1))
    first.get_by_role("button").focus()
    files.keyboard.press("ArrowDown")
    expect(second.get_by_role("button")).to_be_focused()
    files.keyboard.press("ArrowUp")
    expect(first.get_by_role("button")).to_be_focused()
    files.keyboard.press("ArrowUp")  # there is nothing above
    expect(first.get_by_role("button")).to_be_focused()
    first.get_by_role("checkbox").focus()
    files.keyboard.press("Space")
    expect(first.get_by_role("checkbox")).to_be_checked()
    expect(first.get_by_role("checkbox")).to_be_focused()
    files.keyboard.press("ArrowDown")
    expect(second.get_by_role("checkbox")).to_be_focused()
    files.keyboard.press("ControlOrMeta+Enter")  # what is under the window does nothing
    files.keyboard.press("Escape")
    expect(files.locator("#files-dialog")).to_be_hidden()
    expect(files.locator("#open-files")).to_be_focused()
    expect(files.locator("#outcome")).to_be_empty()


def test_files_seen_while_the_window_is_open(files, project):
    """Another editor adds a file: the list follows, and what one is doing stays as it is."""
    open_files(files)
    pick(files, "config.py")
    expect(row(files, "config.py").get_by_role("checkbox")).to_be_focused()
    draft(project, "altro.txt").write_text("x")
    draft(project, CUSTOMS).unlink()
    files.evaluate("window.dispatchEvent(new Event('focus'))")
    expect(row(files, "altro.txt")).to_be_visible()
    expect(row(files, CUSTOMS)).to_have_count(0)
    assert picked(files) == (["config.py"], [])
    expect(row(files, "config.py").get_by_role("checkbox")).to_be_focused()


def test_files_window_and_the_token(files):
    open_files(files)
    expire(files)
    row(files, "config.py").get_by_role("button").click()
    token_field(files).fill("x")  # nothing covers it
    expect(files.locator("#files-dialog")).to_be_hidden()
    log_in_again(files)
    expect(files.locator("#work")).to_be_visible()
    open_from_list(files, "config.py")


def test_back_closes_the_files(files):
    files.click("#open-home")
    files.click("#functions >> text=alfa")
    open_files(files)
    files.go_back()
    expect(files.locator("#files-dialog")).to_be_hidden()
    expect(files.locator("#home-page")).to_be_visible()


def test_error_in_a_closed_file_opens_its_tab(files, project):
    draft(project, "config.py").write_text("def soglia():\n    return 1 / 0\n")
    edit(files, "handler.py", "import config\ndef handler(event, context): return config.soglia()")
    files.click("#run")
    files.click("#result-body >> text=Vai a config.py, riga 2")
    expect(current_tab(files)).to_have_text("config.py")
    expect(files.locator("#editor .view-lines")).to_contain_text("soglia")
    assert files.evaluate("document.activeElement.closest('#editor') !== null")


def test_new_file_in_the_chosen_folder(files, project):
    open_files(files)
    pick(files, "rules")
    window(files, "Nuovo file")
    field = files.locator("#dialog-content input")
    expect(field).to_have_value("rules/")
    for taken in ("listino.xlsx", "img"):  # what does not open here, and a folder
        answer(files, taken)
        expect(files.locator("#dialog-error")).to_have_text(f"«{taken}» esiste già")
    answer(files, "rules/sconti.yaml")
    expect(files.locator("#files-dialog")).to_be_hidden()
    expect(current_tab(files)).to_have_text("sconti.yaml")
    expect(files.locator("#open-files")).to_have_text("File (10)")
    assert draft(project, "rules/sconti.yaml").read_text() == ""
    files.wait_for_timeout(200)  # the window that closes must not take the focus back
    files.keyboard.insert_text("sconto: 5")
    expect(files.locator("#editor .view-lines")).to_contain_text("sconto")


def test_new_folder(files, project):
    before = on_disk(project)
    open_files(files)
    window(files, "Nuova cartella")
    for wrong, why in {"rules": "esiste già", "config.py": "esiste già", "../fuori": "non ammesso", " / ": "non ammesso", "dati/.git": "non ammesso", "__pycache__": "non ammesso",
                       "config.py/x": "«config.py» esiste già"}.items():  # fmt: skip
        answer(files, wrong)
        expect(files.locator("#dialog-error")).to_contain_text(why)
    answer(files, "dati/2026")
    expect(row(files, "dati/2026")).to_be_visible()
    assert picked(files) == (["dati/2026"], ["dati"])
    expect(files.locator("#files-message")).to_contain_text("almeno un file")
    expect(files.locator("#files-actions >> text=Scarica")).to_be_disabled()  # there is nothing in it
    assert on_disk(project) == before and not draft(project, "dati").exists()
    window(files, "Chiudi")
    open_files(files)
    expect(row(files, "config.py")).to_be_visible()
    expect(row(files, "dati")).to_have_count(0)
    window(files, "Nuova cartella")
    answer(files, "dati")
    window(files, "Nuovo file")
    expect(files.locator("#dialog-content input")).to_have_value("dati/")
    answer(files, "dati/a.txt")
    expect(current_tab(files)).to_have_text("a.txt")
    assert draft(project, "dati/a.txt").is_file()


def test_an_empty_folder_is_renamed_moved_and_deleted(files, project):
    before = on_disk(project)
    open_files(files)
    window(files, "Nuova cartella")
    answer(files, "dati")
    window(files, "Rinomina")
    answer(files, "..")
    expect(files.locator("#dialog-error")).to_contain_text("non ammesso")
    answer(files, "archivio")
    expect(row(files, "archivio")).to_be_visible()
    assert picked(files)[0] == ["archivio"]
    window(files, "Sposta")
    files.select_option("#dialog-content select", "img")
    answer(files)
    expect(row(files, "img/archivio")).to_be_visible()
    assert picked(files)[0] == ["img/archivio"]
    window(files, "Elimina")  # nothing is lost: it does not ask
    expect(row(files, "img/archivio")).to_have_count(0)
    expect(files.locator("#dialog")).to_be_hidden()
    assert on_disk(project) == before


def test_download_from_the_window(files):
    def saved():
        with files.expect_download() as found:
            window(files, "Scarica")
        return found.value

    open_files(files)
    pick(files, "listino.xlsx")
    file = saved()
    assert file.suggested_filename == "listino.xlsx" and pathlib.Path(file.path()).read_bytes() == b"PK\xff\x01"
    pick(files, "listino.xlsx", "rules")
    file = saved()
    assert file.suggested_filename == "alfa-files.zip"
    assert sorted(zipfile.ZipFile(file.path()).namelist()) == [CUSTOMS, ORDER]


def test_rename(files, project):
    open_from_list(files, ORDER, "config.py", ORDER)
    open_files(files)
    pick(files, ORDER)
    window(files, "Rinomina")
    expect(files.locator("#dialog-content input")).to_have_value("ordine.yaml")
    before = on_disk(project)
    for wrong, why in {"estero": "esiste già", "a/b.yaml": "usa Sposta"}.items():
        answer(files, wrong)
        expect(files.locator("#dialog-error")).to_contain_text(why)
    assert on_disk(project) == before
    answer(files, "ordini.yaml")
    expect(files.locator("#files-message")).to_contain_text("Il codice")
    assert picked(files)[0] == ["rules/ordini.yaml"]
    expect(file_tabs(files)).to_have_text([*FIXED, "ordini.yaml", "config.py"])  # where it was
    expect(current_tab(files)).to_have_text("ordini.yaml")
    expect(files.locator("#editor .view-lines")).to_contain_text("ordine")
    pick(files, "rules/ordini.yaml", "rules")
    window(files, "Rinomina")
    answer(files, "regole")
    expect(row(files, "regole/estero/dogana.yaml")).to_be_visible()
    expect(row(files, "rules")).to_have_count(0)
    assert "regole/ordini.yaml" in on_disk(project) and not draft(project, "rules").exists()
    pick(files, "regole", "wheels/mialib.whl")
    window(files, "Rinomina")  # the only file of its folder: it is not the folder
    expect(files.locator("#dialog-content input")).to_have_value("mialib.whl")


def test_names_that_differ_only_in_case(files, project):
    """On some systems they are the same file. The message says the name that is there, not the one written."""
    draft(project, "img/Config.py").write_bytes(b"")
    before = on_disk(project)
    open_files(files)
    expect(row(files, "img/Config.py")).to_be_visible()

    def refused(button, names):
        window(files, button)
        for name, there in names.items():
            answer(files, name)
            expect(files.locator("#dialog-error")).to_have_text(f"«{there}» esiste già")
        files.keyboard.press("Escape")
        expect(files.locator("#dialog")).to_be_hidden()

    refused("Nuova cartella", {"Rules": "rules", "RULES/2026": "rules", "rules/Estero": "rules/estero", "Config.py": "config.py"})
    refused("Nuovo file", {"Handler.py": "handler.py", "Rules/iva.yaml": "rules", "rules/Ordine.yaml": ORDER})
    pick(files, "listino.xlsx")
    refused("Rinomina", {"CONFIG.py": "config.py", "Img": "img"})
    pick(files, "listino.xlsx", "config.py")
    window(files, "Sposta")
    files.select_option("#dialog-content select", "img")
    answer(files)
    expect(files.locator("#dialog-error")).to_have_text("«img/Config.py» esiste già")
    files.keyboard.press("Escape")
    drag(files, "config.py", "img")
    expect(files.locator("#files-message")).to_have_text("«img/Config.py» esiste già")
    assert on_disk(project) == before
    window(files, "Rinomina")
    answer(files, "Config.py")  # its own name can change that way
    expect(row(files, "Config.py")).to_be_visible()
    assert "Config.py" in on_disk(project) and "config.py" not in on_disk(project)


def test_move_a_folder(files, project):
    open_from_list(files, CUSTOMS)
    open_files(files)
    row(files, "img").get_by_role("button").click()  # closed: it opens to show what has arrived
    pick(files, "rules")
    window(files, "Sposta")
    places = files.locator("#dialog-content select option")
    expect(places).to_have_text(["img", "wheels"])
    files.select_option("#dialog-content select", "img")
    answer(files)
    expect(row(files, "img/rules/estero/dogana.yaml")).to_be_visible()
    assert picked(files)[0][0] == "img/rules"
    expect(current_tab(files)).to_have_attribute("title", "img/rules/estero/dogana.yaml")
    assert draft(project, "img/rules/estero/dogana.yaml").read_text() == "dogana: 1\n" and not draft(project, "rules").exists()
    pick(files, "img/rules", "img/ordine.yaml", "img/rules/ordine.yaml", "config.py")
    window(files, "Sposta")
    expect(places).to_have_text(["accanto a handler.py", "img", "img/rules", "img/rules/estero", "wheels"])
    before = on_disk(project)
    files.select_option("#dialog-content select", "wheels")
    answer(files)
    expect(files.locator("#dialog-error")).to_contain_text("wheels/ordine.yaml")  # two with the same name: nothing moves
    assert on_disk(project) == before


def test_actions_that_are_off(files):
    def off():
        return files.locator("#files-actions button:disabled").all_inner_texts()

    open_files(files)
    expect(files.locator("#files-actions button")).to_have_count(0)
    pick(files, "config.py")
    expect(files.locator("#files-actions button")).to_have_text(["Apri", "Scarica", "Rinomina", "Sposta", "Elimina"])
    assert off() == []
    pick(files, "rules")
    assert off() == ["Rinomina"]
    pick(files, "config.py", "rules", "requirements.txt")
    assert off() == ["Rinomina", "Sposta"]
    pick(files, "handler.py")
    assert off() == ["Rinomina", "Sposta", "Elimina"]
    expect(files.locator("#files-message")).to_contain_text("handler.py non si elimina")


def test_nowhere_to_move(files, project):
    shutil.rmtree(project / "functions/alfa/draft/rules"), shutil.rmtree(project / "functions/alfa/draft/img"), shutil.rmtree(project / "functions/alfa/draft/wheels")
    open_files(files)
    pick(files, "config.py")
    window(files, "Sposta")
    expect(files.locator("#files-message")).to_contain_text("Nuova cartella")
    expect(files.locator("#dialog")).to_be_hidden()


def test_delete_from_the_window(files, project):
    open_from_list(files, "config.py", ORDER)
    open_files(files)
    pick(files, "rules")
    window(files, "Elimina")
    expect(files.locator("#dialog-title")).to_have_text("Eliminare 2 file?")
    expect(files.locator("#dialog-content li")).to_have_text([CUSTOMS, ORDER])
    expect(files.locator("#files-dialog")).to_be_visible()  # it stays, under the question
    files.click("#dialog-buttons >> text=Annulla")
    assert picked(files)[0] == ["rules", "rules/estero", CUSTOMS, ORDER]
    window(files, "Elimina")
    answer(files)
    expect(row(files, "rules")).to_have_count(0)
    expect(files.locator("#files-message")).to_contain_text("2 file")
    expect(files.locator("#files-actions button")).to_have_count(0)
    expect(file_tabs(files)).to_have_text([*FIXED, "config.py"])
    assert not draft(project, "rules").exists()


def test_unsaved_edits_and_the_window(files, project):
    open_from_list(files, "config.py")
    write_in_editor(files, "SOGLIA = 9")
    open_files(files)
    pick(files, "listino.xlsx")
    window(files, "Sposta")  # it has nothing to do with the edits
    expect(files.locator("#dialog-title")).to_have_text("Sposta «listino.xlsx»")
    files.click("#dialog-buttons >> text=Annulla")
    pick(files, "config.py")
    window(files, "Elimina")
    expect(files.locator("#dialog-content li")).to_have_text(["config.py non salvato", "listino.xlsx"])
    files.click("#dialog-buttons >> text=Annulla")
    window(files, "Sposta")
    expect(files.locator("#dialog-title")).to_have_text("Modifiche non salvate")
    files.click("#dialog-buttons >> text=Annulla")
    expect(files.locator("#dialog")).to_be_hidden()
    assert draft(project, "config.py").read_text() == "SOGLIA = 3\n"
    window(files, "Sposta")
    files.click("#dialog-buttons >> text=Salva")
    expect(files.locator("#dialog-title")).to_have_text("Sposta 2 elementi")
    files.select_option("#dialog-content select", "img")
    answer(files)
    expect(row(files, "img/config.py")).to_be_visible()
    assert draft(project, "img/config.py").read_text() == "SOGLIA = 9"
    expect(files.locator("#editor .view-lines")).to_contain_text("SOGLIA = 9")
    window(files, "Chiudi")
    expect(files.locator("#files .unsaved")).to_have_count(0)


def test_file_changed_meanwhile(files, project):
    open_files(files)
    pick(files, "config.py")
    draft(project, "config.py").write_text("SOGLIA = 10\nALTRO = 1\n")
    draft(project, "nuovo.txt").write_text("")
    window(files, "Elimina")
    answer(files)
    expect(files.locator("#files-message")).to_contain_text("modificato fuori")
    expect(row(files, "nuovo.txt")).to_be_visible()  # the list is the one of now
    assert draft(project, "config.py").exists() and picked(files)[0] == ["config.py"]
    window(files, "Rinomina")
    draft(project, "config.py").write_text("SOGLIA = 11\n")
    answer(files, "altro.py")
    expect(files.locator("#dialog-error")).to_contain_text("modificato fuori")
    answer(files, "altro.py")  # a second attempt starts from what is there now
    expect(row(files, "altro.py")).to_be_visible()
    window(files, "Elimina")
    answer(files)
    expect(row(files, "altro.py")).to_have_count(0)
    assert not draft(project, "altro.py").exists() and not draft(project, "config.py").exists()


def test_a_file_that_is_only_here(files, project):
    """Deleted on the disk while it has edits, and kept: there is nothing to delete there."""
    open_from_list(files, "config.py")
    write_in_editor(files, "SOGLIA = 9")
    draft(project, "config.py").unlink()
    files.click("#open-files")
    files.click("#dialog-buttons >> text=Tieni la mia")
    pick(files, "config.py")
    window(files, "Elimina")
    answer(files)
    expect(row(files, "config.py")).to_have_count(0)
    expect(file_tabs(files)).to_have_text(FIXED)


def test_upload_files(files, project):
    open_files(files)
    pick(files, "rules")
    for button, field in {"Carica file": "#files-input", "Carica cartella": "#folder-input"}.items():
        with files.expect_file_chooser() as chooser:
            window(files, button)
        assert chooser.value.element.get_attribute("id") == field[1:]
    accented = "pi\u00f9 50% & #1.csv"
    upload(files, **{unicodedata.normalize("NFD", accented): b"a,b", "vuoto": b"", "__gitkeep": b"", "foto__PNG": b"\x89PNG\xff"})
    expect(files.locator("#files-message")).to_have_text("Caricati: 4 file.")
    for name, label in {accented: "CSV", "vuoto": "–", ".gitkeep": "–", "foto.PNG": "PNG"}.items():
        expect(row(files, f"rules/{name}").locator(".file-type")).to_have_text(label)
    assert {f"rules/{name}" for name in (accented, "vuoto", ".gitkeep", "foto.PNG")} <= set(on_disk(project))  # recomposed: Linux would not find it
    assert draft(project, f"rules/{accented}").read_bytes() == b"a,b"
    assert picked(files)[0][0] == "rules"  # the next ones go there too
    upload(files, vuoto=b"x")  # the same name, again
    expect(files.locator("#dialog-content li")).to_have_text(["rules/vuoto"])


def test_upload_a_folder(files, project, tmp_path):
    for name in ("a.txt", "sotto/b.txt", ".DS_Store", "__pycache__/x"):
        (tmp_path / "dati" / name).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / "dati" / name).write_text(name)
    open_files(files)
    files.set_input_files("#folder-input", tmp_path / "dati")
    expect(files.locator("#files-message")).to_contain_text("Caricati: 2 file. Saltati: 2")
    assert [path for path in on_disk(project) if path.startswith("dati")] == ["dati/a.txt", "dati/sotto/b.txt"]


def test_upload_names_already_there(files, project):
    open_from_list(files, "config.py")
    write_in_editor(files, "SOGLIA = 9")
    open_files(files)
    new = {"config__py": b"SOGLIA = 100\n", "listino__xlsx": b"PK\xff\x02", "nuovo__txt": b"x"}

    upload(files, **new)
    expect(files.locator("#dialog-content li")).to_have_text(["config.py non salvato", "listino.xlsx"])
    files.click("#dialog-buttons >> text=Annulla")
    expect(files.locator("#dialog")).to_be_hidden()
    assert "nuovo.txt" not in on_disk(project)

    upload(files, **new)
    files.click("#dialog-buttons >> text=Carica solo gli altri")
    expect(row(files, "nuovo.txt")).to_be_visible()
    assert draft(project, "listino.xlsx").read_bytes() == b"PK\xff\x01" and draft(project, "config.py").read_text() == "SOGLIA = 3\n"
    expect(files.locator("#editor .view-lines")).to_contain_text("SOGLIA = 9")

    upload(files, **new)
    expect(files.locator("#dialog-buttons button")).to_have_text(["Annulla", "Sostituisci"])  # there are no others
    files.click("#dialog-buttons >> text=Sostituisci")
    expect(files.locator("#files-message")).to_have_text("Caricati: 3 file.")
    expect(files.locator("#dialog")).to_be_hidden()  # which copy to keep has already been said
    assert draft(project, "listino.xlsx").read_bytes() == b"PK\xff\x02"
    window(files, "Chiudi")
    expect(files.locator("#editor .view-lines")).to_contain_text("SOGLIA = 100")
    expect(file_tabs(files)).to_have_text([*FIXED, "config.py"])
    expect(files.locator("#files .unsaved")).to_have_count(0)


def test_upload_too_large(files, project):
    sent = []
    files.on("request", lambda request: request.method == "PUT" and sent.append(request.url))
    open_files(files)
    upload(files, grande__bin=bytes(20 * 1024 * 1024 + 1), giusto__bin=bytes(1024))
    expect(files.locator("#files-message")).to_have_text("Caricati: 1 file. Non caricati: grande.bin (supera 20 MB).")
    assert len(sent) == 1 and "giusto.bin" in sent[0]
    expect(row(files, "giusto.bin").locator(".size")).to_have_text("1 KB")


def test_upload_interrupted(files, project):
    files.route(re.compile(r"/content\?path=(b|no\d)\.txt"), lambda route: route.abort())
    open_files(files)
    upload(files, a__txt=b"a", b__txt=b"b", c__txt=b"c")
    expect(files.locator("#files-message")).to_contain_text("Caricati: 2 file. Non caricati: b.txt (")
    assert {"a.txt", "c.txt"} < set(on_disk(project)) and "b.txt" not in on_disk(project)
    upload(files, **{f"no{n}__txt": b"" for n in range(7)})  # a long list is cut
    expect(files.locator("#files-message")).to_contain_text("e altri 2")


def held(page, pattern):
    """The requests to these addresses wait: each one goes on with continue_()."""
    waiting = []
    page.route(pattern, waiting.append)
    return waiting


@pytest.mark.parametrize("stop", ["button", "Escape", "back"])
def test_upload_is_stopped(files, project, stop):
    waiting = held(files, "**/content?path=a.txt*")
    files.click("#open-home")
    files.click("[data-id='functions/alfa']")
    open_files(files)
    upload(files, a__txt=b"a", b__txt=b"b", c__txt=b"c")
    message = files.locator("#files-message")
    expect(message).to_have_text("Carico 1 di 3…")
    expect(files.locator("#close-files")).to_have_text("Interrompi")  # Chiudi would not say what happens to the others
    if stop == "button":
        window(files, "Interrompi")
    elif stop == "Escape":
        files.keyboard.press("Escape")
    else:
        files.go_back()
        message = files.locator("#toast")
    expect(message).to_have_text("Mi fermo dopo questo file…")  # before the first one goes on
    if stop != "back":
        expect(files.locator("#files-dialog")).to_be_visible()
    waiting[0].continue_()
    expect(message).to_have_text("Caricati: 1 file. Interrotto, non caricati: 2 file.")
    assert "a.txt" in on_disk(project) and not {"b.txt", "c.txt"} & set(on_disk(project))
    if stop != "back":
        window(files, "Chiudi")
        upload(files, b__txt=b"b")  # the next one is not stopped
        expect(files.locator("#toast")).to_have_text("Caricati: 1 file.")


def test_upload_stops_when_the_draft_is_full(files, project, monkeypatch):
    monkeypatch.setattr("litefunc.drafts.MAX_DRAFT_FILES", 10)
    sent = []
    files.on("request", lambda request: request.method == "PUT" and sent.append(request.url))
    open_files(files)
    upload(files, a__txt=b"", b__txt=b"", c__txt=b"", d__txt=b"")
    expect(files.locator("#files-message")).to_have_text("Caricati: 1 file. Non caricati: b.txt (la bozza supererebbe 10 file) e altri 2.")
    assert len(sent) == 2


@pytest.mark.parametrize("change", ["Rinomina", "Elimina", "Sostituisci"])
def test_nothing_is_written_in_a_file_that_is_changing(files, project, change):
    """What is written while it is moved, deleted or replaced would be lost: the page waits."""
    open_from_list(files, "config.py")
    waiting = held(files, re.compile("/files-move|/files-delete|/content"))
    open_files(files)
    if change == "Sostituisci":
        upload(files, config__py=b"SOGLIA = 100\n")
        files.click("#dialog-buttons >> text=Sostituisci")
    else:
        pick(files, "config.py")
        window(files, change)
        answer(files, *(["altro.py"] if change == "Rinomina" else []))
    expect(files.locator("#app[inert]")).to_have_count(1)
    files.evaluate("document.querySelector('#files-dialog').close()")  # as Chrome does at the second Esc, whatever the page says
    box = files.locator("#editor").bounding_box()
    files.mouse.click(box["x"] + 200, box["y"] + 10)
    files.keyboard.insert_text("perso")
    files.wait_for_timeout(200)
    expect(files.locator("#editor .view-lines")).not_to_contain_text("perso")
    waiting[0].continue_()
    expect(files.locator("#toast")).not_to_be_empty()
    write_in_editor(files, "SOGLIA = 9")  # and then it can be used again
    expect(files.locator("#editor .view-lines")).to_have_text("SOGLIA = 9")


def test_drop_from_the_computer(files, project, tmp_path):
    for n in range(120):  # the browser gives at most 100 of them at a time
        (tmp_path / "tanti/sotto").mkdir(parents=True, exist_ok=True)
        (tmp_path / f"tanti/sotto/{n}.txt").write_text("x")
    (tmp_path / "tanti/.git").mkdir()
    (tmp_path / "tanti/.git/config").write_text("x")
    (tmp_path / "solo.txt").write_text("solo")
    open_files(files)
    drop(files, row(files, "rules"), tmp_path / "solo.txt", last="dragOver")
    expect(row(files, "rules")).to_have_class("drop")
    expect(files.locator("#files-message")).to_have_text("Carica in «rules»")
    drop(files, row(files, "rules"), tmp_path / "solo.txt")
    expect(row(files, "rules/solo.txt")).to_be_visible()
    expect(files.locator(".drop")).to_have_count(0)
    drop(files, row(files, "handler.py"), tmp_path / "solo.txt", tmp_path / "tanti")  # beside it
    expect(files.locator("#files-message")).to_have_text("Caricati: 121 file. Saltati: 1 (per esempio .git o .DS_Store).")
    assert "solo.txt" in on_disk(project) and sum(path.startswith("tanti/sotto/") for path in on_disk(project)) == 120
    before = on_disk(project)
    (tmp_path / "fuori.txt").write_text("x")
    drop(files, "#files-title", tmp_path / "fuori.txt")  # outside the list: nothing, and the page does not go away
    files.wait_for_timeout(200)
    expect(files.locator("#files-dialog")).to_be_visible()
    assert on_disk(project) == before


def test_drag_rows(files, project):
    before = on_disk(project)
    open_files(files)
    message = files.locator("#files-message")
    for _ in range(2):
        for target in ("rules/estero", "rules"):
            drag(files, "rules", target)
            expect(message).to_have_text("«rules» non può andare dentro sé stessa.")
    drag(files, "handler.py", "img")
    assert on_disk(project) == before and picked(files) == ([], [])
    pick(files, "handler.py", "config.py")
    drag(files, "config.py", "img")  # it would take the other one along
    expect(message).to_contain_text("«handler.py» è fisso")
    assert on_disk(project) == before

    pick(files, "handler.py", "listino.xlsx")
    drag(files, "config.py", "img")
    expect(row(files, "img/config.py")).to_be_visible()
    expect(row(files, "img/listino.xlsx")).to_be_visible()  # chosen too
    assert picked(files)[0] == ["img/config.py", "img/listino.xlsx"]
    drag(files, "rules", "img/ordine.yaml")  # not chosen: it goes alone, in the folder of that row
    expect(row(files, "img/rules/estero/dogana.yaml")).to_be_visible()
    assert picked(files)[0] == ["img/config.py", "img/listino.xlsx"]
    assert [path for path in on_disk(project) if "/" in path] == ["img/config.py", "img/listino.xlsx", "img/ordine.yaml", f"img/{CUSTOMS}", f"img/{ORDER}", "wheels/mialib.whl"]
    drag(files, "img/config.py", "handler.py")
    expect(row(files, "config.py")).to_be_visible()


def test_dragged_with_edits(files, project):
    open_from_list(files, "config.py")
    write_in_editor(files, "SOGLIA = 9")
    open_files(files)
    drag(files, "config.py", "img")
    expect(files.locator("#dialog-title")).to_have_text("Modifiche non salvate")
    files.click("#dialog-buttons >> text=Salva")
    expect(row(files, "img/config.py")).to_be_visible()
    assert draft(project, "img/config.py").read_text() == "SOGLIA = 9"


def test_done_is_said_when_the_list_is_up_to_date(files):
    def later(route):
        time.sleep(0.3)
        route.continue_()

    open_files(files)
    pick(files, "config.py")
    files.route("**/projects/p/functions/alfa", later)  # reading the draft again takes a while
    window(files, "Rinomina")
    answer(files, "altro.py")
    expect(files.locator("#files-message")).to_contain_text("Fatto")
    assert picked(files)[0] == ["altro.py"]
    window(files, "Elimina")
    answer(files)
    expect(files.locator("#files-message")).to_contain_text("Eliminati")
    assert row(files, "altro.py").count() == 0
