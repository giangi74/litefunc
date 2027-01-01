/**
 * The page that composes a version: of a new deployment or, with its name, of one that exists. It creates it, and never activates it.
 * This module and console.js import each other: use what is imported only inside functions.
 */
import { $, api, canLeavePage, editForm, el, errorText, functionsOrigin, holdFocus, loadSidebar, nameInput, newerPart, project, queued, setAddress, showPage, t, versionName } from "./console.js";
import { NOTHING, openActivation } from "./activation.js";
import { equalVersion, openDeployment, startingVersion } from "./deployments.js";
import { showProject } from "./overview.js";

/*
 * What the page is about: the name of the `deployment`, null for a new one, the `functions` and `chains` in the list, and
 * `fill`, which writes the choices the page starts from.
 */
let composed = null;

/**
 * The page that composes a version: of a new deployment or, with its name, of one that exists. `start` has the choices
 * already made ({ functions, chains, variables }), or else those of the active version. `source` is the deployment that a new
 * one is a copy of: everything but its variables, which are often what makes the difference between the two. `reason` is why the service has
 * just refused them, `note` what was added for the user.
 */
export async function openCompose({ deployment = null, source = null, start = null, reason = "", note = "" } = {}) {
  if (!(await canLeavePage())) return;
  const [found, state] = await Promise.all([api("GET", `/projects/${project}/parts`), (deployment ?? source) && api("GET", `/deployments/${deployment ?? source}`)]);
  const base = startingVersion(state?.versions ?? []);
  const first = start ?? (source && base ? { ...base, variables: null } : base) ?? NOTHING;
  const scheduled = Object.keys(state?.schedules ?? {}).join(", ");
  const copied = source && [
    base && t("new_deployment.copy", { name: source, version: base.version }), base?.variables && t("new_deployment.copy_variables", { variables: base.variables }),
    scheduled && t("new_deployment.copy_schedules", { name: source, names: scheduled }),
  ];

  setAddress(deployment ? `/${project}/deployments/${deployment}/new-version` : `/${project}/new-deployment`);
  showPage("compose-page", deployment && `deployments/${deployment}`);
  $("compose-kind").textContent = t(deployment ? "log.deployment" : "project.title");
  $("compose-title").textContent = deployment ? t("deployment.new_version_title", { name: deployment }) : t("new_deployment.title");
  $("compose-about").textContent = !deployment ? t("new_deployment.text") : base ? t("deployment.starts_from", { version: base.version }) : "";
  $("compose-note").className = copied ? "warnings" : "";
  $("compose-note").textContent = copied ? copied.filter(Boolean).join(" ") : note;
  $("compose-naming").hidden = $("compose-name").disabled = Boolean(deployment); // a hidden field must not stop the form
  const before = source ? t("deployment.as_in_other", { name: source }) : t("deployment.as_in", { version: base?.version });
  composed = { deployment, source, fill: () => fill(found, base, first, before) };
  composed.fill();
  $("compose-form").inert = false;
  $("compose-create").disabled = !composed.functions.some(({ box }) => !box.disabled);
  $("compose-nothing").hidden = !$("compose-create").disabled;
  showReason(reason);
  if (!reason && !deployment) $("compose-name").focus();
}

/** Writes the choices the page starts from. `found` has the parts of the project, `base` is the version the chains can stay as in, and `asBefore` says so. */
function fill(found, base, { functions, chains, variables }, asBefore) {
  $("compose-name").value = "";
  showWhere();

  const choices = ["", ...found.variables].map((name) => [name, name || t("run.no_variables")]);
  // what is gone stays in the menu, for the service to refuse it: it must not be left out without saying so
  if (variables && !found.variables.includes(variables)) choices.push([variables, `${variables} (${t("deployment.gone")})`]);
  $("compose-variables").replaceChildren(...options(choices));
  $("compose-variables").value = variables ?? "";

  const versions = new Map(found.functions.map((f) => [f.name, f.versions]));
  const [now, before, chosen, wanted] = [found.chains, base?.chains ?? {}, functions, chains].map((parts) => new Map(Object.entries(parts)));
  const names = (one, other) => [...new Set([...one.keys(), ...other.keys()])].sort();
  composed.functions = names(versions, chosen).map((name) => functionRow(name, versions.get(name) ?? [], chosen.get(name)));
  composed.chains = names(now, before).map((name) => chainRow(name, before.get(name), now.get(name), wanted.get(name), asBefore));
  for (const kind of ["functions", "chains"]) {
    $(`compose-${kind}`).replaceChildren(...composed[kind].map(({ node }) => node));
    $(`compose-${kind}`).parentElement.hidden = !composed[kind].length;
  }
}

const options = (pairs) => pairs.map(([value, text]) => el("option", { value }, text));

/** A function: the version is among those of the project, or the one chosen before even if it is gone. */
function functionRow(name, versions, chosen) {
  const all = !chosen || versions.includes(chosen) ? versions : [...versions, chosen];
  const select = all.length ? el("select", { "data-function": name }, ...options(all.map((version) => [version, versionName(version)]))) : null;
  if (chosen) select.value = chosen;
  const note = () => {
    if (!select) return t("deployment.unpublished");
    if (!versions.includes(select.value)) return t("deployment.gone");
    return select.value === versions[0] ? "" : el("span", { class: "chip functions" }, newerPart(versions[0], true));
  };
  return row("functions", name, chosen !== undefined, select, note, () => select.value);
}

/** A chain: if its text in the project is no longer the one of the version, there is a choice between the two. */
function chainRow(name, before, now, wanted, asBefore) {
  const changed = before !== undefined && now !== undefined && before !== now;
  const texts = { before: asBefore, now: t("deployment.current") };
  const select = changed ? el("select", { "data-chain": name }, ...options(Object.entries(texts))) : null;
  if (select) select.value = wanted === before ? "before" : "now";
  const note = () => (now === undefined ? t("deployment.gone") : changed ? t("deployment.modified") : "");
  return row("chains", name, wanted !== undefined, select, note, () => (select ? { before, now }[select.value] : (now ?? before)));
}

/** A line of the list. `value` says what to include, if the box is ticked. */
function row(kind, name, checked, select, note, value) {
  const box = el("input", { type: "checkbox", "data-include": `${kind}/${name}`, checked, disabled: kind === "functions" && !select });
  const about = el("span", { class: "muted" });
  const update = () => {
    if (select) select.disabled = !box.checked;
    about.replaceChildren(note());
  };
  select?.setAttribute("aria-label", `${t("versions.version")} ${name}`);
  update();
  return { name, box, value, node: el("div", { class: "choice", onchange: update }, el("label", {}, box, el("span", {}, name)), select ?? "", about) };
}

/** Where the functions will answer, following the name while it is typed. */
function showWhere() {
  const name = $("compose-name").value;
  $("compose-where").lastElementChild.textContent = `${functionsOrigin()}/${name && `${name}/`}`;
}

function showReason(reason) {
  $("compose-error").textContent = reason;
  if (reason) $("compose-error").focus();
}

/** Creates the version, unless there is already one like that, and opens the page to activate it. */
async function create() {
  const included = (rows) => Object.fromEntries(rows.filter(({ box }) => box.checked).map(({ name, value }) => [name, value()]));
  const parts = { functions: included(composed.functions), chains: included(composed.chains), variables: $("compose-variables").value || null };
  const name = composed.deployment ?? $("compose-name").value;
  let made;
  if (composed.deployment) {
    const { versions } = await api("GET", `/deployments/${name}`); // now: someone else can have created or activated others
    made = equalVersion(versions, parts);
    if (made?.active) throw new Error(t("compose.same", { version: made.version }));
    made ??= await api("POST", `/deployments/${name}/versions`, parts);
  } else {
    made = await api("POST", `/projects/${project}/deployments`, { name, ...parts });
    // it exists from now on: if what follows fails, trying again must find it, and not make another one
    composed.deployment = name;
    $("compose-name").disabled = true;
  }
  editForm(null);
  await loadSidebar();
  await openActivation(name, made.version, true);
}

export function connectCompose() {
  const name = nameInput();
  name.id = "compose-name";
  name.setAttribute("aria-describedby", "compose-where");
  $("compose-naming").firstElementChild.append(name);

  $("compose-form").oninput = () => {
    showWhere();
    editForm({ name: $("compose-title").textContent, discard: composed.fill });
  };
  const button = $("compose-create");
  const submit = queued(async (page, giveBack) => {
    if (page !== composed || $("compose-page").hidden) return; // the user has moved on
    let reason = "";
    try {
      await create();
    } catch (e) {
      if (e.status === 401) throw e;
      reason = errorText(e);
    } finally {
      button.disabled = $("compose-form").inert = false;
      giveBack();
    }
    showReason(reason);
  }, false);
  $("compose-form").onsubmit = (event) => {
    event.preventDefault();
    const giveBack = holdFocus();
    button.disabled = $("compose-form").inert = true; // two clicks must not make two versions, nor a choice arrive too late
    submit(composed, giveBack);
  };
  $("compose-cancel").onclick = queued(() => {
    composed.fill(); // the user has just decided: if the other page does not open, here there is nothing to lose
    editForm(null);
    const from = composed.deployment ?? composed.source;
    return from ? openDeployment(from) : showProject();
  }, false);
}
