const $ = (id) => document.getElementById(id);
const TABS = { code: "Codice", test: "Test", settings: "Impostazioni", log: "Log", versions: "Versioni" };
const RESULT_TABS = { result: "Risultato", log: "Log", errors: "Errori" };
const METHODS = ["GET", "POST", "PUT", "PATCH", "DELETE"];
const FORM = "multipart/form-data";
const NAME = "[a-z0-9][a-z0-9\\-]{0,62}";

let monaco, editor, diffEditor;
/*
 * The open function or chain: server detail plus the state of the page. `id` is the name of a function,
 * or "chains/<name>". A chain is like a function with one file, without settings, draft and versions.
 */
let fn = null;
let tab = "code";
const busy = new Map(); // id -> "run" or "publish"

/* ---------- helpers ---------- */

/** Creates an element. Text always goes through text nodes, never through HTML. */
function el(tag, props = {}, ...children) {
  const node = document.createElement(tag);
  for (const [key, value] of Object.entries(props)) {
    if (key.startsWith("on")) node.addEventListener(key.slice(2), value);
    else if (key in node && typeof value !== "string") node[key] = value;
    else if (value != null) node.setAttribute(key, value);
  }
  node.append(...children);
  return node;
}

class ApiError extends Error {
  constructor(status, error) {
    super(error?.message ?? `errore ${status}`);
    this.status = status;
    this.current = error?.current;
  }
}

async function api(method, path, body) {
  const response = await fetch(`/api${path}`, {
    method,
    headers: body ? { "Content-Type": "application/json" } : {},
    body: body && JSON.stringify(body),
  });
  const data = response.status === 204 ? null : await response.json().catch(() => null);
  if (response.ok) return data;
  if (response.status === 401 && path !== "/login") showLogin(true);
  throw new ApiError(response.status, data?.error);
}

const encodePath = (path) => path.split("/").map(encodeURIComponent).join("/");
const isChain = (id) => id.startsWith("chains/");
const nameOf = (id) => id.replace("chains/", "");
const functionPath = (rest = "", id = fn.id) => `/${isChain(id) ? id : `functions/${id}`}${rest}`;
const formatDate = (seconds) => new Date(seconds * 1000).toLocaleString("it-IT", { dateStyle: "short", timeStyle: "medium" });

let toastTimer;
function toast(text) {
  $("toast").textContent = text;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => ($("toast").textContent = ""), 5000);
}

const errorText = (e) => (e instanceof TypeError && /fetch|load/i.test(e.message) ? "Il servizio non risponde" : e.message);

/** Runs an action started by the user and shows its errors. */
function action(work) {
  return async (...args) => {
    if (args[0] instanceof Event) args[0].preventDefault();
    try {
      await work(...args);
    } catch (e) {
      if (!(e instanceof ApiError)) console.error(e);
      if (e.status !== 401) toast(errorText(e));
    }
  };
}

let turn = Promise.resolve();
/**
 * Runs one piece of work at a time, so that the open function cannot change halfway through.
 * Work requested for a function that is no longer open is dropped. Never call it from inside other queued work.
 */
function inTurn(work, sameFunction = true) {
  const owner = fn;
  const result = turn.then(() => (sameFunction && owner !== fn ? undefined : work()));
  turn = result.catch(() => {});
  return result;
}
const queued = (work, sameFunction) => action((...args) => inTurn(() => work(...args), sameFunction));

/** Shows a dialog and resolves to the value of the chosen button, or to "" if it is closed. */
function ask(title, content, buttons) {
  const dialog = $("dialog");
  if (dialog.open) return Promise.resolve("");
  $("dialog-title").textContent = title;
  $("dialog-content").replaceChildren(...[content].flat());
  $("dialog-buttons").replaceChildren(
    el("button", { value: "", formnovalidate: "" }, "Annulla"),
    ...buttons.map(([value, label], i) => el("button", { value, class: i === buttons.length - 1 ? "primary" : "" }, label)),
  );
  // Enter in a field must confirm, not press the first button, which is Annulla
  dialog.onkeydown = (e) => {
    if (e.key === "Enter" && e.target.matches("input, select")) {
      e.preventDefault();
      $("dialog-buttons").lastChild.click();
    }
  };
  dialog.returnValue = "";
  dialog.showModal();
  return new Promise((resolve) => dialog.addEventListener("close", () => resolve(dialog.returnValue), { once: true }));
}

/** Builds accessible tabs: arrows move, only the selected one is reached with Tab. */
function renderTabs(container, items, selected, choose) {
  const hadFocus = container.contains(document.activeElement);
  const keys = items.map((i) => i.key);
  container.replaceChildren(
    ...items.map(({ key, label, unsaved }) =>
      el(
        "button",
        {
          type: "button",
          role: "tab",
          class: unsaved ? "unsaved" : "",
          "aria-selected": String(key === selected),
          tabIndex: key === selected ? 0 : -1,
          onclick: () => choose(key),
          onkeydown: (e) => {
            const step = { ArrowRight: 1, ArrowLeft: -1 }[e.key];
            if (step) choose(keys[(keys.indexOf(key) + step + keys.length) % keys.length]);
          },
        },
        label,
      ),
    ),
  );
  if (hadFocus) container.querySelector("[aria-selected=true]")?.focus();
}

/* ---------- login ---------- */

async function showLogin(configured) {
  $("app").hidden = true;
  $("login").hidden = false;
  $("login-text").textContent = configured
    ? "Inserisci la password della console."
    : "Primo avvio: scegli la password della console, di almeno 8 caratteri.";
  $("password").autocomplete = configured ? "current-password" : "new-password";
  $("login-form").onsubmit = async (event) => {
    event.preventDefault();
    try {
      await api("POST", configured ? "/login" : "/password", { password: $("password").value });
    } catch (e) {
      $("login-error").textContent = e.message;
      return;
    }
    $("password").value = $("login-error").textContent = "";
    $("login").hidden = true;
    await start();
  };
  $("password").focus();
}

async function start() {
  $("app").hidden = false;
  if (fn) return; // the session had expired: unsaved work is still open
  await loadFunctions();
  const [, id, wanted] = /^#\/((?:chains\/)?[^/]+)\/?(.*)$/.exec(location.hash) ?? [];
  if (wanted in TABS) tab = wanted;
  if (sidebarButtons().some((b) => b.dataset.id === id)) await inTurn(() => openFunction(id), false);
}

/* ---------- functions ---------- */

const sidebarButtons = () => [...$("sidebar").querySelectorAll("li button")];

async function loadFunctions() {
  const [functions, chains] = await Promise.all([api("GET", "/functions"), api("GET", "/chains")]);
  const item = (id) =>
    el("li", {}, el("button", { "data-id": id, "aria-current": String(id === fn?.id), title: nameOf(id), onclick: queued(() => openFunction(id), false) }, nameOf(id)));
  $("functions").replaceChildren(...functions.map(({ name }) => item(name)));
  $("chains").replaceChildren(...chains.map(({ name }) => item(`chains/${name}`)));
}

const isDirty = (file) => file.model && file.model.getAlternativeVersionId() !== file.savedVersion;
const hasUnsaved = () => Boolean(fn && (changedFields().length || fn.testDirty || [...fn.files.values()].some(isDirty)));

async function openFunction(id) {
  if (id === fn?.id) return;
  if (hasUnsaved()) {
    const answer = await ask("Modifiche non salvate", `«${fn.name}» ha modifiche non salvate.`, [
      ["discard", "Scarta"],
      ["save", "Salva"],
    ]);
    if (!answer) return;
    if (answer === "save" && !((await saveAll()) && (!fn.testDirty || (await saveTest())))) return;
  }
  const detail = await api("GET", functionPath("", id));
  for (const file of fn?.files.values() ?? []) file.model?.dispose();
  editor.setModel(null);
  closeDiff();
  fn = { ...detail, id, files: new Map(), path: null, form: {}, testDirty: false, test: "", testFiles: [] };
  for (const file of detail.files) fn.files.set(file.path, { ...file });

  $("empty").hidden = true;
  $("work").hidden = false;
  $("title").textContent = fn.name;
  for (const control of ["publish", "new-file", "delete-file", "test-path-label"]) $(control).hidden = isChain(id);
  if (!(tab in tabs())) tab = "code";
  $("outcome").textContent = "";
  fn.result = { shown: "result", result: [el("p", { class: "muted" }, "Premi Prova per eseguire la bozza.")], log: [], errors: [] };
  renderResult();
  renderHeader();
  renderBusy();
  chooseTest(fn.tests[0]?.name ?? "");
  await refreshForm();
  await openFile(fn.files.has("handler.py") ? "handler.py" : [...fn.files.keys()][0]);
  await showTab(tab);
  for (const button of sidebarButtons()) button.setAttribute("aria-current", String(button.dataset.id === id));
}

function renderHeader() {
  if (isChain(fn.id)) $("active").textContent = "catena: ciò che salvi vale subito";
  else $("active").textContent = fn.active ? `versione in uso: ${fn.active}` : "mai pubblicata";
}

async function newFunction() {
  const name = el("input", { required: true, pattern: NAME, autocomplete: "off", title: "lettere minuscole, cifre e trattini" });
  const template = el(
    "select",
    {},
    el("option", { value: "json" }, "Riceve e restituisce JSON"),
    el("option", { value: "file" }, "Riceve un file"),
    el("option", { value: "site" }, "Chiama un sito"),
  );
  const content = [el("label", {}, "Nome", name), el("label", {}, "Modello", template)];
  if (!(await ask("Nuova funzione", content, [["ok", "Crea"]]))) return;
  await api("POST", "/functions", { name: name.value, template: template.value });
  await loadFunctions();
  tab = "code";
  await openFunction(name.value);
}

async function newChain() {
  const name = el("input", { required: true, pattern: NAME, autocomplete: "off", title: "lettere minuscole, cifre e trattini" });
  if (!(await ask("Nuova catena", el("label", {}, "Nome", name), [["ok", "Crea"]]))) return;
  await api("POST", "/chains", { name: name.value });
  await loadFunctions();
  tab = "code";
  await openFunction(`chains/${name.value}`);
}

/* ---------- tabs ---------- */

function tabs() {
  if (!isChain(fn.id)) return TABS;
  const { code, test, log } = TABS;
  return { code, test, log };
}

async function showTab(key) {
  tab = key;
  history.replaceState(null, "", `#/${fn.id}/${tab}`);
  renderTabs($("tabs"), Object.entries(tabs()).map(([k, label]) => ({ key: k, label })), tab, queued(showTab));
  for (const k of Object.keys(TABS)) $(`tab-${k}`).hidden = k !== tab;
  $("result").hidden = tab !== "code" && tab !== "test";
  if (tab === "settings") await refreshForm();
  if (tab === "log") await loadCalls();
  if (tab === "versions") renderVersions();
}

/* ---------- files ---------- */

function renderFiles() {
  const items = [...fn.files.entries()].sort(([a], [b]) => (a < b ? -1 : 1));
  renderTabs($("files"), items.map(([path, file]) => ({ key: path, label: path, unsaved: isDirty(file) })), fn.path, queued(openFile));
  $("delete-file").disabled = !fn.path;
}

/** Replaces the text of an open file, keeping the undo history. */
function replaceText({ model }, text) {
  model.pushEditOperations([], [{ range: model.getFullModelRange(), text }], () => null);
}

/** Puts the content read from the server into the file, keeping the undo history if it is open. */
function setContent(file, { text, fingerprint }) {
  file.fingerprint = fingerprint;
  if (text === null) {
    file.model?.dispose();
    file.model = null;
    file.editable = false;
    return;
  }
  file.editable = true;
  if (!file.model) {
    const uri = monaco.Uri.from({ scheme: "draft", path: `/${fn.id}/${file.path}` });
    file.model = monaco.editor.createModel(text, undefined, uri);
    file.model.onDidChangeContent(() => {
      renderFiles();
      checkSyntax(file);
    });
    checkSyntax(file);
  } else if (file.model.getValue(undefined, true) !== text) {
    replaceText(file, text);
  }
  file.savedVersion = file.model.getAlternativeVersionId();
}

async function loadFile(path) {
  const owner = fn;
  const file = owner.files.get(path);
  if (file.editable === undefined) {
    const content = await api("GET", functionPath(`/files/${encodePath(path)}`));
    if (owner === fn && file.editable === undefined) setContent(file, content);
  }
  return file;
}

async function openFile(path) {
  if (!path) {
    fn.path = null;
    editor.setModel(null);
    return renderFiles();
  }
  const owner = fn;
  const file = await loadFile(path);
  if (owner !== fn) return;
  if (fn.path) fn.files.get(fn.path) && (fn.files.get(fn.path).view = editor.saveViewState());
  fn.path = path;
  $("editor").hidden = !file.editable;
  $("not-editable").hidden = file.editable;
  editor.setModel(file.model ?? null);
  if (file.view) editor.restoreViewState(file.view);
  renderFiles();
}

function forgetFile(path) {
  fn.files.get(path)?.model?.dispose();
  fn.files.delete(path);
}

/** Brings a file to the state found on disk: null if it is gone. */
async function applyDisk(path, current) {
  if (current) {
    if (!fn.files.has(path)) fn.files.set(path, { path });
    setContent(fn.files.get(path), current);
  } else forgetFile(path);
  if (fn.path === path) await openFile(current ? path : [...fn.files.keys()][0]);
  renderFiles();
}

/** Asks which copy to keep. Resolves to the content to continue from, or null to stop. */
async function resolveConflict(what, current, mine) {
  const text = current
    ? `«${what}» è stato modificato fuori dalla console mentre lo stavi modificando qui.`
    : `«${what}» è stato cancellato fuori dalla console mentre lo stavi modificando qui.`;
  const answer = await ask("Quale copia tenere?", el("p", {}, text), [
    ["disk", current ? "Usa quella su disco" : "Accetta la cancellazione"],
    ["mine", "Tieni la mia"],
  ]);
  if (!answer) return null;
  return { text: answer === "mine" ? mine : (current?.text ?? null), fingerprint: current?.fingerprint ?? null, mine: answer === "mine" };
}

/** Saves one file. False if the user stopped at a conflict. */
async function saveFile(path) {
  const file = fn.files.get(path);
  if (!isDirty(file)) return true;
  for (;;) {
    const text = file.model.getValue(undefined, true);
    const version = file.model.getAlternativeVersionId();
    try {
      const saved = await api("PUT", functionPath(`/files/${encodePath(path)}`), { text, fingerprint: file.fingerprint });
      file.fingerprint = saved.fingerprint;
      file.savedVersion = version;
      renderFiles();
      if (path === "function.yaml") await refreshSettings();
      return true;
    } catch (e) {
      if (e.status !== 409) throw e;
      if (!(await applyConflict(path, e.current, text))) return false;
      if (!fn.files.has(path) || !isDirty(file)) return true;
    }
  }
}

async function applyConflict(path, current, text) {
  const choice = await resolveConflict(path, current, text);
  if (!choice) return false;
  if (choice.mine) fn.files.get(path).fingerprint = choice.fingerprint;
  else {
    await applyDisk(path, current);
    await (path === "function.yaml" ? refreshSettings() : refreshForm());
  }
  return true;
}

/** Saves files and settings. False if something was not saved. */
async function saveAll() {
  for (const [path, file] of [...fn.files]) if (isDirty(file) && !(await saveFile(path))) return false;
  return await saveSettings();
}

async function newFile() {
  const name = el("input", { required: true, autocomplete: "off", placeholder: "per esempio: rules/ordine.yaml" });
  if (!(await ask("Nuovo file", el("label", {}, "Nome, anche con cartelle", name), [["ok", "Crea"]]))) return;
  const path = name.value.trim();
  if (fn.files.has(path)) return openFile(path);
  const saved = await api("PUT", functionPath(`/files/${encodePath(path)}`), { text: "", fingerprint: null });
  const file = { path };
  fn.files.set(path, file);
  setContent(file, saved);
  await openFile(path);
  editor.focus();
}

async function deleteFile() {
  const path = fn.path;
  const file = fn.files.get(path);
  const text = `«${path}» sarà cancellato dalla bozza. Le versioni pubblicate non cambiano.`;
  if (!(await ask("Eliminare il file?", el("p", {}, text), [["ok", "Elimina"]]))) return;
  if (file.fingerprint !== null) await api("DELETE", functionPath(`/files/${encodePath(path)}`), { fingerprint: file.fingerprint });
  await applyDisk(path, null);
  if (path === "function.yaml") await refreshSettings();
}

/** Looks for changes made with other editors: refreshes untouched files, asks about the others. */
async function syncWithDisk() {
  if (!fn || $("app").hidden) return;
  const detail = await api("GET", functionPath());
  const onDisk = new Map(detail.files.map((f) => [f.path, f]));
  Object.assign(fn, { active: detail.active, versions: detail.versions, settings: detail.settings, variables: detail.variables });
  renderHeader();
  for (const [path, found] of onDisk) {
    const file = fn.files.get(path);
    if (!file) fn.files.set(path, { ...found });
    else if (file.editable === undefined) file.fingerprint = found.fingerprint;
    else if (file.fingerprint !== found.fingerprint) {
      const current = await api("GET", functionPath(`/files/${encodePath(path)}`));
      if (isDirty(file)) await applyConflict(path, current, file.model.getValue(undefined, true));
      else setContent(file, current);
    }
  }
  for (const [path, file] of [...fn.files]) {
    if (onDisk.has(path)) continue;
    if (isDirty(file)) {
      if (file.fingerprint !== null) await applyConflict(path, null, file.model.getValue(undefined, true));
    } else forgetFile(path);
  }
  await refreshForm();
  await openFile(fn.files.has(fn.path) ? fn.path : [...fn.files.keys()][0]);
}

const syntaxTimers = new WeakMap();
function checkSyntax(file) {
  if (!file.path.endsWith(".py")) return;
  clearTimeout(syntaxTimers.get(file));
  syntaxTimers.set(
    file,
    setTimeout(async () => {
      const { model } = file;
      if (!model || model.isDisposed()) return;
      const version = model.getVersionId();
      const { error } = await api("POST", "/syntax", { text: model.getValue() }).catch(() => ({ error: null }));
      if (model.isDisposed() || model.getVersionId() !== version) return;
      mark(model, "syntax", error && { line: error.line, column: error.column, message: error.message });
    }, 500),
  );
}

function mark(model, owner, error) {
  if (!error) return monaco.editor.setModelMarkers(model, owner, []);
  const line = Math.min(error.line, model.getLineCount());
  const column = Math.min(error.column ?? model.getLineFirstNonWhitespaceColumn(line) ?? 1, model.getLineMaxColumn(line));
  monaco.editor.setModelMarkers(model, owner, [
    {
      severity: monaco.MarkerSeverity.Error,
      message: error.message,
      startLineNumber: line,
      startColumn: column || 1,
      endLineNumber: line,
      endColumn: model.getLineMaxColumn(line),
    },
  ]);
}

/* ---------- tests ---------- */

const parsePairs = (text) =>
  text.split("\n").filter((l) => l.trim()).map((line) => {
    const at = line.indexOf("=");
    return at < 0 ? [line.trim(), ""] : [line.slice(0, at).trim(), line.slice(at + 1)];
  });
const formatPairs = (pairs) => pairs.map(([k, v]) => `${k}=${v}`).join("\n");

function defaultTest() {
  const methods = isChain(fn.id) ? ["POST"] : fn.settings.values.methods;
  const method = methods.includes("POST") ? "POST" : methods[0];
  const empty = method === "GET";
  return { method, path: "", params: [], type: empty ? "" : "application/json", body: empty ? "" : "{}", fields: [], files: [] };
}

/** Reads a saved test. Tests can be written by hand: params and fields may be objects, the body may be JSON. */
function readTest(text) {
  const test = JSON.parse(text);
  const pairs = (value) => (Array.isArray(value) ? value : Object.entries(value ?? {})).map(([k, v]) => [String(k), String(v)]);
  const files = test.files ?? [];
  if (Array.isArray(test) || !files.every((f) => typeof f.base64 === "string")) throw new TypeError("not a test");
  const body = test.body ?? "";
  return {
    method: String(test.method ?? "GET"),
    path: String(test.path ?? ""),
    params: pairs(test.params),
    type: String(test.type ?? (body === "" ? "" : "application/json")),
    body: typeof body === "string" ? body : JSON.stringify(body, null, 2),
    fields: pairs(test.fields),
    files,
  };
}

function chooseTest(name) {
  const saved = fn.tests.find((t) => t.name === name);
  let test;
  try {
    test = saved ? readTest(saved.text) : defaultTest();
  } catch {
    test = defaultTest();
    toast(`Il test «${name}» non è leggibile`);
  }
  fn.test = saved ? name : "";
  fn.testDirty = false;
  $("test-choice").replaceChildren(
    ...fn.tests.map((t) => el("option", { value: t.name }, t.name)),
    el("option", { value: "" }, fn.tests.length ? "nuovo test" : "senza nome"),
  );
  $("test-choice").value = fn.test;
  $("test-name").value = fn.test;
  const methods = [...new Set([...(isChain(fn.id) ? ["POST"] : METHODS), test.method])];
  $("test-method").replaceChildren(...methods.map((m) => el("option", {}, m)));
  $("test-method").value = test.method;
  $("test-path").value = test.path;
  $("test-params").value = formatPairs(test.params);
  if ([...$("test-type").options].every((o) => o.value !== test.type)) $("test-type").append(el("option", { value: test.type }, test.type));
  $("test-type").value = test.type;
  $("test-body").value = test.type === FORM ? formatPairs(test.fields) : test.body;
  fn.testFiles = test.files;
  $("delete-test").disabled = !saved;
  renderTestBody();
}

function renderTestBody() {
  const type = $("test-type").value;
  $("test-body-label").hidden = !type;
  $("test-body-title").textContent = type === FORM ? "Campi del modulo, uno per riga (nome=valore)" : "Corpo";
  $("test-files-box").hidden = type !== FORM;
  $("test-files").replaceChildren(
    ...fn.testFiles.map((file, i) =>
      el("li", {}, `${file.field}: ${file.name}`,
        el("button", { type: "button", class: "quiet", "aria-label": `Togli ${file.name}`, onclick: () => {
          fn.testFiles = fn.testFiles.filter((_, j) => j !== i);
          fn.testDirty = true;
          renderTestBody();
        } }, "Togli")),
    ),
  );
}

function currentTest() {
  const type = $("test-type").value;
  const test = { method: $("test-method").value, path: $("test-path").value.trim(), params: parsePairs($("test-params").value), type };
  if (type === FORM) return { ...test, fields: parsePairs($("test-body").value), files: fn.testFiles };
  return { ...test, body: type ? $("test-body").value : "" };
}

async function addTestFile() {
  const file = $("test-file").files[0];
  if (!file) return;
  const url = await new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(reader.result);
    reader.onerror = () => reject(new Error(`«${file.name}» non si può leggere`));
    reader.readAsDataURL(file);
  });
  const base64 = url.slice(url.indexOf(",") + 1);
  fn.testFiles = [...fn.testFiles, { field: $("test-file-field").value || "file", name: file.name, type: file.type, base64 }];
  fn.testDirty = true;
  $("test-file").value = "";
  renderTestBody();
}

/** Saves the open test. False if the user stopped. */
async function saveTest() {
  const name = $("test-name").value.trim() || "senza-nome";
  if (name.includes("/")) throw new Error("Il nome di un test non può contenere «/»");
  let fingerprint = fn.tests.find((t) => t.name === name)?.fingerprint ?? null;
  if (fingerprint && name !== fn.test) {
    if (!(await ask("Sostituire il test?", el("p", {}, `Esiste già un test di nome «${name}».`), [["ok", "Sostituisci"]]))) return false;
  }
  let text = JSON.stringify(currentTest(), null, 2);
  for (;;) {
    try {
      const saved = await api("PUT", functionPath(`/tests/${encodeURIComponent(name)}`), { text, fingerprint });
      fn.tests = [...fn.tests.filter((t) => t.name !== name), { name, text, fingerprint: saved.fingerprint }].sort((a, b) => (a.name < b.name ? -1 : 1));
      break;
    } catch (e) {
      if (e.status !== 409) throw e;
      const choice = await resolveConflict(`${name}.json`, e.current, text);
      if (!choice || choice.text === null) return false;
      ({ text, fingerprint } = choice);
    }
  }
  chooseTest(name);
  toast(`Test «${name}» salvato`);
  return true;
}

async function deleteTest() {
  const test = fn.tests.find((t) => t.name === fn.test);
  if (!(await ask("Eliminare il test?", el("p", {}, `Il test «${test.name}» sarà cancellato.`), [["ok", "Elimina"]]))) return;
  await api("DELETE", functionPath(`/tests/${encodeURIComponent(test.name)}`), { fingerprint: test.fingerprint });
  fn.tests = fn.tests.filter((t) => t !== test);
  chooseTest(fn.tests[0]?.name ?? "");
}

/* ---------- run and publish ---------- */

function renderBusy() {
  const work = busy.get(fn.id);
  for (const id of ["save", "run", "publish"]) $(id).disabled = Boolean(work);
  $("run").textContent = work === "run" ? "In corso…" : "Prova";
  $("publish").textContent = work === "publish" ? "In corso…" : "Pubblica";
}

/** Runs or publishes the open function. Meanwhile the user can open another one: messages then name the first. */
async function withBusy(kind, work) {
  const id = fn?.id;
  if (!id || busy.has(id)) return;
  busy.set(id, kind);
  renderBusy();
  try {
    await work(id);
  } catch (e) {
    if (fn.id === id || e.status === 401) throw e;
    toast(`«${nameOf(id)}»: ${errorText(e)}`);
  } finally {
    busy.delete(id);
    renderBusy();
  }
}

function buildRequest(test) {
  if (test.path && !test.path.startsWith("/")) throw new Error("Il percorso del test deve iniziare con «/»");
  if (test.path.split("/").some((p) => p === "." || p === "..")) throw new Error("Il percorso del test non può contenere «..»");
  const query = new URLSearchParams(test.params).toString();
  const url = `/api${functionPath("/run")}${encodePath(test.path)}${query && `?${query}`}`;
  const options = { method: test.method, headers: {}, redirect: "manual" };
  if (test.method === "GET" || test.method === "HEAD" || !test.type) return [url, options];
  if (test.type === FORM) {
    options.body = new FormData();
    for (const [name, value] of test.fields) options.body.append(name, value);
    for (const f of test.files) {
      const bytes = Uint8Array.from(atob(f.base64), (c) => c.charCodeAt(0));
      options.body.append(f.field, new Blob([bytes], { type: f.type }), f.name);
    }
  } else {
    options.headers["Content-Type"] = test.type;
    options.body = test.body;
  }
  return [url, options];
}

const run = () =>
  withBusy("run", async (id) => {
    const request = await inTurn(async () => {
      if (!(await saveAll())) return null;
      const built = buildRequest(currentTest());
      $("outcome").textContent = "In corso…";
      $("outcome").className = "muted";
      for (const file of fn.files.values()) if (file.model) mark(file.model, "run", null);
      if (tab !== "code" && tab !== "test") await showTab("code");
      return built;
    });
    if (!request) return;
    try {
      await showResponse(await fetch(...request), id);
    } catch (e) {
      if (fn.id === id) $("outcome").textContent = "";
      throw e;
    }
  });

async function showResponse(response, id) {
  const redirect = response.type === "opaqueredirect";
  const callId = response.headers.get("x-call-id");
  if (response.status === 401 && !callId) return showLogin(true);
  const type = response.headers.get("content-type") ?? "";
  const blob = await response.blob();
  const call = callId && (await api("GET", `/calls/${callId}`).catch(() => null)); // calls refused before starting are not logged
  let error = null;
  if (!response.ok && type.startsWith("application/json")) {
    const body = await blob.text().then(JSON.parse).catch(() => null);
    if (body?.error?.call && body.error.call === callId) error = body.error; // an engine error, not a response of the function
    else if (!callId) error = body?.error;
  }
  let result;
  if (redirect) result = [el("p", {}, "La funzione risponde con un rinvio a un altro indirizzo, che il browser non lascia leggere qui: provala con curl.")];
  else if (error) result = [el("p", { class: "muted" }, "Nessun risultato: vedi Errori.")];
  else result = await renderBody(blob, type, nameOf(id));

  const ok = response.ok || redirect;
  const outcome = redirect ? "Rinvio" : `${ok ? "OK" : "Errore"} ${response.status}${call ? `, ${call.duration_ms} ms` : ""}`;
  if (fn.id !== id) return toast(`«${nameOf(id)}»: ${outcome}`); // the user has opened another function
  $("outcome").textContent = outcome;
  $("outcome").className = ok ? "" : "error";
  fn.result = {
    shown: error ? "errors" : "result",
    result,
    log: call?.log ? [el("pre", {}, call.log)] : [el("p", { class: "muted" }, "Nessun messaggio.")],
    errors: error ? renderError(error) : [el("p", { class: "muted" }, "Nessun errore.")],
  };
  renderResult();
}

async function renderBody(blob, type, name) {
  const kind = type.split(";")[0].trim();
  if (!blob.size) return [el("p", { class: "muted" }, "Risposta vuota.")];
  if (kind.startsWith("image/") && kind !== "image/svg+xml") return [el("img", { src: URL.createObjectURL(blob), alt: "Immagine restituita dalla funzione" })];
  if (/^text\/|json$|xml$|javascript$/.test(kind) && blob.size < 2_000_000) {
    const charset = /charset=([^;]+)/i.exec(type)?.[1].trim() ?? "utf-8";
    let text = await blob.arrayBuffer().then((b) => new TextDecoder(charset).decode(b)).catch(() => blob.text());
    if (kind.endsWith("json")) {
      try {
        text = JSON.stringify(JSON.parse(text), null, 2);
      } catch { /* shown as it is */ }
    }
    return [el("p", { class: "muted" }, type), el("pre", {}, text)];
  }
  const size = `${blob.size.toLocaleString("it-IT")} byte`;
  return [el("p", {}, `${kind || "contenuto senza tipo"}, ${size}`), el("a", { href: URL.createObjectURL(blob), download: `${name}-risultato` }, "Scarica il risultato")];
}

function renderError(error) {
  const step = error.step ? `Passo ${error.step}, «${error.function}»: ` : "";
  const nodes = [el("pre", { class: "error" }, step + error.message)];
  const [, path, line] = /\(([^()]+), riga (\d+)\)$/.exec(error.message) ?? [];
  const file = fn.files.get(path);
  if (!file) return nodes;
  const show = async (reveal) => {
    const { model } = await loadFile(path);
    if (!model) return;
    mark(model, "run", { line: Number(line), message: error.message });
    if (!reveal) return;
    await showTab("code");
    await openFile(path);
    editor.revealLineInCenter(Number(line));
    editor.setPosition({ lineNumber: Number(line), column: model.getLineFirstNonWhitespaceColumn(Number(line)) || 1 });
    editor.focus();
  };
  queued(() => show(false))();
  return [...nodes, el("p", {}, el("button", { type: "button", onclick: queued(() => show(true)) }, `Vai a ${path}, riga ${line}`))];
}

function renderResult() {
  const { shown } = fn.result;
  renderTabs($("result-tabs"), Object.entries(RESULT_TABS).map(([key, label]) => ({ key, label })), shown, (key) => {
    fn.result.shown = key;
    renderResult();
  });
  $("result-body").replaceChildren(...fn.result[shown]);
}

const publish = () =>
  withBusy("publish", async (id) => {
    if (!(await inTurn(saveAll))) return;
    const { version } = await api("POST", functionPath("/publish", id));
    toast(`«${id}»: pubblicata la versione ${version}, già in uso`);
    if (fn.id === id) await inTurn(refreshVersions);
  });

/* ---------- settings ---------- */

const SETTINGS = ["timeout", "memory", "max_request", "methods"];

/*
 * fn.form holds, for each field, the value on disk when the field was last filled. A field that differs
 * from it was changed by the user; a value on disk that differs from it was changed elsewhere.
 * Libraries need none of this: the field edits the open requirements.txt directly.
 */

function formValues() {
  const methods = [...$("methods").querySelectorAll(":checked")].map((c) => c.value);
  return {
    timeout: $("timeout").value,
    memory: $("memory").value,
    max_request: $("max_request").value,
    methods: methods.sort().join(" "),
    variables: $("variables").value,
  };
}

/** The same values as last read from disk. null: not readable as text. */
function diskValues() {
  const { timeout, memory, max_request, methods } = fn.settings.values;
  return {
    timeout: String(timeout),
    memory: String(memory),
    max_request: String(max_request),
    methods: [...methods].sort().join(" "),
    variables: fn.variables.text?.replace(/\r\n?/g, "\n") ?? null,
  };
}

function changedFields() {
  const now = formValues();
  return Object.keys(now).filter((key) => fn.form[key] !== undefined && now[key] !== fn.form[key]);
}

function showField(key, value) {
  if (key === "variables") $(key).disabled = value === null;
  if (fn.form[key] === (value ?? "") && !changedFields().includes(key)) return;
  fn.form[key] = value ?? "";
  if (key !== "methods") {
    $(key).value = value ?? "";
    return;
  }
  const chosen = value.split(" ").filter(Boolean);
  $("methods").replaceChildren(
    ...[...new Set([...METHODS, ...chosen])].map((m) => el("label", {}, el("input", { type: "checkbox", value: m, checked: chosen.includes(m) }), m)),
  );
}

/** Shows what is on disk, except in the fields changed by the user. */
async function refreshForm() {
  if (isChain(fn.id)) return;
  const requirements = fn.files.has("requirements.txt") ? await loadFile("requirements.txt") : null;
  const text = requirements?.model?.getValue(monaco.editor.EndOfLinePreference.LF) ?? "";
  if ($("requirements").value !== text) $("requirements").value = text;
  $("requirements").disabled = Boolean(requirements && !requirements.model);

  const { error } = fn.settings;
  $("settings-error").textContent = error ? `${error}. Salvando, il file sarà riscritto con i valori qui sotto.` : "";
  const now = formValues();
  const changed = changedFields();
  for (const [key, value] of Object.entries(diskValues())) if (!changed.includes(key) || now[key] === value) showField(key, value);
}

async function refreshSettings() {
  const { settings, variables } = await api("GET", functionPath());
  Object.assign(fn, { settings, variables });
  await refreshForm();
}

function editRequirements() {
  const path = "requirements.txt";
  if (!fn.files.has(path)) {
    fn.files.set(path, { path });
    setContent(fn.files.get(path), { text: "", fingerprint: null });
  }
  const file = fn.files.get(path);
  if (file.model) replaceText(file, $("requirements").value);
}

/** Asks about the fields changed both here and on disk. False if the user stopped. */
async function settle(what, keys) {
  const now = formValues();
  const disk = diskValues();
  const both = changedFields().filter((k) => keys.includes(k) && disk[k] !== fn.form[k] && disk[k] !== now[k]);
  if (!both.length) return true;
  const choice = await resolveConflict(what, {}, "");
  if (!choice) return false;
  for (const key of both) {
    if (choice.mine) fn.form[key] = disk[key];
    else showField(key, disk[key]);
  }
  return true;
}

/** Saves the fields changed by the user. `repair` rewrites an unreadable function.yaml. False if the user stopped. */
async function saveSettings(repair = false) {
  repair &&= Boolean(fn.settings.error);
  if (!repair && !changedFields().length) return true;
  if (!$("settings-form").checkValidity()) {
    await showTab("settings"); // the explanation shows only on a visible field
    $("settings-form").reportValidity();
    return false;
  }

  while (repair || changedFields().some((k) => k !== "variables")) {
    if (fn.settings.error && !repair) throw new Error("function.yaml contiene un errore: correggilo, oppure riscrivilo dalla sezione Impostazioni");
    if (!(await settle("function.yaml", SETTINGS))) return false;
    const now = formValues();
    const keys = SETTINGS.filter((k) => repair || now[k] !== fn.form[k]);
    if (!keys.length) break;
    const values = Object.fromEntries(keys.map((k) => [k, k === "methods" ? now[k].split(" ").filter(Boolean) : Number(now[k])]));
    const fingerprint = fn.files.get("function.yaml")?.fingerprint ?? null;
    let current;
    let conflict = false;
    try {
      current = await api("PUT", functionPath("/settings"), { values, fingerprint });
      for (const key of keys) fn.form[key] = now[key];
    } catch (e) {
      if (e.status !== 409) throw e;
      conflict = true;
      ({ current } = e);
    }
    await applyDisk("function.yaml", current);
    await refreshSettings();
    if (conflict && repair) throw new Error("function.yaml è cambiato nel frattempo: controlla i valori e salva di nuovo");
    repair = false;
  }

  while (changedFields().includes("variables")) {
    if (!(await settle("variables.env", ["variables"]))) return false;
    const text = $("variables").value;
    if (text === fn.form.variables) break;
    try {
      fn.variables = await api("PUT", functionPath("/variables"), { text, fingerprint: fn.variables.fingerprint });
      fn.form.variables = text;
    } catch (e) {
      if (e.status !== 409) throw e;
      fn.variables = e.current ?? { text: "", fingerprint: null };
    }
  }
  return true;
}

/* ---------- log ---------- */

async function loadCalls() {
  const owner = fn;
  const calls = await api("GET", functionPath("/calls"));
  if (owner !== fn) return;
  $("call-log").textContent = "Scegli una chiamata per vederne il log.";
  $("calls").replaceChildren(
    ...calls.map((call) => {
      const show = action(async () => {
        const { log } = await api("GET", `/calls/${call.id}`);
        for (const other of $("calls").children) other.setAttribute("aria-current", String(other === row));
        $("call-log").textContent = log || "Nessun messaggio.";
      });
      const row = el("tr", {},
        el("td", {}, el("button", { onclick: show }, formatDate(call.start))),
        el("td", {}, call.version === "draft" ? "bozza" : call.version),
        el("td", { class: call.status >= 400 ? "error" : "" }, String(call.status)),
        el("td", {}, `${call.duration_ms} ms`),
        el("td", {}, call.error ?? ""),
      );
      return row;
    }),
  );
  if (!calls.length) $("calls").replaceChildren(el("tr", {}, el("td", { colSpan: 5, class: "muted" }, "Ancora nessuna chiamata.")));
}

/* ---------- versions ---------- */

async function refreshVersions() {
  const { active, versions } = await api("GET", functionPath());
  Object.assign(fn, { active, versions });
  renderHeader();
  if (tab === "versions") renderVersions();
}

function renderVersions() {
  $("versions").replaceChildren(
    ...fn.versions.map(({ version, date, active }) =>
      el("tr", {},
        el("td", {}, version, active ? el("strong", {}, " in uso") : ""),
        el("td", {}, formatDate(date)),
        el("td", {}, el("div", { class: "row" },
          el("button", { onclick: queued(() => showDiff(version)) }, "Confronta"),
          active ? "" : el("button", { onclick: queued(() => restore(version)) }, "Ripristina"))),
      ),
    ),
  );
  if (!fn.versions.length) $("versions").replaceChildren(el("tr", {}, el("td", { colSpan: 3, class: "muted" }, "Mai pubblicata.")));
}

async function restore(version) {
  const text = `Le prossime chiamate useranno la versione ${version}. La bozza e le altre versioni non cambiano.`;
  if (!(await ask(`Ripristinare la versione ${version}?`, el("p", {}, text), [["ok", "Ripristina"]]))) return;
  await api("POST", functionPath("/restore"), { version });
  await refreshVersions();
  toast(`Ora è in uso la versione ${version}`);
}

function closeDiff() {
  const old = diffEditor?.getModel();
  diffEditor?.setModel(null);
  old?.original.dispose();
  old?.modified.dispose();
  $("diff-files").hidden = true;
  $("diff-title").textContent = "Scegli «Confronta» per vedere le differenze con la bozza.";
}

async function showDiff(version) {
  if (!(await saveAll())) return;
  const differences = await api("GET", functionPath(`/diff/${version}`));
  closeDiff();
  $("diff-title").textContent = differences.length
    ? `A sinistra la versione ${version}, a destra la bozza:`
    : `La bozza è uguale alla versione ${version}.`;
  if (!differences.length) return;
  diffEditor ??= monaco.editor.createDiffEditor($("diff"), { readOnly: true, automaticLayout: true, minimap: { enabled: false } });
  const states = { added: "aggiunto", removed: "rimosso", changed: "modificato" };
  const choice = $("diff-files");
  choice.replaceChildren(...differences.map((d, i) => el("option", { value: String(i) }, `${d.path} (${states[d.state]})`)));
  choice.hidden = false;
  choice.onchange = () => {
    const { path, before, after, state } = differences[choice.value];
    const old = diffEditor.getModel();
    const language = monaco.languages.getLanguages().find((l) => l.extensions?.some((x) => path.endsWith(x)))?.id;
    const unreadable = "(file non testuale)";
    diffEditor.setModel({
      original: monaco.editor.createModel(before ?? (state === "added" ? "" : unreadable), language),
      modified: monaco.editor.createModel(after ?? (state === "removed" ? "" : unreadable), language),
    });
    old?.original.dispose();
    old?.modified.dispose();
  };
  choice.onchange();
}

/* ---------- startup ---------- */

function loadMonaco() {
  return new Promise((resolve, reject) => {
    if (!window.require) return reject(new Error("L'editor non è installato: vedi «Sviluppo» nel README."));
    window.require.config({ paths: { vs: "/console/monaco/min/vs" } });
    window.require(["vs/editor/editor.main"], (loaded) => resolve(loaded?.editor ? loaded : window.monaco), reject);
  });
}

const save = action(async () => {
  if (!fn || busy.has(fn.id)) return;
  if (await inTurn(saveAll)) toast(isChain(fn.id) ? "Catena salvata" : "Bozza salvata");
});

function connect() {
  $("save").onclick = save;
  $("run").onclick = action(run);
  $("publish").onclick = action(publish);
  $("new-function").onclick = queued(newFunction);
  $("new-chain").onclick = queued(newChain);
  $("new-file").onclick = queued(newFile);
  $("delete-file").onclick = queued(deleteFile);
  $("refresh-log").onclick = queued(loadCalls);
  $("logout").onclick = queued(async () => {
    if (hasUnsaved() && !(await ask("Uscire senza salvare?", el("p", {}, "Le modifiche non salvate andranno perse."), [["ok", "Esci"]]))) return;
    await api("POST", "/logout");
    fn = null;
    location.reload();
  });

  $("test-form").onsubmit = queued(saveTest);
  $("delete-test").onclick = queued(deleteTest);
  $("test-form").oninput = (e) => {
    if (e.target.id !== "test-file" && e.target.id !== "test-file-field") fn.testDirty = true;
  };
  $("test-type").onchange = renderTestBody;
  $("test-file").onchange = queued(addTestFile);
  $("test-choice").onchange = queued(async () => {
    const name = $("test-choice").value;
    if (fn.testDirty && !(await ask("Cambiare test?", el("p", {}, "Le modifiche al test aperto non sono salvate e andranno perse."), [["ok", "Cambia"]]))) {
      $("test-choice").value = fn.test;
      return;
    }
    chooseTest(name);
    if (!name) await showTab("test");
  });

  $("requirements").oninput = editRequirements;
  $("settings-form").onsubmit = queued(async () => {
    const repair = Boolean(fn.settings.error); // the form was showing the warning
    for (const path of ["function.yaml", "requirements.txt"]) if (fn.files.has(path) && !(await saveFile(path))) return;
    if (await saveSettings(repair)) toast("Impostazioni salvate");
  });

  window.addEventListener("focus", queued(syncWithDisk));
  window.addEventListener("beforeunload", (e) => hasUnsaved() && e.preventDefault());
  window.addEventListener(
    "keydown",
    (e) => {
      if (!(e.ctrlKey || e.metaKey) || e.altKey || e.shiftKey || $("app").hidden || $("dialog").open) return;
      const command = { s: save, Enter: action(run) }[e.key];
      if (!command) return;
      e.preventDefault();
      e.stopPropagation();
      command();
    },
    true, // before the editor, which also uses Ctrl+Enter
  );
}

async function boot() {
  const dark = matchMedia("(prefers-color-scheme: dark)");
  try {
    monaco = await loadMonaco();
  } catch (e) {
    console.error(e);
    return toast(e.message ?? "L'editor non si carica");
  }
  const setTheme = () => monaco.editor.setTheme(dark.matches ? "vs-dark" : "vs");
  dark.addEventListener("change", setTheme);
  setTheme();
  editor = monaco.editor.create($("editor"), { model: null, automaticLayout: true, minimap: { enabled: false }, scrollBeyondLastLine: false, fontSize: 13 });
  connect();
  const status = await api("GET", "/status");
  if (status.logged_in) await start();
  else await showLogin(status.configured);
}

action(boot)();
