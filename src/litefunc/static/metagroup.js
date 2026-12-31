/**
 * The page of a metagroup: groups of variables one after the other, where the last one wins.
 * This module and console.js import each other: use what is imported only inside functions.
 */
import { $, api, askAndSend, canLeavePage, editForm, el, groups, icon, leaveFor, loadSidebar, nameInput, project, queued, redraw, resolveConflict, setAddress, showPage, t, toast, variablesChip } from "./console.js";
import { askToDeleteGroup, confirmChanges, showUses } from "./group.js";
import { showProject } from "./overview.js";
import { combine, readText } from "./variables.js";

/*
 * The open one, of the project `of`. `saved` are its groups on disk, `order` those in the page, `texts` what each one holds,
 * or null if the console cannot read it. `uncovered` is true while the sensitive values are visible.
 */
let meta = null;

const path = () => `/projects/${project}/metagroups/${meta.name}`;
/** Only the first click of a double one: at the second there is already another group in its place. */
const once = (work) => (e) => e.detail > 1 || work();
const hasChanged = () => meta.order.join() !== meta.saved.join();

/** Opens a metagroup, or reads it again if it is the open one. */
export async function openMetagroup(name) {
  if (!(await canLeavePage())) return;
  const found = await api("GET", `/projects/${project}/metagroups/${name}`);
  const same = meta?.name === name && meta.of === project;
  meta = { name, of: project, saved: found.groups, order: [...found.groups], texts: found.texts, fingerprint: found.fingerprint, tests: found.tests, uncovered: same && meta.uncovered };
  $("metagroup-title").textContent = name;
  $("metagroup-error").textContent = found.error ?? "";
  showUses("metagroup", found);
  setAddress(`/${project}/variables/${name}`);
  showPage("metagroup-page", `variables/${name}`);
  draw();
}

function draw() {
  redraw($("metagroup-order"), ...meta.order.map(groupRow));
  const others = groups.filter((name) => !meta.order.includes(name));
  $("metagroup-more").hidden = !others.length;
  redraw($("metagroup-choice"), ...others.map((name) => el("option", {}, name)));
  drawResult();
  editForm(hasChanged() ? { name: meta.name, save: saveMetagroup, discard: () => change(meta.saved) } : null);
}

function change(order) {
  meta.order = [...order];
  draw();
}

/** Why the variables of a group cannot be shown, if so. */
function problemOf(name) {
  const text = meta.texts[name];
  if (text === null || text === undefined) return t("metagroup.unread");
  const { wrong } = readText(text);
  return wrong && t("variables.line", { line: wrong });
}

function groupRow(name, i) {
  const problem = problemOf(name);
  const button = (look, image, tip, label, onclick, disabled = false) => el("button", { type: "button", class: `square ${look}`, "data-tip": tip, "aria-label": t(label, { name }), disabled, onclick }, icon(image));
  return el(
    "li",
    {},
    el("span", { class: "who" }, variablesChip(name), ...(problem ? [el("span", { class: "error" }, problem)] : [])),
    button("up", "newer", "metagroup.up", "metagroup.up_name", () => move(i, -1), i === 0),
    button("down", "newer", "metagroup.down", "metagroup.down_name", () => move(i, 1), i === meta.order.length - 1),
    button("remove", "delete", "metagroup.remove", "metagroup.remove_name", once(() => remove(i))),
  );
}

/** The focus follows the group: at the end of the list the same button is off, and goes to the opposite one. */
function move(i, step) {
  const order = [...meta.order];
  [order[i], order[i + step]] = [order[i + step], order[i]];
  change(order);
  const row = $("metagroup-order").children[i + step];
  const [same, opposite] = (step < 0 ? [".up", ".down"] : [".down", ".up"]).map((look) => row.querySelector(look));
  (same.disabled ? opposite : same).focus();
}

function remove(i) {
  change(meta.order.filter((_, j) => j !== i));
  const row = $("metagroup-order").children[Math.min(i, meta.order.length - 1)];
  (row?.querySelector(".remove") ?? $("metagroup-choice")).focus();
}

async function add() {
  const name = $("metagroup-choice").value;
  if (!name) return; // pressed again while the last one was being read
  if (!Object.hasOwn(meta.texts, name)) meta.texts[name] = (await api("GET", `/projects/${project}/variables/${name}`)).text;
  change([...meta.order, name]);
  ($("metagroup-more").hidden ? $("metagroup-order").lastElementChild.querySelector(".remove") : $("metagroup-choice")).focus();
}

/** What the functions receive, and where each value comes from. */
function drawResult() {
  const readable = !meta.order.some(problemOf);
  const result = readable ? combine(meta.order, meta.texts) : [];
  $("metagroup-unknown").hidden = readable;
  $("metagroup-result").hidden = !result.length;
  $("show-values").hidden = !result.some(({ secret, covered }) => secret || covered.some((c) => c.secret));
  redraw($("show-values"), icon(meta.uncovered ? "hide" : "show"), t(meta.uncovered ? "metagroup.hide_values" : "metagroup.show_values"));
  const shown = ({ value, secret }) => (!value ? el("i", { class: "muted" }, t("group.empty")) : secret && !meta.uncovered ? "•".repeat(8) : value);
  redraw(
    $("metagroup-rows"),
    ...result.map((variable) =>
      el(
        "tr",
        {},
        el("td", {}, el("code", {}, variable.name)),
        el("td", {}, el("code", {}, shown(variable))),
        el("td", { "data-head": t("metagroup.from") }, variablesChip(variable.group)),
        el("td", { "data-head": t("metagroup.covers") }, ...variable.covered.map((other) => el("div", {}, variablesChip(other.group), " ", el("s", {}, shown(other))))),
      ),
    ),
  );
}

/** Saves the order of the groups. False if the user stopped. */
async function saveMetagroup() {
  while (hasChanged()) {
    const names = [...meta.order];
    if (!(await confirmChanges(meta.name, await api("POST", `${path()}/changes`, { groups: names }), "metagroup.in_service"))) return false;
    try {
      const { fingerprint } = await api("PUT", path(), { groups: names, fingerprint: meta.fingerprint });
      Object.assign(meta, { saved: names, fingerprint });
      $("metagroup-error").textContent = "";
    } catch (e) {
      if (e.status !== 409) throw e;
      const choice = await resolveConflict(meta.name, e.current, null);
      if (!choice) return false;
      if (choice.mine) meta.fingerprint = choice.fingerprint;
      else {
        change(meta.saved); // nothing to lose any more
        await openMetagroup(meta.name);
        return true;
      }
    }
  }
  draw();
  toast(t("group.saved", { name: meta.name }));
  return true;
}

async function newMetagroup() {
  const name = nameInput();
  const first = el("select", {}, ...groups.map((group) => el("option", {}, group)));
  const content = [el("p", {}, t("metagroup.text")), el("label", {}, t("name.label"), name), el("label", {}, t("metagroup.first"), first)];
  const send = () => api("POST", `/projects/${project}/metagroups`, { name: name.value, groups: [first.value] });
  if (!(await askAndSend(t("new_metagroup.title"), content, [t("action.create"), icon("add")], name, send))) return;
  await loadSidebar();
  await openMetagroup(name.value);
}

async function deleteMetagroup() {
  if (!(await askToDeleteGroup(t("metagroup.delete_title", { name: meta.name }), t("metagroup.delete_text"), meta.tests))) return;
  await api("DELETE", path());
  editForm(null);
  meta = null;
  await loadSidebar();
  await leaveFor(`/${project}`);
  await showProject();
}

export function connectMetagroupPage() {
  for (const [id, work] of Object.entries({ "new-metagroup": newMetagroup, "save-metagroup": saveMetagroup, "delete-metagroup": deleteMetagroup })) $(id).onclick = queued(() => work(), false);
  $("add-group").onclick = once(queued(add, false));
  $("show-values").onclick = () => {
    meta.uncovered = !meta.uncovered;
    drawResult();
  };
}
