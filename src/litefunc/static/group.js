/**
 * The page of a group of variables.
 * This module and console.js import each other: use what is imported only inside functions.
 */
import { $, api, ask, askAndSend, canLeavePage, chip, el, icon, itemChip, leaveFor, loadSidebar, nameInput, nameOf, offerToSave, part, project, queued, redraw, renderTabs, resolveConflict, setAddress, showPage, t, toast, variablesChip } from "./console.js";
import { showProject } from "./overview.js";
import { edgeSpaces, hasSecrets, isBlank, readText, rowErrors, writeText } from "./variables.js";

const TABS = { list: "group.list", text: "group.as_text" };
const COMMENTS = ["group.comment", "group.comments"];
const FIELDS = ["name", "value", "description"];

/*
 * The open one. `text` and `fingerprint` are what is on disk. The edits start from `base`: in the list they are in `rows`,
 * in the text they are already part of it, and `rows` is null. `tests` are the saved tests that use it.
 * `uncovered` is true while its text can be shown, even if it has secrets.
 */
let group = null;

const groupPath = (name = group.name) => `/projects/${project}/variables/${name}`;
const current = () => (group.rows ? writeText(group.base, group.rows) : group.base);

export const groupHasUnsaved = () => Boolean(group) && current() !== group.text;
export const canLeaveGroup = async () => !groupHasUnsaved() || (await offerToSave(group.name, saveGroup));

/** Another project is about to be opened, or the page to be left. */
export function closeGroup() {
  group = null;
}

/** Shows what is on disk, in place of what was in the page. The text is null if it cannot be edited. */
function setGroup({ text, fingerprint }) {
  Object.assign(group, { text, fingerprint, uncovered: false });
  $("save-group").disabled = $("group-bar").hidden = text === null;
  $("group-unreadable").hidden = text !== null;
  showContent(text, group.tab);
}

/** Shows a text in one of the tabs. One that cannot be read has no list. */
function showContent(text, tab) {
  const { rows, comments, wrong } = readText(text ?? "");
  const listed = text !== null && !wrong && tab === "list";
  Object.assign(group, { base: text, tab: wrong ? "text" : tab, rows: listed ? rows.map((row, origin) => ({ ...row, origin })) : null });
  $("group-list").hidden = !listed;
  $("group-as-text").hidden = listed || text === null;
  group.uncovered ||= !hasSecrets(text ?? ""); // from now on the user can write a secret in it, and must keep seeing it
  $("group-covered").hidden = group.uncovered;
  $("group-editor").hidden = !group.uncovered;
  $("group-text").value = listed || !group.uncovered ? "" : text; // no secret in the page until the user asks for it
  $("group-wrong").textContent = wrong ? t("variables.line", { line: wrong }) : "";
  showCutValues();
  $("group-rows").replaceChildren();
  if (listed) {
    group.rows.forEach(addRow);
    if (!rows.length) addRow(newRow());
    $("group-comments").textContent = comments ? t(COMMENTS[comments === 1 ? 0 : 1], { count: comments }) : "";
    check();
  }
  renderTabs($("group-tabs"), Object.entries(TABS).map(([key, label]) => ({ key, label: t(label) })), group.tab, queued(chooseTab, false));
}

/** In the text, the values that may end too early. */
function showCutValues() {
  const found = group.rows ? [] : readText(group.base ?? "").rows.filter((row) => row.cut);
  const text = found.length ? t("group.cut", { lines: found.map(({ line, name }) => `${line + 1} (${name})`).join(", ") }) : "";
  if ($("group-cut").textContent !== text) $("group-cut").textContent = text; // or it would be read aloud at every key
}

/** The other tab, with the same edits. A repeated name can be put right in both, the other errors would change meaning. */
function chooseTab(tab) {
  if (tab === group.tab) return;
  const wrong = tab === "text" ? check("group.name_repeated") : null;
  if (wrong) return wrong.focus();
  const line = tab === "list" && readText(group.base).wrong;
  if (line) throw new Error(t("variables.line", { line }));
  group.uncovered = false;
  showContent(current(), tab);
}

/* The rows of the list. `shown` is true while the value of a secret is visible: the others always are. */

const newRow = () => {
  const row = { origin: null, name: "", value: "", description: "", secret: false, shown: true };
  group.rows.push(row);
  return row;
};

const addRow = (row) => $("group-rows").append(rowView(row));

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
    const restore = el("button", { type: "button", class: "restore-row", onclick: change({ deleted: false }, ".delete-row") }, icon("refresh"), t("group.restore"));
    view.className = "removed";
    view.append(el("td", {}, el("s", {}, row.name)), el("td", {}, t("group.will_delete")), el("td", { colSpan: 2 }, el("div", { class: "row" }, el("s", {}, row.description), restore)));
    return view;
  }
  const input = (field, label, props = {}) =>
    el("input", { "data-field": field, "aria-label": label, autocomplete: "off", spellcheck: false, value: row[field], oninput: (e) => (row[field] = e.target.value), onchange: checkAfterClick, ...props });
  const error = (field) => el("p", { class: "error", "data-error": field, hidden: true });
  const reveal = change({ shown: !row.shown }, "[data-field=value]");
  const value =
    row.secret && !row.shown
      ? el("button", { type: "button", class: "hidden-value", "data-field": "value", onclick: reveal }, row.value ? "•".repeat(8) : el("i", {}, t("group.empty")))
      : input("value", t("group.value"));
  const eye = el("button", { type: "button", class: "square reveal", "data-tip": row.shown ? "group.hide" : "group.show", onclick: reveal }, row.shown ? icon("hide") : icon("show"));
  const mark = () => changeRow(row, view, { secret: !row.secret, shown: !row.value }, ".secret-row"); // an empty value stays open, to be written
  const lock = el(
    "button",
    { type: "button", class: "square secret-row", "aria-pressed": String(row.secret), "data-tip": row.secret ? "group.unmark" : "group.mark", onclick: mark },
    row.secret ? icon("lock") : icon("unlock"),
  );
  const remove = () => {
    if (!isBlank(row)) return changeRow(row, view, { deleted: true }, ".restore-row");
    group.rows.splice(group.rows.indexOf(row), 1);
    view.remove();
    $("add-variable").focus();
  };
  view.append(
    el("td", {}, input("name", t("name.label"), { placeholder: t("group.name_hint") }), error("name")),
    el("td", {}, el("span", { class: "value" }, value, ...(row.secret ? [eye] : [])), error("value"), el("p", { class: "muted note", hidden: true }, t("group.edge_spaces"))),
    el("td", {}, input("description", t("group.description"), { placeholder: t("group.description_hint") }), error("description")),
    el("td", {}, el("span", { class: "tools" }, lock, el("button", { type: "button", class: "square delete-row", "data-tip": "group.delete_row", onclick: remove }, icon("delete")))),
  );
  return view;
}

/**
 * On leaving a field, but never at once: this also happens while the list is being drawn again, with the field that goes away.
 * And a message that appears while a button is being pressed would move it, and the click would be lost.
 */
function checkAfterClick() {
  const later = () => setTimeout(() => group?.rows && check());
  if ($("group-page").matches(":active")) window.addEventListener("pointerup", later, { once: true });
  else later();
}

/** Writes in each row what is wrong. Returns the first field to put right, if any; one kind of error can be accepted. */
function check(accepted) {
  let first = null;
  rowErrors(group.rows).forEach((errors, i) => {
    const row = group.rows[i];
    const view = $("group-rows").rows[i];
    if (row.deleted) return;
    for (const name of FIELDS) {
      const [field, note] = [`[data-field=${name}]`, `[data-error=${name}]`].map((selector) => view.querySelector(selector));
      const wrong = errors[name];
      note.id = `group-${name}-${i}`;
      note.hidden = !wrong;
      note.textContent = wrong ? t(wrong, { name: row.name }) : "";
      field.setAttribute("aria-invalid", String(Boolean(wrong)));
      field.setAttribute("aria-describedby", note.id);
      if (wrong && wrong !== accepted) first ??= field;
    }
    view.querySelector(".note").hidden = !edgeSpaces(row.value);
    const named = { name: row.name };
    view.querySelector(".secret-row").setAttribute("aria-label", t("group.secret_value", named));
    view.querySelector(".reveal")?.setAttribute("aria-label", row.shown ? t("group.hide_value", named) : t("group.show_value", named));
    view.querySelector(".delete-row").setAttribute("aria-label", t("group.delete_variable", named));
    view.querySelector(".hidden-value")?.setAttribute("aria-label", `${t("group.show_value", named)}${row.value ? "" : ` (${t("group.empty")})`}`);
  });
  return first;
}

/* ---------- commands ---------- */

/** Opens a group, or reads it again if it is the open one: its edits stay. */
export async function openGroup(name) {
  if (!(await canLeavePage())) return;
  if (name !== group?.name && !(await canLeaveGroup())) return;
  const found = await api("GET", groupPath(name));
  if (name !== group?.name) {
    group = { name, tab: "list" };
    setGroup(found);
  } else if (found.fingerprint !== group.fingerprint && !groupHasUnsaved()) setGroup(found); // the same text stays as it is, with its visible values
  $("group-title").textContent = name;
  group.tests = found.tests;
  showUses("group", found);
  showGroup();
}

/** The deployments and the tests that use a group or a metagroup, in the lists of its page. */
export function showUses(page, { deployments, tests }) {
  const through = (use) => (use.through ? [" ", variablesChip(use.through)] : []);
  redraw(
    $(`${page}-deployments`),
    ...deployments.map((d) => el("li", {}, itemChip(`deployments/${d.name}`, [part("version", d.version)]), d.active ? ` (${t("deployment.active")})` : "", ...through(d))),
  );
  $(`${page}-unused`).hidden = deployments.length > 0;
  redraw($(`${page}-tests`), ...tests.map((test) => el("li", {}, chip(test.id.split("/")[0], nameOf(test.id), [], { href: `#/${project}/${test.id}/test` }), ` · ${test.test}`, ...through(test))));
  $(`${page}-untested`).hidden = tests.length > 0;
}

function showGroup() {
  setAddress(`/${project}/variables/${group.name}`);
  showPage("group-page", `variables/${group.name}`);
}

const throughText = ({ name, through }) => (through ? t("group.through", { name, metagroup: through }) : name);

/** Before changing what active deployments use, also through `metagroups`. Only names, never values. */
export async function confirmChanges(name, { deployments, required, metagroups = [], ...names }, inService = "group.in_service") {
  const labels = { added: t("group.added"), changed: t("group.changed"), removed: t("group.removed") };
  const lines = (found) => Object.entries(labels).filter(([kind]) => found[kind].length).map(([kind, label]) => el("li", {}, `${label}: ${found[kind].join(", ")}`));
  const changes = lines(names);
  if (!deployments.length || !changes.length) return true;
  const stuck = required.some(({ strict }) => strict);
  const needed = ({ strict, names, ...where }) => t(strict ? "group.strict" : "group.needed", { ...where, names: names.join(", ") });
  const reasons = required.length ? [el("div", { class: "warnings", role: "note" }, el("ul", {}, ...required.map((lost) => el("li", {}, needed(lost)))))] : [];
  if (stuck) return Boolean(await ask(t("group.not_saved", { name }), reasons, [])); // only Cancel
  const inside = metagroups.flatMap((metagroup) => {
    const covered = Object.entries(metagroup.covered).map(([variable, by]) => el("li", {}, t("group.covered_by", { variable, group: by })));
    const found = [...lines(metagroup), ...covered];
    return [el("p", {}, t(found.length ? "group.in_metagroup" : "group.same_in_metagroup", { name: metagroup.name })), ...(found.length ? [el("ul", {}, ...found)] : [])];
  });
  const content = [
    el("p", {}, t(inService, { deployments: deployments.map(throughText).join(", ") })),
    el("ul", {}, ...changes),
    ...inside,
    ...reasons,
    el("p", {}, t("group.from_now")),
  ];
  return Boolean(await ask(t("group.save_title", { name }), content, [["ok", t("action.save"), icon("save")]]));
}

/** Saves the open group. False if the user stopped, or has something to put right first. */
async function saveGroup() {
  const wrong = group.rows && check();
  if (wrong) {
    showGroup(); // it can be behind another page
    wrong.focus();
    return false;
  }
  while (groupHasUnsaved()) {
    const text = current();
    if (!(await confirmChanges(group.name, await api("POST", `${groupPath()}/changes`, { text })))) return false;
    try {
      const saved = await api("PUT", groupPath(), { text, fingerprint: group.fingerprint });
      Object.assign(group, { text, fingerprint: saved.fingerprint });
      break;
    } catch (e) {
      if (e.status !== 409) throw e;
      const choice = await resolveConflict(group.name, e.current, text);
      if (!choice) return false;
      if (choice.mine) group.fingerprint = choice.fingerprint;
      else setGroup(e.current);
    }
  }
  if (!groupHasUnsaved()) showSaved(); // otherwise something was written while saving
  toast(t("group.saved", { name: group.name }));
  return true;
}

/** Draws again what has been saved. The focus goes back to its row and field, and to its place: one can save while writing. */
function showSaved() {
  const { activeElement } = document;
  const { selectionStart, selectionEnd } = activeElement;
  const index = activeElement.closest("#group-rows tr")?.sectionRowIndex;
  const row = group.rows?.[index];
  const before = group.rows?.slice(0, index).filter((r) => !r.deleted && !isBlank(r)).length;
  showContent(group.text, group.tab);
  if (!row || row.deleted) return;
  if (isBlank(row) && !isBlank(group.rows.at(-1))) {
    addRow(newRow());
    check();
  }
  const i = isBlank(row) ? group.rows.length - 1 : before;
  const field = `[data-field=${activeElement.dataset.field ?? "name"}]`;
  const writing = activeElement.matches("input");
  changeRow(group.rows[i], $("group-rows").rows[i], { shown: writing && field === "[data-field=value]" }, field);
  if (writing) document.activeElement.setSelectionRange(selectionStart, selectionEnd);
}

async function newGroup() {
  const name = nameInput();
  const content = [el("p", {}, t("new_group.text")), el("label", {}, t("name.label"), name)];
  const send = () => api("POST", `/projects/${project}/variables`, { name: name.value });
  if (!(await askAndSend(t("new_group.title"), content, [t("action.create"), icon("add")], name, send))) return;
  await loadSidebar();
  await openGroup(name.value);
  $("group-rows").querySelector("input")?.focus();
}

/** `tests` are those that will stop without it. */
export async function askToDeleteGroup(title, text, tests) {
  const content = [el("p", {}, text)];
  if (tests.length) content.push(el("p", {}, t("group.delete_tests")), el("ul", {}, ...tests.map(({ id, test }) => el("li", {}, `${nameOf(id)} · ${test}`))));
  return Boolean(await ask(title, content, [["ok", t("action.delete"), icon("delete")]]));
}

async function deleteGroup() {
  if (!(await askToDeleteGroup(t("group.delete_title", { name: group.name }), t("group.delete_text"), group.tests))) return;
  await api("DELETE", groupPath());
  group = null;
  await loadSidebar();
  await leaveFor(`/${project}`);
  await showProject();
}

export function connectGroupPage() {
  for (const [id, work] of Object.entries({ "new-group": newGroup, "save-group": saveGroup, "delete-group": deleteGroup })) $(id).onclick = queued(() => work(), false);
  $("add-variable").onclick = () => {
    addRow(newRow());
    check();
    $("group-rows").lastElementChild.querySelector("input").focus();
  };
  $("group-rows").addEventListener("paste", (e) => {
    if (/[\r\n]/.test(e.clipboardData.getData("text").trim())) toast(t("group.pasted")); // the field joins the lines without saying so
  });
  $("show-text").onclick = () => {
    group.uncovered = true;
    showContent(group.base, group.tab);
    $("group-text").focus();
  };
  $("group-text").oninput = () => {
    const windows = /^[^\n]*\r\n/.test(group.text); // a text field gives back only \n
    group.base = windows ? $("group-text").value.replace(/\n/g, "\r\n") : $("group-text").value;
    $("group-wrong").textContent = "";
    showCutValues();
  };
}
