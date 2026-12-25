/*
 * The pages of the deployments and of the groups of variables.
 * This module and console.js import each other: use what is imported only inside functions.
 */
import {
  $, action, address, api, ask, buildRequest, callsText, defaultTest, el, errorText, formatDate, functionPath, icon, isChain, link, loadSidebar,
  nameInput, nameOf, noResult, offerToSave, project, queued, readResponse, readTest, renderCalls, renderResult, renderTabs, resolveConflict,
  showPage, t, toast, variablesChip,
} from "./console.js";
import { showProject } from "./overview.js";

/** Another project is about to be opened, or the page to be left. */
export function closePages() {
  group = deployment = null;
}

/* ---------- groups of variables ---------- */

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

/* ---------- deployments ---------- */

const DEPLOYMENT_TABS = { versions: "tab.versions", trial: "result.label", log: "tab.log" };
/*
 * The open one: what the service says of it, plus the state of its trials: `trial` is what the form offers, `result`
 * the last result, `running` is true while a trial is running.
 */
let deployment = null;

const deploymentPath = (rest = "") => `/deployments/${deployment.name}${rest}`;
const deploymentAddress = () => `${location.origin}/${deployment.name}/`;

export async function openDeployment(name, tab = "versions") {
  const [found, parts] = await Promise.all([api("GET", `/deployments/${name}`), api("GET", `/projects/${project}/parts`)]);
  if (name !== deployment?.name) {
    deployment = {};
    for (const id of ["deployment-version", "deployment-target", "deployment-test"]) $(id).replaceChildren(); // choices made for another one
    clearTrial();
  }
  const versions = Object.fromEntries(parts.functions.map((f) => [f.name, f.versions]));
  Object.assign(deployment, found, { parts: { functions: versions, chains: parts.chains } }); // the parts of the project, to say what is newer there
  $("deployment-title").textContent = name;
  await showDeploymentTab(tab in DEPLOYMENT_TABS ? tab : "versions");
}

async function showDeploymentTab(tab) {
  showPage("deployment-page", `deployments/${deployment.name}`);
  history.replaceState(null, "", `#/${project}/deployments/${deployment.name}/${tab}`);
  const items = Object.entries(DEPLOYMENT_TABS).map(([key, label]) => ({ key, label: t(label) }));
  renderTabs($("deployment-tabs"), items, tab, queued(showDeploymentTab, false));
  for (const key of Object.keys(DEPLOYMENT_TABS)) $(`deployment-tab-${key}`).hidden = key !== tab;
  if (tab === "versions") renderDeploymentVersions();
  if (tab === "trial") await renderTrial();
  if (tab === "log") await loadDeploymentCalls();
}

const versionButton = (version, work, image, label, props = {}) =>
  el("button", { ...props, onclick: queued(() => work(version), false) }, image, label);
const tryButton = (version) => versionButton(version, tryVersion, icon("run"), t("action.run"));
const createdOn = (created) => (created ? formatDate(Date.parse(created) / 1000) : "");

/** The versions: the active one with what answers now, the others with what would change by activating them. */
function renderDeploymentVersions() {
  const active = deployment.versions.find((v) => v.active);
  const others = deployment.versions.filter((v) => !v.active);
  const base = active && !active.error ? active : null; // without it there is nothing to compare with
  $("deployment-service").replaceChildren(...serviceCard(active));
  $("deployment-others").hidden = !others.length;
  $("deployment-others-title").textContent = deployment.active ? t("deployment.others") : t("tab.versions");
  $("deployment-differences").textContent = base ? t("deployment.differences") : t("deployment.contents");
  $("deployment-versions").replaceChildren(...others.map((version) => versionRow(version, base)));
}

function serviceCard(active) {
  const { name, active: version, problems } = deployment;
  const title = (text) => el("h3", { id: "deployment-active" }, text);
  if (!version) {
    const address = el("p", { id: "deployment-address" }, t("deployment.no_answer", { address: deploymentAddress() }));
    return [el("header", {}, title(t("deployment.none_active"))), address];
  }
  const reason = !active ? t("deployment.no_version", { name, version }) : (active.error ?? problems.variables);
  if (!active || active.error) return [el("header", {}, title(t("deployment.stopped", { version }))), el("p", { class: "error" }, reason)];

  const names = [...Object.keys(active.functions), ...Object.keys(active.chains)];
  const stopped = Object.keys(problems.names).length;
  const state = reason || stopped === names.length ? t("deployment.stopped", { version }) : stopped ? t("deployment.partly_stopped", { version }) : t("deployment.in_service", { version });
  const day = { calls: 0, errors: 0 };
  for (const [id, { calls, errors }] of Object.entries(deployment.calls)) {
    if (isChain(id)) continue; // each of its steps is already a call
    day.calls += calls;
    day.errors += errors;
  }
  const fact = (label, ...value) => el("span", {}, el("span", { class: "muted" }, `${t(label)}:`), " ", el("span", {}, ...value));
  return [
    el("header", { class: reason || stopped ? "stopped" : "" },
      title(state), el("span", { class: "muted" }, t("deployment.created_on", { date: createdOn(active.created) })), el("span", { class: "spacer" }), tryButton(version)),
    ...(reason ? [el("p", { class: "error" }, reason)] : []),
    el("div", { class: "facts" },
      fact("sidebar.variables", active.variables ? variablesChip(active.variables) : t("run.no_variables")),
      fact("overview.day", ...callsText(day))),
    el("table", {}, el("tbody", {}, ...names.map((item) => serviceRow(item, active)))),
  ];
}

/** A function or a chain of the active version: what it is, whether it answers and where. */
function serviceRow(name, { functions, chains }) {
  const { parts, problems } = deployment;
  const version = functions[name];
  const inProject = version ? parts.functions[name] : parts.chains[name];
  const newer = version && inProject?.[0] !== undefined && Number(inProject[0]) > Number(version);
  const notes = version
    ? [newer && t("deployment.available", { version: inProject[0] })]
    : [t("deployment.post_only"), inProject === undefined ? t("deployment.gone") : inProject !== chains[name] && t("deployment.modified")];
  const problem = problems.names[name];
  return el("tr", {},
    el("td", {}, el("span", { class: `what ${version ? "functions" : "chains"}` },
      icon(version ? "functions" : "chains"), inProject === undefined ? el("strong", {}, name) : link(`${version ? "functions" : "chains"}/${name}`))),
    el("td", {}, version ?? ""),
    el("td", { class: "muted" }, notes.filter(Boolean).join(" · "), problem ? el("p", { class: "error" }, `${t("service.stopped")}: ${problem}`) : ""),
    el("td", {}, address(`/${deployment.name}/${name}`)),
  );
}

/** What activating `after` changes, given that `before` answers now: functions and chains by name, then the group of variables. */
export function differences(before, after) {
  const changes = [];
  for (const kind of ["functions", "chains"]) {
    for (const name of [...new Set([...Object.keys(before[kind]), ...Object.keys(after[kind])])].sort()) {
      const [old, now] = [before, after].map((version) => version[kind][name] ?? null);
      if (old !== now) changes.push({ kind, name, change: old === null ? "added" : now === null ? "removed" : "changed", before: old, after: now });
    }
  }
  const [old, now] = [before, after].map((version) => version.variables ?? null);
  if (old !== now) changes.push({ kind: "variables", name: null, change: "changed", before: old, after: now });
  return changes;
}

/** The differences from a version, in short. The signs say the same as the colours. */
export function changeList(changes, version) {
  const text = ({ kind, name, change, before, after }) => {
    if (kind === "variables") return t("deployment.variables_change", { before: before ?? t("run.no_variables"), after: after ?? t("run.no_variables") });
    if (change === "removed") return `− ${name}`;
    if (change === "added") return kind === "functions" ? `+ ${name} ${after}` : `+ ${name}`;
    return kind === "functions" ? `${name} ${before} → ${after}` : t("deployment.chain_change", { name });
  };
  const items = changes.map((change) => el("span", { class: `change ${change.change}` }, text(change)));
  return el("div", { class: "changes" }, ...(items.length ? items : [el("span", { class: "muted" }, t("deployment.same_as", { version }))]));
}

function versionRow({ version, error, created, ...parts }, base) {
  const contents = error ?? [
    ...Object.entries(parts.functions).map(([name, number]) => `${name} ${number}`),
    ...Object.keys(parts.chains),
    ...(parts.variables ? [`${t("sidebar.variables")}: ${parts.variables}`] : []),
  ].join(" · ");
  const compared = base && !error;
  return el("tr", {},
    el("td", {}, version),
    el("td", {}, createdOn(created)),
    el("td", { class: error ? "error" : "" },
      ...(compared ? [changeList(differences(base, parts), base.version), el("details", {}, el("summary", {}, t("deployment.full_contents")), contents)] : [contents])),
    el("td", {}, el("div", { class: "row" },
      error ? "" : tryButton(version),
      error ? "" : versionButton(version, activateVersion, icon("publish"), t("deployment.activate")),
      versionButton(version, deleteVersion, icon("delete"), t("action.delete"), { class: "quiet" }))),
  );
}

async function activateVersion(version) {
  const { name, active } = deployment;
  const content = [
    el("p", {}, t("deployment.activate_text", { address: deploymentAddress(), version })),
    ...(active ? [el("p", {}, t("deployment.activate_instead", { version: active }))] : []),
  ];
  if (!(await ask(t("deployment.activate_title", { version }), content, [["ok", t("deployment.activate"), icon("publish")]]))) return;
  await api("POST", deploymentPath("/activate"), { version, active });
  await openDeployment(name);
}

async function deleteVersion(version) {
  const buttons = [["ok", t("action.delete"), icon("delete")]];
  if (!(await ask(t("deployment.delete_version_title", { version }), el("p", {}, t("deployment.delete_version_text")), buttons))) return;
  await api("DELETE", deploymentPath(`/versions/${version}`));
  await openDeployment(deployment.name);
}

async function deleteDeployment() {
  const text = t("deployment.delete_text", { address: deploymentAddress() });
  const buttons = [["ok", t("action.delete"), icon("delete")]];
  if (!(await ask(t("deployment.delete_title", { name: deployment.name }), el("p", {}, text), buttons))) return;
  await api("DELETE", deploymentPath());
  deployment = null;
  await loadSidebar();
  await showProject();
}

async function newDeployment() {
  const name = nameInput();
  const first = [el("p", {}, t("new_deployment.text")), el("label", {}, t("name.label"), name)];
  const create = (parts) => api("POST", `/projects/${project}/deployments`, { name: name.value, ...parts });
  if (!(await askParts(t("new_deployment.title"), first, null, create))) return;
  await loadSidebar();
  await openDeployment(name.value);
}

/** Starts from the active version or, without one, from the latest that can be read. */
async function newVersion() {
  const { name } = deployment;
  const { versions } = await api("GET", deploymentPath());
  const readable = versions.filter((v) => !v.error);
  const base = readable.find((v) => v.active) ?? readable[0];
  const first = base ? [el("p", { class: "muted" }, t("deployment.starts_from", { version: base.version }))] : [];
  const created = await askParts(t("deployment.new_version_title", { name }), first, base, (parts) => api("POST", deploymentPath("/versions"), parts));
  if (!created) return;
  await openDeployment(name);
  toast(t("deployment.version_created", created));
}

/**
 * Asks what a new version is made of, with the choices of `base` already made, and sends it. If the service refuses it,
 * asks again: the choices stay, with the reason above them. Resolves to the answer of the service, or to null if the user stopped.
 */
async function askParts(title, first, base, send) {
  const found = await api("GET", `/projects/${project}/parts`);
  const choice = (props, options, value, change = () => {}) => {
    const select = el("select", { ...props, onchange: change }, ...options.map(([key, text]) => el("option", { value: key }, text)));
    select.value = value;
    return select;
  };
  const row = (name, select, note) => el("label", {}, el("span", {}, name), select, note);
  const same = (name) => [name, name];

  const group = choice({ "data-group": "" }, [["", t("run.no_variables")], ...found.variables.map(same)], base?.variables ?? "");

  const included = new Map(Object.entries(base?.functions ?? {}));
  const functions = found.functions.map(({ name, versions }) => {
    const note = el("span", { class: "muted" });
    const explain = () => {
      const newer = select.value && select.value !== versions[0];
      note.textContent = !versions.length ? t("deployment.unpublished") : newer ? t("deployment.available", { version: versions[0] }) : "";
    };
    const select = choice({ "data-function": name }, [["", t("deployment.excluded")], ...versions.map(same)], included.get(name) ?? "", explain);
    explain();
    return { name, select, note };
  });

  const before = new Map(Object.entries(base?.chains ?? {}));
  const now = new Map(Object.entries(found.chains));
  const chains = [...new Set([...before.keys(), ...now.keys()])].sort().map((name) => {
    const options = [["", t("deployment.excluded")]];
    if (before.has(name)) options.push(["before", t("deployment.as_in", { version: base.version })]);
    if (now.has(name)) options.push(["now", t("deployment.current")]);
    const changed = before.has(name) && before.get(name) !== now.get(name);
    const note = !changed ? "" : now.has(name) ? t("deployment.modified") : t("deployment.gone");
    return { name, select: choice({ "data-chain": name }, options, before.has(name) ? "before" : ""), note: el("span", { class: "muted" }, note) };
  });

  const list = (heading, rows) => (rows.length ? [el("h3", {}, heading), ...rows.map(({ name, select, note }) => row(name, select, note))] : []);
  const problem = el("p", { class: "error", role: "alert", hidden: true });
  const choices = el("div", { class: "choices" },
    row(t("sidebar.variables"), group, ""), ...list(t("sidebar.functions"), functions), ...list(t("sidebar.chains"), chains));
  for (;;) {
    if (!(await ask(title, [problem, ...first, choices], [["ok", t("deployment.create_version"), icon("add")]]))) return null;
    const chosen = (rows, value) => Object.fromEntries(rows.filter(({ select }) => select.value).map(({ name, select }) => [name, value(name, select.value)]));
    try {
      return await send({
        functions: chosen(functions, (_, version) => version),
        chains: chosen(chains, (name, which) => (which === "now" ? now : before).get(name)),
        variables: group.value || null,
      });
    } catch (e) {
      if (e.status !== 409 && e.status !== 422) throw e;
      problem.textContent = e.message;
      problem.hidden = false;
    }
  }
}

/* ---------- trials and log of a deployment ---------- */

function clearTrial() {
  deployment.result = noResult();
  $("deployment-outcome").textContent = "";
  renderResult(deployment.result, "deployment-");
}

async function tryVersion(version) {
  if (!deployment.running) {
    clearTrial();
    await renderTrial(version);
  }
  await showDeploymentTab("trial");
}

/** Fills the form of the trials. What was chosen stays, as far as it still exists. */
async function renderTrial(version = $("deployment-version").value) {
  $("deployment-trial").disabled = Boolean(deployment.running);
  if (deployment.running) return;
  const fill = (id, options, wanted) => {
    const value = (options.find(([key]) => key === wanted) ?? options[0])?.[0];
    $(id).replaceChildren(...options.map(([key, text]) => el("option", { value: key }, text)));
    $(id).value = value;
    return value;
  };
  const readable = deployment.versions.filter((v) => !v.error);
  const chosen = readable.find((v) => v.version === version) ?? readable.find((v) => v.active) ?? readable[0];
  const label = (v) => (v.active ? `${v.version} (${t("deployment.active")})` : v.version);
  fill("deployment-version", readable.map((v) => [v.version, label(v)]), chosen.version);

  const ids = [...Object.keys(chosen.functions).map((name) => `functions/${name}`), ...Object.keys(chosen.chains).map((name) => `chains/${name}`)];
  const id = fill("deployment-target", ids.map((key) => [key, nameOf(key)]), $("deployment-target").value);
  const { tests, settings } = await api("GET", functionPath("", id)).catch((e) => {
    if (e.status !== 404) throw e;
    return { tests: [] }; // a chain can be gone from the project: the deployment has its own copy
  });
  const wanted = deployment.trial?.id === id ? $("deployment-test").value : undefined;
  fill("deployment-test", [...tests.map(({ name }) => [name, name]), ["", t("deployment.standard_test")]], wanted);
  deployment.trial = { id, tests, settings };
}

async function runDeployment() {
  const owner = deployment;
  const { id, tests, settings } = owner.trial;
  const saved = tests.find((test) => test.name === $("deployment-test").value);
  let test;
  try {
    test = saved ? readTest(saved.text) : defaultTest(id, settings);
  } catch {
    throw new Error(t("test.unreadable", { name: saved.name }));
  }
  const request = buildRequest(test, deploymentPath(`/versions/${$("deployment-version").value}/run/${nameOf(id)}`));
  clearTrial();
  owner.running = $("deployment-trial").disabled = true;
  $("deployment-outcome").textContent = t("action.busy");
  $("deployment-outcome").className = "muted";
  const other = (message) => toast(t("result.other", { name: owner.name, message })); // the user has opened another one
  try {
    const read = await readResponse(await fetch(...request), nameOf(id));
    if (!read) return;
    if (deployment !== owner) return other(read.outcome);
    owner.result = read;
    $("deployment-outcome").textContent = read.outcome;
    $("deployment-outcome").className = read.ok ? "" : "error";
    renderResult(read, "deployment-");
  } catch (e) {
    if (deployment !== owner) return other(errorText(e));
    $("deployment-outcome").textContent = "";
    throw e;
  } finally {
    owner.running = false;
    if (deployment === owner) $("deployment-trial").disabled = false;
  }
}

async function loadDeploymentCalls() {
  const calls = await api("GET", deploymentPath("/calls"));
  renderCalls(calls, $("deployment-calls"), $("deployment-call-log"), (call) => [nameOf(call.function), call.deployment_version]);
}

/* ---------- commands ---------- */

export function connectPages() {
  const commands = {
    "new-group": newGroup, "save-group": saveGroup, "delete-group": deleteGroup,
    "new-deployment": newDeployment, "new-version": newVersion, "delete-deployment": deleteDeployment, "refresh-deployment-log": loadDeploymentCalls,
  };
  for (const [id, work] of Object.entries(commands)) $(id).onclick = queued(() => work(), false);
  $("run-deployment").onclick = action(runDeployment);
  for (const id of ["deployment-version", "deployment-target"]) $(id).onchange = queued(() => (clearTrial(), renderTrial()), false);
  $("deployment-test").onchange = clearTrial;
}
