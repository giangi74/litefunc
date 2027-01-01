/**
 * The page of some variables: those of an environment, with one name for all of them.
 * This module and console.js import each other: use what is imported only inside functions.
 */
import { $, api, ask, askAndSend, canLeavePage, chip, el, icon, itemChip, leaveFor, loadSidebar, nameInput, nameOf, offerToSave, part, project, queued, redraw, renderTabs, resolveConflict, setAddress, showPage, t, toast, variablesChip, versionPart } from "./console.js";
import { showProject } from "./overview.js";
import { edgeSpaces, hasSecrets, isBlank, readText, rowErrors, writeText } from "./variables.js";

const TABS = { list: "variables.list", text: "variables.as_text" };
const COMMENTS = ["variables.comment", "variables.comments"];
const FIELDS = ["name", "value", "description"];

/*
 * The open one. `text` and `fingerprint` are what is on disk. The edits start from `base`: in the list they are in `rows`,
 * in the text they are already part of it, and `rows` is null. `tests` are the saved tests that use them.
 * `uncovered` is true while the text can be shown, even if it has secrets.
 */
let variables = null;

const variablesPath = (name = variables.name) => `/projects/${project}/variables/${name}`;
const current = () => (variables.rows ? writeText(variables.base, variables.rows) : variables.base);

export const variablesHaveUnsaved = () => Boolean(variables) && current() !== variables.text;
export const canLeaveVariables = async () => !variablesHaveUnsaved() || (await offerToSave(variables.name, saveVariables));

/** Another project is about to be opened, or the page to be left. */
export function closeVariables() {
  variables = null;
}

/** Shows what is on disk, in place of what was in the page. The text is null if it cannot be edited. */
function setVariables({ text, fingerprint }) {
  Object.assign(variables, { text, fingerprint, uncovered: false });
  $("save-variables").disabled = $("variables-bar").hidden = text === null;
  $("variables-unreadable").hidden = text !== null;
  showContent(text, variables.tab);
}

/** Shows a text in one of the tabs. One that cannot be read has no list. */
function showContent(text, tab) {
  const { rows, comments, wrong } = readText(text ?? "");
  const listed = text !== null && !wrong && tab === "list";
  Object.assign(variables, { base: text, tab: wrong ? "text" : tab, rows: listed ? rows.map((row, origin) => ({ ...row, origin })) : null });
  $("variables-list").hidden = !listed;
  $("variables-as-text").hidden = listed || text === null;
  variables.uncovered ||= !hasSecrets(text ?? ""); // from now on the user can write a secret in it, and must keep seeing it
  $("variables-covered").hidden = variables.uncovered;
  $("variables-editor").hidden = !variables.uncovered;
  $("variables-text").value = listed || !variables.uncovered ? "" : text; // no secret in the page until the user asks for it
  $("variables-wrong").textContent = wrong ? t("variables.line", { line: wrong }) : "";
  showCutValues();
  $("variables-rows").replaceChildren();
  if (listed) {
    variables.rows.forEach(addRow);
    if (!rows.length) addRow(newRow());
    $("variables-comments").textContent = comments ? t(COMMENTS[comments === 1 ? 0 : 1], { count: comments }) : "";
    check();
  }
  renderTabs($("variables-tabs"), Object.entries(TABS).map(([key, label]) => ({ key, label: t(label) })), variables.tab, queued(chooseTab, false));
}

/** In the text, the values that may end too early. */
function showCutValues() {
  const found = variables.rows ? [] : readText(variables.base ?? "").rows.filter((row) => row.cut);
  const text = found.length ? t("variables.cut", { lines: found.map(({ line, name }) => `${line + 1} (${name})`).join(", ") }) : "";
  if ($("variables-cut").textContent !== text) $("variables-cut").textContent = text; // or it would be read aloud at every key
}

/** The other tab, with the same edits. A repeated name can be put right in both, the other errors would change meaning. */
function chooseTab(tab) {
  if (tab === variables.tab) return;
  const wrong = tab === "text" ? check("variables.name_repeated") : null;
  if (wrong) return wrong.focus();
  const line = tab === "list" && readText(variables.base).wrong;
  if (line) throw new Error(t("variables.line", { line }));
  variables.uncovered = false;
  showContent(current(), tab);
}

/* The rows of the list. `shown` is true while the value of a secret is visible: the others always are. */

const newRow = () => {
  const row = { origin: null, name: "", value: "", description: "", secret: false, shown: true };
  variables.rows.push(row);
  return row;
};

const addRow = (row) => $("variables-rows").append(rowView(row));

/** Shows a row again after a change that is not in its fields, with the focus on one of its parts. */
function changeRow(row, view, change, focused) {
  const next = rowView(Object.assign(row, change));
  view.replaceWith(next);
  check();
  next.querySelector(focused).focus();
}

function rowView(row) {
  const view = el("tr");
  const change = (values, focused) => () => changeRow(row, view, values, focused);
  if (row.deleted) {
    const restore = el("button", { type: "button", class: "restore-row", onclick: change({ deleted: false }, ".delete-row") }, icon("refresh"), t("variables.restore"));
    view.className = "removed";
    view.append(el("td", {}, el("s", {}, row.name)), el("td", {}, t("variables.will_delete")), el("td", { colSpan: 2 }, el("div", { class: "row" }, el("s", {}, row.description), restore)));
    return view;
  }
  const input = (field, label, props = {}) =>
    el("input", { "data-field": field, "aria-label": label, autocomplete: "off", spellcheck: false, value: row[field], oninput: (e) => (row[field] = e.target.value), onchange: checkAfterClick, ...props });
  const error = (field) => el("p", { class: "error", "data-error": field, hidden: true });
  const reveal = change({ shown: !row.shown }, "[data-field=value]");
  const value =
    row.secret && !row.shown
      ? el("button", { type: "button", class: "hidden-value", "data-field": "value", onclick: reveal }, row.value ? "•".repeat(8) : el("i", {}, t("variables.empty")))
      : input("value", t("variables.value"));
  const eye = el("button", { type: "button", class: "square reveal", "data-tip": row.shown ? "variables.hide" : "variables.show", onclick: reveal }, row.shown ? icon("hide") : icon("show"));
  const mark = () => changeRow(row, view, { secret: !row.secret, shown: !row.value }, ".secret-row"); // an empty value stays open, to be written
  const lock = el(
    "button",
    { type: "button", class: "square secret-row", "aria-pressed": String(row.secret), "data-tip": row.secret ? "variables.unmark" : "variables.mark", onclick: mark },
    row.secret ? icon("lock") : icon("unlock"),
  );
  const remove = () => {
    if (!isBlank(row)) return changeRow(row, view, { deleted: true }, ".restore-row");
    variables.rows.splice(variables.rows.indexOf(row), 1);
    view.remove();
    $("add-variable").focus();
  };
  view.append(
    el("td", {}, input("name", t("name.label"), { placeholder: t("variables.name_hint") }), error("name")),
    el("td", {}, el("span", { class: "value" }, value, ...(row.secret ? [eye] : [])), error("value"), el("p", { class: "muted note", hidden: true }, t("variables.edge_spaces"))),
    el("td", {}, input("description", t("variables.description"), { placeholder: t("variables.description_hint") }), error("description")),
    el("td", {}, el("span", { class: "tools" }, lock, el("button", { type: "button", class: "square delete-row", "data-tip": "variables.delete_row", onclick: remove }, icon("delete")))),
  );
  return view;
}

/**
 * On leaving a field, but never at once: this also happens while the list is being drawn again, with the field that goes away.
 * And a message that appears while a button is being pressed would move it, and the click would be lost.
 */
function checkAfterClick() {
  const later = () => setTimeout(() => variables?.rows && check());
  if ($("variables-page").matches(":active")) window.addEventListener("pointerup", later, { once: true });
  else later();
}

/** Writes in each row what is wrong. Returns the first field to put right, if any; one kind of error can be accepted. */
function check(accepted) {
  let first = null;
  rowErrors(variables.rows).forEach((errors, i) => {
    const row = variables.rows[i];
    const view = $("variables-rows").rows[i];
    if (row.deleted) return;
    for (const name of FIELDS) {
      const [field, note] = [`[data-field=${name}]`, `[data-error=${name}]`].map((selector) => view.querySelector(selector));
      const wrong = errors[name];
      note.id = `variables-${name}-${i}`;
      note.hidden = !wrong;
      note.textContent = wrong ? t(wrong, { name: row.name }) : "";
      field.setAttribute("aria-invalid", String(Boolean(wrong)));
      field.setAttribute("aria-describedby", note.id);
      if (wrong && wrong !== accepted) first ??= field;
    }
    view.querySelector(".note").hidden = !edgeSpaces(row.value);
    const named = { name: row.name };
    view.querySelector(".secret-row").setAttribute("aria-label", t("variables.secret_value", named));
    view.querySelector(".reveal")?.setAttribute("aria-label", row.shown ? t("variables.hide_value", named) : t("variables.show_value", named));
    view.querySelector(".delete-row").setAttribute("aria-label", t("variables.delete_variable", named));
    view.querySelector(".hidden-value")?.setAttribute("aria-label", `${t("variables.show_value", named)}${row.value ? "" : ` (${t("variables.empty")})`}`);
  });
  return first;
}

/* ---------- commands ---------- */

/** Opens some variables, or reads them again if they are the open ones: the edits stay. */
export async function openVariables(name) {
  if (!(await canLeavePage())) return;
  if (name !== variables?.name && !(await canLeaveVariables())) return;
  const found = await api("GET", variablesPath(name));
  if (name !== variables?.name) {
    variables = { name, tab: "list" };
    setVariables(found);
  } else if (found.fingerprint !== variables.fingerprint && !variablesHaveUnsaved()) setVariables(found); // the same text stays as it is, with its visible values
  $("variables-title").textContent = name;
  variables.tests = found.tests;
  showUses("variables", found);
  showVariables();
}

/** The deployments and the tests that use some variables or a group, in the lists of the page. */
export function showUses(page, { deployments, tests }) {
  const through = (use) => (use.through ? [" ", variablesChip(use.through)] : []);
  redraw(
    $(`${page}-deployments`),
    ...deployments.map((d) => el("li", {}, itemChip(`deployments/${d.name}`, [versionPart(d.version)]), d.active ? ` (${t("deployment.active")})` : "", ...through(d))),
  );
  $(`${page}-unused`).hidden = deployments.length > 0;
  redraw($(`${page}-tests`), ...tests.map((test) => el("li", {}, chip(test.id.split("/")[0], nameOf(test.id), [], { href: `#/${project}/${test.id}/test` }), ` · ${test.test}`, ...through(test))));
  $(`${page}-untested`).hidden = tests.length > 0;
}

function showVariables() {
  setAddress(`/${project}/variables/${variables.name}`);
  showPage("variables-page", `variables/${variables.name}`);
}

const throughText = ({ name, through }) => (through ? t("variables.through", { name, group: through }) : name);

/** Before changing what active deployments use, also through `groups`. Only names, never values. */
export async function confirmChanges(name, { deployments, required, groups = [], ...names }, inService = "variables.in_service") {
  const labels = { added: t("variables.added"), changed: t("variables.changed"), removed: t("variables.removed") };
  const lines = (found) => Object.entries(labels).filter(([kind]) => found[kind].length).map(([kind, label]) => el("li", {}, `${label}: ${found[kind].join(", ")}`));
  const changes = lines(names);
  if (!deployments.length || !changes.length) return true;
  const stuck = required.some(({ strict }) => strict);
  const needed = ({ strict, names, ...where }) => t(strict ? "variables.strict" : "variables.needed", { ...where, names: names.join(", ") });
  const reasons = required.length ? [el("div", { class: "warnings", role: "note" }, el("ul", {}, ...required.map((lost) => el("li", {}, needed(lost)))))] : [];
  if (stuck) return Boolean(await ask(t("variables.not_saved", { name }), reasons, [])); // only Cancel
  const inside = groups.flatMap((group) => {
    const covered = Object.entries(group.covered).map(([variable, by]) => el("li", {}, t("variables.covered_by", { variable, by })));
    const found = [...lines(group), ...covered];
    return [el("p", {}, t(found.length ? "variables.in_group" : "variables.same_in_group", { name: group.name })), ...(found.length ? [el("ul", {}, ...found)] : [])];
  });
  const content = [
    el("p", {}, t(inService, { deployments: deployments.map(throughText).join(", ") })),
    el("ul", {}, ...changes),
    ...inside,
    ...reasons,
    el("p", {}, t("variables.from_now")),
  ];
  return Boolean(await ask(t("variables.save_title", { name }), content, [["ok", t("action.save"), icon("save")]]));
}

/** Saves the open variables. False if the user stopped, or has something to put right first. */
async function saveVariables() {
  const wrong = variables.rows && check();
  if (wrong) {
    showVariables(); // it can be behind another page
    wrong.focus();
    return false;
  }
  while (variablesHaveUnsaved()) {
    const text = current();
    if (!(await confirmChanges(variables.name, await api("POST", `${variablesPath()}/changes`, { text })))) return false;
    try {
      const saved = await api("PUT", variablesPath(), { text, fingerprint: variables.fingerprint });
      Object.assign(variables, { text, fingerprint: saved.fingerprint });
      break;
    } catch (e) {
      if (e.status !== 409) throw e;
      const choice = await resolveConflict(variables.name, e.current, text);
      if (!choice) return false;
      if (choice.mine) variables.fingerprint = choice.fingerprint;
      else setVariables(e.current);
    }
  }
  if (!variablesHaveUnsaved()) showSaved(); // otherwise something was written while saving
  toast(t("variables.saved", { name: variables.name }));
  return true;
}

/** Draws again what has been saved. The focus goes back to its row and field, and to its place: one can save while writing. */
function showSaved() {
  const { activeElement } = document;
  const { selectionStart, selectionEnd } = activeElement;
  const index = activeElement.closest("#variables-rows tr")?.sectionRowIndex;
  const row = variables.rows?.[index];
  const before = variables.rows?.slice(0, index).filter((r) => !r.deleted && !isBlank(r)).length;
  showContent(variables.text, variables.tab);
  if (!row || row.deleted) return;
  if (isBlank(row) && !isBlank(variables.rows.at(-1))) {
    addRow(newRow());
    check();
  }
  const i = isBlank(row) ? variables.rows.length - 1 : before;
  const field = `[data-field=${activeElement.dataset.field ?? "name"}]`;
  const writing = activeElement.matches("input");
  changeRow(variables.rows[i], $("variables-rows").rows[i], { shown: writing && field === "[data-field=value]" }, field);
  if (writing) document.activeElement.setSelectionRange(selectionStart, selectionEnd);
}

async function newVariables() {
  const name = nameInput();
  const content = [el("p", {}, t("new_variables.text")), el("label", {}, t("name.label"), name)];
  const send = () => api("POST", `/projects/${project}/variables`, { name: name.value });
  if (!(await askAndSend(t("new_variables.title"), content, [t("action.create"), icon("add")], name, send))) return;
  await loadSidebar();
  await openVariables(name.value);
  $("variables-rows").querySelector("input")?.focus();
}

/** `tests` are those that will stop without them. */
export async function askToDeleteVariables(title, text, tests) {
  const content = [el("p", {}, text)];
  if (tests.length) content.push(el("p", {}, t("variables.delete_tests")), el("ul", {}, ...tests.map(({ id, test }) => el("li", {}, `${nameOf(id)} · ${test}`))));
  return Boolean(await ask(title, content, [["ok", t("action.delete"), icon("delete")]]));
}

async function deleteVariables() {
  if (!(await askToDeleteVariables(t("variables.delete_title", { name: variables.name }), t("variables.delete_text"), variables.tests))) return;
  await api("DELETE", variablesPath());
  variables = null;
  await loadSidebar();
  await leaveFor(`/${project}`);
  await showProject();
}

export function connectVariablesPage() {
  for (const [id, work] of Object.entries({ "new-variables": newVariables, "save-variables": saveVariables, "delete-variables": deleteVariables })) $(id).onclick = queued(() => work(), false);
  $("add-variable").onclick = () => {
    addRow(newRow());
    check();
    $("variables-rows").lastElementChild.querySelector("input").focus();
  };
  $("variables-rows").addEventListener("paste", (e) => {
    if (/[\r\n]/.test(e.clipboardData.getData("text").trim())) toast(t("variables.pasted"), "note"); // the field joins the lines without saying so
  });
  $("show-text").onclick = () => {
    variables.uncovered = true;
    showContent(variables.base, variables.tab);
    $("variables-text").focus();
  };
  $("variables-text").oninput = () => {
    const windows = /^[^\n]*\r\n/.test(variables.text); // a text field gives back only \n
    variables.base = windows ? $("variables-text").value.replace(/\n/g, "\r\n") : $("variables-text").value;
    $("variables-wrong").textContent = "";
    showCutValues();
  };
}
