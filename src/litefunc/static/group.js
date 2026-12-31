/**
 * The page of a group: variables one after the other, where the last one wins.
 * This module and console.js import each other: use what is imported only inside functions.
 */
import { $, api, askAndSend, canLeavePage, editForm, el, icon, leaveFor, loadSidebar, nameInput, project, queued, redraw, resolveConflict, setAddress, showPage, t, toast, variables, variablesChip } from "./console.js";
import { showProject } from "./overview.js";
import { askToDeleteVariables, confirmChanges, showUses } from "./variables-page.js";
import { combine, readText } from "./variables.js";

/*
 * The open one, of the project `of`. `saved` are the names on disk, `order` those in the page, `texts` what each one holds,
 * or null if the console cannot read it. `uncovered` is true while the sensitive values are visible.
 */
let group = null;

const path = () => `/projects/${project}/groups/${group.name}`;
/** Only the first click of a double one: at the second there is already another name in its place. */
const once = (work) => (e) => e.detail > 1 || work();
const hasChanged = () => group.order.join() !== group.saved.join();

/** Opens a group, or reads it again if it is the open one. */
export async function openGroup(name) {
  if (!(await canLeavePage())) return;
  const found = await api("GET", `/projects/${project}/groups/${name}`);
  const same = group?.name === name && group.of === project;
  group = { name, of: project, saved: found.variables, order: [...found.variables], texts: found.texts, fingerprint: found.fingerprint, tests: found.tests, uncovered: same && group.uncovered };
  $("group-title").textContent = name;
  $("group-error").textContent = found.error ?? "";
  showUses("group", found);
  setAddress(`/${project}/variables/${name}`);
  showPage("group-page", `variables/${name}`);
  draw();
}

function draw() {
  redraw($("group-order"), ...group.order.map(memberRow));
  const others = variables.filter((name) => !group.order.includes(name));
  $("group-more").hidden = !others.length;
  redraw($("group-choice"), ...others.map((name) => el("option", {}, name)));
  drawResult();
  editForm(hasChanged() ? { name: group.name, save: saveGroup, discard: () => change(group.saved) } : null);
}

function change(order) {
  group.order = [...order];
  draw();
}

/** Why some variables cannot be shown, if so. */
function problemOf(name) {
  const text = group.texts[name];
  if (text === null || text === undefined) return t("group.unread");
  const { wrong } = readText(text);
  return wrong && t("variables.line", { line: wrong });
}

function memberRow(name, i) {
  const problem = problemOf(name);
  const button = (look, image, tip, label, onclick, disabled = false) => el("button", { type: "button", class: `square ${look}`, "data-tip": tip, "aria-label": t(label, { name }), disabled, onclick }, icon(image));
  return el(
    "li",
    {},
    el("span", { class: "who" }, variablesChip(name), ...(problem ? [el("span", { class: "error" }, problem)] : [])),
    button("up", "newer", "group.up", "group.up_name", () => move(i, -1), i === 0),
    button("down", "newer", "group.down", "group.down_name", () => move(i, 1), i === group.order.length - 1),
    button("remove", "delete", "group.remove", "group.remove_name", once(() => remove(i))),
  );
}

/** The focus follows the row: at the end of the list the same button is off, and goes to the opposite one. */
function move(i, step) {
  const order = [...group.order];
  [order[i], order[i + step]] = [order[i + step], order[i]];
  change(order);
  const row = $("group-order").children[i + step];
  const [same, opposite] = (step < 0 ? [".up", ".down"] : [".down", ".up"]).map((look) => row.querySelector(look));
  (same.disabled ? opposite : same).focus();
}

function remove(i) {
  change(group.order.filter((_, j) => j !== i));
  const row = $("group-order").children[Math.min(i, group.order.length - 1)];
  (row?.querySelector(".remove") ?? $("group-choice")).focus();
}

async function add() {
  const name = $("group-choice").value;
  if (!name) return; // pressed again while the last one was being read
  if (!Object.hasOwn(group.texts, name)) group.texts[name] = (await api("GET", `/projects/${project}/variables/${name}`)).text;
  change([...group.order, name]);
  ($("group-more").hidden ? $("group-order").lastElementChild.querySelector(".remove") : $("group-choice")).focus();
}

/** What the functions receive, and where each value comes from. */
function drawResult() {
  const readable = !group.order.some(problemOf);
  const result = readable ? combine(group.order, group.texts) : [];
  $("group-unknown").hidden = readable;
  $("group-result").hidden = !result.length;
  $("show-values").hidden = !result.some(({ secret, covered }) => secret || covered.some((c) => c.secret));
  redraw($("show-values"), icon(group.uncovered ? "hide" : "show"), t(group.uncovered ? "group.hide_values" : "group.show_values"));
  const shown = ({ value, secret }) => (!value ? el("i", { class: "muted" }, t("variables.empty")) : secret && !group.uncovered ? "•".repeat(8) : value);
  redraw(
    $("group-rows"),
    ...result.map((variable) =>
      el(
        "tr",
        {},
        el("td", {}, el("code", {}, variable.name)),
        el("td", {}, el("code", {}, shown(variable))),
        el("td", { "data-head": t("group.from") }, variablesChip(variable.from)),
        el("td", { "data-head": t("group.covers") }, ...variable.covered.map((other) => el("div", {}, variablesChip(other.from), " ", el("s", {}, shown(other))))),
      ),
    ),
  );
}

/** Saves the names and their order. False if the user stopped. */
async function saveGroup() {
  while (hasChanged()) {
    const names = [...group.order];
    if (!(await confirmChanges(group.name, await api("POST", `${path()}/changes`, { variables: names }), "group.in_service"))) return false;
    try {
      const { fingerprint } = await api("PUT", path(), { variables: names, fingerprint: group.fingerprint });
      Object.assign(group, { saved: names, fingerprint });
      $("group-error").textContent = "";
    } catch (e) {
      if (e.status !== 409) throw e;
      const choice = await resolveConflict(group.name, e.current, null);
      if (!choice) return false;
      if (choice.mine) group.fingerprint = choice.fingerprint;
      else {
        change(group.saved); // nothing to lose any more
        await openGroup(group.name);
        return true;
      }
    }
  }
  draw();
  toast(t("variables.saved", { name: group.name }));
  return true;
}

async function newGroup() {
  const name = nameInput();
  const first = el("select", {}, ...variables.map((each) => el("option", {}, each)));
  const content = [el("p", {}, t("group.text")), el("label", {}, t("name.label"), name), el("label", {}, t("group.first"), first)];
  const send = () => api("POST", `/projects/${project}/groups`, { name: name.value, variables: [first.value] });
  if (!(await askAndSend(t("new_group.title"), content, [t("action.create"), icon("add")], name, send))) return;
  await loadSidebar();
  await openGroup(name.value);
}

async function deleteGroup() {
  if (!(await askToDeleteVariables(t("group.delete_title", { name: group.name }), t("group.delete_text"), group.tests))) return;
  await api("DELETE", path());
  editForm(null);
  group = null;
  await loadSidebar();
  await leaveFor(`/${project}`);
  await showProject();
}

export function connectGroupPage() {
  for (const [id, work] of Object.entries({ "new-group": newGroup, "save-group": saveGroup, "delete-group": deleteGroup })) $(id).onclick = queued(() => work(), false);
  $("add-to-group").onclick = once(queued(add, false));
  $("show-values").onclick = () => {
    group.uncovered = !group.uncovered;
    drawResult();
  };
}
