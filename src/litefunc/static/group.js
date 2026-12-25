/**
 * The page of a group of variables.
 * This module and console.js import each other: use what is imported only inside functions.
 */
import { $, api, ask, el, icon, loadSidebar, nameInput, offerToSave, project, queued, resolveConflict, showPage, t, toast } from "./console.js";
import { showProject } from "./overview.js";

let group = null; // the open one: { name, text, fingerprint, deployments }, as last read from disk

const groupPath = (name = group.name) => `/projects/${project}/variables/${name}`;

export const groupHasUnsaved = () => Boolean(group) && $("group-text").value !== group.text;
export const canLeaveGroup = async () => !groupHasUnsaved() || (await offerToSave(group.name, saveGroup));

/** Shows what is on disk, in place of what was in the page. */
function setGroupText({ text, fingerprint }) {
  group.text = (text ?? "").replace(/\r\n?/g, "\n"); // as a text field gives it back
  group.fingerprint = fingerprint;
  $("group-text").disabled = $("save-group").disabled = text === null;
  $("group-unreadable").hidden = text !== null;
  if ($("group-text").value !== group.text) $("group-text").value = group.text;
}

/** Opens a group, or reads it again if it is the open one: its edits stay. */
export async function openGroup(name) {
  if (name !== group?.name && !(await canLeaveGroup())) return;
  const found = await api("GET", groupPath(name));
  if (name !== group?.name) {
    group = { name };
    setGroupText(found);
  } else if (!groupHasUnsaved()) setGroupText(found);
  $("group-title").textContent = name;
  $("group-deployments").replaceChildren(
    ...found.deployments.map((d) => el("li", {}, `${d.name} ${d.version}`, d.active ? ` (${t("deployment.active")})` : "")),
  );
  $("group-unused").hidden = found.deployments.length > 0;
  showPage("group-page", `variables/${name}`);
  history.replaceState(null, "", `#/${project}/variables/${name}`);
}

/** Before changing what active deployments use. Only names, never values. */
async function confirmChanges({ deployments, ...names }) {
  const changes = Object.entries(names).filter(([, list]) => list.length);
  if (!deployments.length || !changes.length) return true;
  const labels = { added: t("group.added"), changed: t("group.changed"), removed: t("group.removed") };
  const content = [
    el("p", {}, t("group.in_service", { deployments: deployments.map((d) => d.name).join(", ") })),
    el("ul", {}, ...changes.map(([kind, list]) => el("li", {}, `${labels[kind]}: ${list.join(", ")}`))),
    el("p", {}, t("group.from_now")),
  ];
  return Boolean(await ask(t("group.save_title", { name: group.name }), content, [["ok", t("action.save"), icon("save")]]));
}

/** Saves the open group. False if the user stopped. */
async function saveGroup() {
  while (groupHasUnsaved()) {
    const text = $("group-text").value;
    if (!(await confirmChanges(await api("POST", `${groupPath()}/changes`, { text })))) return false;
    try {
      const saved = await api("PUT", groupPath(), { text, fingerprint: group.fingerprint });
      Object.assign(group, { text, fingerprint: saved.fingerprint });
      break;
    } catch (e) {
      if (e.status !== 409) throw e;
      const choice = await resolveConflict(group.name, e.current, text);
      if (!choice) return false;
      if (choice.mine) group.fingerprint = choice.fingerprint;
      else setGroupText(e.current);
    }
  }
  toast(t("group.saved", { name: group.name }));
  return true;
}

async function newGroup() {
  const name = nameInput();
  const content = [el("p", {}, t("group.text")), el("label", {}, t("name.label"), name)];
  if (!(await ask(t("new_group.title"), content, [["ok", t("action.create"), icon("add")]]))) return;
  await api("POST", `/projects/${project}/variables`, { name: name.value });
  await loadSidebar();
  await openGroup(name.value);
}

async function deleteGroup() {
  const buttons = [["ok", t("action.delete"), icon("delete")]];
  if (!(await ask(t("group.delete_title", { name: group.name }), el("p", {}, t("group.delete_text")), buttons))) return;
  await api("DELETE", groupPath());
  group = null;
  await loadSidebar();
  await showProject();
}

/** Another project is about to be opened, or the page to be left. */
export function closeGroup() {
  group = null;
}

export function connectGroupPage() {
  for (const [id, work] of Object.entries({ "new-group": newGroup, "save-group": saveGroup, "delete-group": deleteGroup })) $(id).onclick = queued(() => work(), false);
}
