/*
 * The page of a deployment.
 * This module and console.js import each other: use what is imported only inside functions.
 */
import {
  $, action, address, api, ask, askToDelete, buildRequest, callsText, canLeavePage, defaultTest, el, errorText, formatDate, functionPath, functionsOrigin, holdFocus, icon, isChain, launchIcon, launchText, link, loadSidebar,
  nameInput, nameOf, noResult, openSign, project, queued, readResponse, readServer, readTest, renderCalls, renderResult, renderTabs,
  showPage, t, toast, variablesChip,
} from "./console.js";
import { openActivation } from "./activation.js";
import { closeGroup } from "./group.js";
import { pausedIn, pausedNotice, showProject, stoppedNotice } from "./overview.js";
import { cronText, runText } from "./schedule.js";

/** Another project is about to be opened, or the page to be left. */
export function closePages() {
  closeGroup();
  deployment = null;
}

/* ---------- deployments ---------- */

const DEPLOYMENT_TABS = { versions: "tab.versions", trial: "result.label", log: "tab.log" };
/*
 * The open one: what the service says of it, plus the state of its trials: `trial` is what the form offers, `result`
 * the last result, `running` is true while a trial is running.
 */
let deployment = null;

const deploymentPath = (rest = "") => `/deployments/${deployment.name}${rest}`;
const deploymentAddress = () => `${functionsOrigin()}/${deployment.name}/`;

export async function openDeployment(name, tab = "versions") {
  if (!(await canLeavePage())) return;
  const [found, parts, server] = await Promise.all([api("GET", `/deployments/${name}`), api("GET", `/projects/${project}/parts`), readServer()]);
  if (name !== deployment?.name) {
    deployment = {};
    for (const id of ["deployment-version", "deployment-target", "deployment-test"]) $(id).replaceChildren(); // choices made for another one
    clearTrial();
  }
  const versions = Object.fromEntries(parts.functions.map((f) => [f.name, f.versions]));
  Object.assign(deployment, found, { allStopped: server.schedules_stopped !== null, parts: { functions: versions, chains: parts.chains } }); // the parts of the project, to say what is newer there
  $("deployment-title").textContent = name;
  $("deployment-paused").replaceChildren(Object.keys(found.schedules).length ? stoppedNotice(server) : "", pausedNotice(pausedIn([deployment])));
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

const versionButton = (version, work, image, label) =>
  el("button", { onclick: queued(() => work(version), false) }, image, label);
const tryButton = (version) => versionButton(version, tryVersion, icon("run"), t("action.run"));
export const createdOn = (created) => (created ? formatDate(Date.parse(created) / 1000) : "");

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
  const { parts, problems, schedules } = deployment;
  const version = functions[name];
  const inProject = version ? parts.functions[name] : parts.chains[name];
  const newer = version && inProject?.[0] !== undefined && Number(inProject[0]) > Number(version);
  const notes = version
    ? [newer && t("deployment.available", { version: inProject[0] })]
    : [t("deployment.post_only"), inProject === undefined ? t("deployment.gone") : inProject !== chains[name] && t("deployment.modified")];
  const problem = problems.names[name];
  return el("tr", {},
    el("td", {}, el("span", { class: `what ${version ? "functions" : "chains"}` },
      version ? launchIcon(name in schedules) : icon("chains"), inProject === undefined ? el("strong", {}, name) : link(`${version ? "functions" : "chains"}/${name}`))),
    el("td", {}, version ?? ""),
    el("td", { class: "muted" }, notes.filter(Boolean).join(" · "), problem ? el("p", { class: "error" }, `${t("service.stopped")}: ${problem}`) : ""),
    el("td", {}, ...(name in schedules ? [scheduleCell(name)] : [address(`/${deployment.name}/${name}`), ...(deployment.public.includes(name) ? [openSign()] : [])])),
  );
}

/** When a function starts by itself, in place of the address, and the button to stop it only here. */
function scheduleCell(name) {
  const { timezone, times } = deployment.schedules[name];
  const stopped = name in deployment.paused;
  const next = runText(Math.min(...times.map((time) => time.next)), timezone);
  const label = t(stopped ? "schedule.resume" : "schedule.pause");
  const button = el("button", { "data-pause": name, "aria-label": `${label} ${name}`, onclick: queued(() => setPaused(name, !stopped), false) }, icon(stopped ? "run" : "pause"), label);
  return el("div", { class: "starts" },
    el("div", {},
      ...times.map(({ cron }) => el("p", {}, cronText(cron))),
      el("p", { class: "muted" }, `${timezone} · ${stopped || deployment.allStopped ? t("paused.short") : t("schedule.next_run", { time: next })}`)),
    button);
}

/** Stops or starts again a scheduled function, at once and only in this deployment. */
async function setPaused(name, stop) {
  await api(stop ? "PUT" : "DELETE", deploymentPath(`/paused/${name}`));
  await loadSidebar();
  await openDeployment(deployment.name);
  $("deployment-service").querySelector(`[data-pause="${name}"]`)?.focus();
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
      error ? "" : versionButton(version, () => openActivation(deployment.name, version), icon("publish"), t("deployment.activate")),
      versionButton(version, deleteVersion, icon("delete"), t("action.delete")))),
  );
}

async function deleteVersion(version) {
  const buttons = [["ok", t("action.delete"), icon("delete")]];
  if (!(await ask(t("deployment.delete_version_title", { version }), el("p", {}, t("deployment.delete_version_text")), buttons))) return;
  await api("DELETE", deploymentPath(`/versions/${version}`));
  await openDeployment(deployment.name);
}

async function deleteDeployment() {
  if (!deployment) return; // Enter pressed twice in the dialog also presses the button again
  const { name } = deployment;
  const text = t("deployment.delete_text", { address: deploymentAddress() });
  if (!(await askToDelete(t("deployment.delete_title", { name }), text, name, () => api("DELETE", deploymentPath())))) return;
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
  const created = await askParts(t("deployment.new_version_title", { name }), base ? startsFrom(base) : [], base, (parts) => api("POST", deploymentPath("/versions"), parts));
  if (!created) return;
  await openDeployment(name);
  toast(t("deployment.version_created", created));
}

/**
 * Prepares a version of a deployment that differs from the active one in a function or in a chain, and opens the page to activate it.
 * Until then nothing changes for the callers. If there is already one like that, it is used again.
 */
export async function putIn(name, kind, item, value) {
  const { versions } = await api("GET", `/deployments/${name}`);
  const active = versions.find((v) => v.active);
  // it can have changed since the button was shown: never back to an older version
  if (!active || active.error || (kind === "functions" && Number(active.functions[item]) > Number(value))) return await openDeployment(name);
  const wanted = { ...active, [kind]: { ...active[kind], [item]: value } };
  const create = ({ functions, chains, variables }) => {
    const parts = { functions, chains, variables };
    return versions.find((v) => !v.error && !differences(parts, v).length) ?? api("POST", `/deployments/${name}/versions`, parts);
  };
  let created;
  try {
    created = await create(wanted);
  } catch (e) {
    if (!isRefusal(e)) throw e;
    created = await askParts(t("deployment.new_version_title", { name }), startsFrom(active), active, create, wanted, e.message);
  }
  if (created) await openActivation(name, created.version);
}

const startsFrom = ({ version }) => [el("p", { class: "muted" }, t("deployment.starts_from", { version }))];
const isRefusal = (e) => e.status === 409 || e.status === 422;

/**
 * Asks what a new version is made of and sends it. `base` is the version it comes from, `start` has the choices already made.
 * If the service refuses it, asks again: the choices stay, with the `reason` above them. Resolves to the answer of the service,
 * or to null if the user stopped.
 */
async function askParts(title, first, base, send, start = base, reason = "") {
  const found = await api("GET", `/projects/${project}/parts`);
  const choice = (props, options, value, change = () => {}) => {
    // what is gone stays in the menu, for the service to refuse it: it must not be left out without saying so
    const all = options.some(([key]) => key === value) ? options : [...options, [value, value]];
    const select = el("select", { ...props, onchange: change }, ...all.map(([key, text]) => el("option", { value: key }, text)));
    select.value = value;
    return select;
  };
  const row = (name, select, note) => el("label", {}, el("span", {}, name), select, note);
  const same = (name) => [name, name];

  const group = choice({ "data-group": "" }, [["", t("run.no_variables")], ...found.variables.map(same)], start?.variables ?? "");

  const included = new Map(Object.entries(start?.functions ?? {}));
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
    const wanted = start?.chains[name];
    const chosen = wanted === undefined ? "" : wanted === before.get(name) ? "before" : "now";
    return { name, select: choice({ "data-chain": name }, options, chosen), note: el("span", { class: "muted" }, note) };
  });

  const list = (heading, rows) => (rows.length ? [el("h3", {}, heading), ...rows.map(({ name, select, note }) => row(name, select, note))] : []);
  const problem = el("p", { class: "error", role: "alert", hidden: !reason }, reason);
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
      if (!isRefusal(e)) throw e;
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

export async function tryVersion(version) {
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
  const isRead = () => owner.trial?.id === $("deployment-target").value;
  // what was just chosen is read first, and again if that failed: or the previous choice would run
  await queued(() => deployment !== owner || isRead() || renderTrial(), false)();
  if (deployment !== owner || owner.running || !isRead()) return;
  const { id, tests, settings } = owner.trial;
  const saved = tests.find((test) => test.name === $("deployment-test").value);
  let test;
  try {
    test = saved ? readTest(saved.text) : defaultTest(id, settings ?? null); // a chain has none: never those of the open function
  } catch {
    throw new Error(t("test.unreadable", { name: saved.name }));
  }
  const request = buildRequest(test, deploymentPath(`/versions/${$("deployment-version").value}/run/${nameOf(id)}`));
  clearTrial();
  const giveBack = holdFocus();
  owner.running = $("deployment-trial").disabled = true;
  $("deployment-outcome").textContent = t("action.busy");
  $("deployment-outcome").className = "muted";
  const other = (message) => toast(t("result.other", { name: owner.name, message })); // the user has opened another one
  try {
    const read = await readResponse(await fetch(...request), nameOf(id), request[1].headers);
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
    if (deployment === owner) {
      $("deployment-trial").disabled = false;
      giveBack();
    }
  }
}

async function loadDeploymentCalls() {
  const errors = $("only-deployment-errors").checked;
  const calls = await api("GET", deploymentPath(errors ? "/calls?errors=1" : "/calls"));
  $("deployment-log-caption").textContent = errors ? t("deployment.log_caption_errors") : t("deployment.log_caption");
  renderCalls(calls, errors, $("deployment-calls"), $("deployment-call-log"), (call) => [[nameOf(call.function), launchText(call)].filter(Boolean).join(" · "), call.deployment_version]);
}

/* ---------- commands ---------- */

export function connectPages() {
  const commands = {
    "new-deployment": newDeployment, "new-version": newVersion, "delete-deployment": deleteDeployment, "refresh-deployment-log": loadDeploymentCalls,
  };
  for (const [id, work] of Object.entries(commands)) $(id).onclick = queued(() => work(), false);
  $("run-deployment").onclick = action(runDeployment);
  for (const id of ["deployment-version", "deployment-target"]) $(id).onchange = queued(() => (clearTrial(), renderTrial()), false);
  $("deployment-test").onchange = clearTrial;
  $("only-deployment-errors").onchange = queued(loadDeploymentCalls, false);
}
