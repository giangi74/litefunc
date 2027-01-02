/*
 * The page of a deployment.
 * This module and console.js import each other: use what is imported only inside functions.
 */
import {
  $, accessSign, action, address, api, ask, askAndSend, askToDelete, buildRequest, callsText, canLeavePage, chip, defaultTest, dotted, el, errorText, FORM, formatDate, formatNumber, formatPairs, freeTestName, functionPath, functionsOrigin, holdFocus, icon, isChain, itemChip, launchIcon, launchText, leaveFor, loadSidebar,
  nameOf, newerPart, noResult, openTest, parsePairs, part, project, queued, readResponse, readServer, readTest, renderResult, renderTabs,
  setAddress, showCalls, showPage, sign, t, toast, variablesChip, versionChip, versionName, versionPart,
} from "./console.js";
import { NOTHING, openActivation } from "./activation.js";
import { openCompose } from "./compose.js";
import { closeVariables } from "./variables-page.js";
import { debugIn, debugNotice, debugText, pausedIn, pausedNotice, showProject, stoppedNotice } from "./overview.js";
import { cronText, runText } from "./schedule.js";

/** Another project is about to be opened, or the page to be left. */
export function closePages() {
  closeVariables();
  deployment = null;
}

/* ---------- deployments ---------- */

const DEPLOYMENT_TABS = { versions: "tab.versions", trial: "deployment.try", log: "tab.log" };
/*
 * The open one: what the service says of it, plus the state of its trials: `trial` is what the form offers, `result`
 * the last result, `running` is true while a trial is running. `tab` is the one on the page.
 */
let deployment = null;

const deploymentPath = (rest = "") => `/deployments/${deployment.name}${rest}`;
const deploymentAddress = () => `${functionsOrigin()}/${deployment.name}/`;

export async function openDeployment(name, tab = "versions") {
  if (!(await canLeavePage())) return;
  const [found, parts, server] = await Promise.all([api("GET", `/deployments/${name}`), api("GET", `/projects/${project}/parts`), readServer()]);
  if (name !== deployment?.name) {
    deployment = {};
    for (const id of ["deployment-version", "deployment-target", "deployment-test", "deployment-calls", "deployment-call-log"]) $(id).replaceChildren(); // of another one
    clearTrial();
    openCall(null);
  }
  const versions = Object.fromEntries(parts.functions.map((f) => [f.name, f.versions]));
  Object.assign(deployment, found, { allStopped: server.schedules_stopped !== null, parts: { functions: versions, chains: parts.chains } }); // the parts of the project, to say what is newer there
  $("deployment-title").textContent = name;
  $("duplicate-deployment").hidden = !startingVersion(found.versions);
  const opened = deployment;
  const debugged = debugNotice(debugIn([opened]), () => openDeployment(name, opened.tab));
  $("deployment-paused").replaceChildren(Object.keys(found.schedules).length ? stoppedNotice(server) : "", pausedNotice(pausedIn([deployment])), debugged);
  await showDeploymentTab(tab in DEPLOYMENT_TABS ? tab : "versions");
}

async function showDeploymentTab(tab) {
  deployment.tab = tab;
  setAddress(`/${project}/deployments/${deployment.name}`, `/${tab}`);
  showPage("deployment-page", `deployments/${deployment.name}`);
  const items = Object.entries(DEPLOYMENT_TABS).map(([key, label]) => ({ key, label: t(label) }));
  renderTabs($("deployment-tabs"), items, tab, queued(showDeploymentTab, false));
  for (const key of Object.keys(DEPLOYMENT_TABS)) $(`deployment-tab-${key}`).hidden = key !== tab;
  if (tab === "versions") renderDeploymentVersions();
  if (tab === "trial") await renderTrial();
  if (tab === "log") await loadDeploymentCalls();
}

const versionButton = (version, work, image, label) =>
  el("button", { onclick: queued(() => work(version), false) }, image, label);
const tryButton = (version) => versionButton(version, tryVersion, icon("run"), t("deployment.try"));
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
  const title = (...text) => el("h3", { id: "deployment-active" }, ...text);
  if (!version) {
    const address = el("p", { id: "deployment-address" }, t("deployment.no_answer", { address: deploymentAddress() }));
    return [el("header", {}, title(t("deployment.none_active"))), address];
  }
  const reason = !active ? t("deployment.no_version", { name, version }) : (active.error ?? problems.variables);
  if (!active || active.error) return [el("header", {}, title(t("deployment.stopped", { version }))), el("p", { class: "error" }, reason)];

  const names = [...Object.keys(active.functions), ...Object.keys(active.chains)];
  const stopped = Object.keys(problems.names).length;
  const state = reason || stopped === names.length
    ? [t("deployment.stopped", { version })]
    : stopped ? [t("deployment.partly_stopped", { version })] : [t("overview.in_service"), " ", versionChip("deployments", version)];
  const day = { calls: 0, errors: 0 };
  for (const [id, { calls, errors }] of Object.entries(deployment.calls)) {
    if (isChain(id)) continue; // each of its steps is already a call
    day.calls += calls;
    day.errors += errors;
  }
  const fact = (label, ...value) => el("span", {}, el("span", { class: "muted" }, `${t(label)}:`), " ", el("span", {}, ...value));
  return [
    el("header", { class: reason || stopped ? "stopped" : "" },
      title(...state), el("span", { class: "muted" }, t("deployment.created_on", { date: createdOn(active.created) })), el("span", { class: "spacer" }), debugButton(Object.keys(active.functions)), tryButton(version)),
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
  const known = inProject !== undefined;
  const newer = known && (version ? Number(inProject[0]) > Number(version) : inProject !== chains[name]);
  const label = [
    [version && versionPart(version), newer && newerPart(version && inProject[0], true)],
    version ? launchIcon(version, name in schedules) : icon("chains"),
  ];
  const kind = version ? "functions" : "chains";
  const notes = version ? [] : [t("deployment.post_only"), !known && t("deployment.gone")];
  const problem = problems.names[name];
  return el("tr", {},
    el("td", {}, known ? itemChip(`${kind}/${name}`, ...label) : chip(kind, name, label[0], { image: label[1] }), ...(name in schedules ? [] : [accessSign(deployment.public.includes(name))]),
      name in deployment.debug ? sign(icon("debug"), t("debug.on")) : ""),
    el("td", { class: "muted" }, notes.filter(Boolean).join(" · "), problem ? el("p", { class: "error" }, `${t("service.stopped")}: ${problem}`) : ""),
    el("td", {}, name in schedules ? scheduleCell(name) : address(`/${deployment.name}/${name}`)),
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

function debugButton(functions) {
  const owner = deployment;
  return el("button", { id: "debug-deployment", onclick: queued(() => setDebug(owner, functions), false) }, icon("debug"), t("debug.title"));
}

/** Asks which functions to debug, then shows the page as it is now: also if the user stopped after something had been refused. */
async function setDebug(owner, functions) {
  if (owner !== deployment) return;
  await askDebug(owner, functions);
  if (owner !== deployment) return;
  await openDeployment(owner.name);
  $("debug-deployment")?.focus();
}

/** Turns the debug on for the functions that the user ticks, with the same limits for each, and off for those no longer ticked. */
function askDebug(owner, functions) {
  const on = new Set(Object.keys(owner.debug)); // some can be of a version that was active before
  const names = [...new Set([...functions, ...on])].sort();
  const boxes = names.map((name) => el("input", { type: "checkbox", value: name, checked: on.has(name) || names.length === 1 }));
  const lasting = (count, unit) => formatNumber(count, { style: "unit", unit, unitDisplay: "long" });
  const options = [15, 60, 180, 360, 720].map((minutes) =>
    el("option", { value: String(minutes), selected: minutes === 60 }, minutes < 60 ? lasting(minutes, "minute") : lasting(minutes / 60, "hour")));
  const time = el("select", {}, ...options);
  const calls = el("input", { type: "number", min: "1", max: "500", value: "100", required: true });
  const content = [
    el("fieldset", { class: "names" }, el("legend", {}, t("sidebar.functions")),
      ...boxes.map((box) => el("label", {}, box, " ", box.value, on.has(box.value) ? el("span", { class: "hint" }, ` ${debugText(owner.debug[box.value])}`) : ""))),
    el("div", { class: "limits" }, el("label", {}, t("debug.time"), time), el("label", {}, t("debug.up_to"), calls, t("debug.calls"))),
    el("p", {}, t("debug.first_limit")),
    el("p", { class: "warnings" }, t("debug.warning")),
  ];
  const send = async () => {
    const wanted = boxes.filter((box) => box.checked).map((box) => box.value);
    if (!wanted.length && !on.size) throw new Error(t("debug.choose"));
    for (const name of wanted.filter((name) => !on.has(name))) {
      await api("PUT", deploymentPath(`/debug/${name}`), { minutes: Number(time.value), calls: Number(calls.value) });
      on.add(name); // if the next one is refused, trying again must not start this one from zero
    }
    for (const name of [...on].filter((name) => !wanted.includes(name))) {
      await api("DELETE", deploymentPath(`/debug/${name}`));
      on.delete(name);
    }
  };
  return askAndSend(t("debug.start_title", { deployment: owner.name }), content, on.size ? [t("action.save"), icon("save")] : [t("debug.start"), icon("debug")], calls, send);
}

/** What activating `after` changes, given that `before` answers now: functions and chains by name, then the variables. */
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

const SIGNS = { added: "+", removed: "−" };

/** The differences from a version, in short: what was there, then what will be. The signs say the same as the colours. */
export function changeList(changes, version) {
  const none = t("run.no_variables");
  const parts = {
    functions: ({ change, before, after }) => [change === "changed" && part("was", versionName(before)), change !== "removed" && part("now", change === "added" ? versionName(after) : `→ ${versionName(after)}`)],
    chains: ({ change }) => [change === "changed" && part("now", t("deployment.chain_change"))],
    variables: ({ before, after }) => [part("was", before ?? none), part("now", `→ ${after ?? none}`)],
  };
  const items = changes.map((change) => {
    const label = chip(change.kind, change.name ?? t("sidebar.variables"), parts[change.kind](change));
    if (change.change in SIGNS) label.prepend(part(change.change, SIGNS[change.change]), " ");
    return label;
  });
  return el("div", { class: "changes" }, ...(items.length ? items : [el("span", { class: "muted" }, t("deployment.same_as", { version }))]));
}

function versionRow({ version, error, created, ...parts }, base) {
  const contents = error ?? el("div", { class: "chips" },
    ...Object.entries(parts.functions).map(([name, number]) => chip("functions", name, [versionPart(number)])),
    ...Object.keys(parts.chains).map((name) => chip("chains", name)),
    ...(parts.variables ? [variablesChip(parts.variables)] : []));
  const compared = base && !error;
  return el("tr", {},
    el("td", {}, versionChip("deployments", version)),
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
  await leaveFor(`/${project}`);
  await showProject();
}

/** The version that already has these parts, if there is one: first of all the active one. */
export function equalVersion(versions, parts) {
  const equal = versions.filter((v) => !v.error && !differences(parts, v).length);
  return equal.find((v) => v.active) ?? equal[0];
}

/** The version from which a new one starts: the active one or, without it, the latest that can be read. */
export function startingVersion(versions) {
  const readable = versions.filter((v) => !v.error);
  return readable.find((v) => v.active) ?? readable[0];
}

/**
 * Prepares a version of a deployment that differs from the active one in a function or in a chain, and opens the page to activate it.
 * Until then nothing changes for the callers. If there is already one like that, it is used again. The user chooses first, in
 * the page that composes a version, if the deployment is a new one (`name` is null), if it has no active version, or if some of
 * the functions of the chain are not there: `used` has all of them, with their versions.
 */
export async function putIn(name, kind, item, value, used = []) {
  const { versions } = name ? await api("GET", `/deployments/${name}`) : { versions: [] };
  const base = startingVersion(versions) ?? NOTHING;
  // it can have changed since the button was shown: never back to an older version
  if (kind === "functions" && Number(base.functions[item]) > Number(value)) return await openDeployment(name);
  const missing = used.filter((f) => !Object.hasOwn(base.functions, f.name));
  const [added, unpublished] = [missing.filter((f) => f.versions.length), missing.filter((f) => !f.versions.length)];
  const parts = {
    functions: { ...base.functions, ...Object.fromEntries(added.map((f) => [f.name, f.versions[0]])) }, chains: { ...base.chains }, variables: base.variables,
  };
  parts[kind][item] = value;
  if (!base.active || missing.length) {
    const names = (functions) => functions.map((f) => f.name).join(", ");
    const notes = [
      added.length && t("compose.added", { names: names(added) }), unpublished.length && t("compose.publish_first", { names: names(unpublished) }),
    ];
    return await openCompose({ deployment: name, start: parts, note: notes.filter(Boolean).join(" ") });
  }
  let made;
  try {
    made = equalVersion(versions, parts) ?? (await api("POST", `/deployments/${name}/versions`, parts));
  } catch (e) {
    if (e.status !== 409 && e.status !== 422) throw e;
    return await openCompose({ deployment: name, start: parts, reason: e.message });
  }
  await openActivation(name, made.version);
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

/** Why the address does not answer with what the form has: then there is no command to copy. */
function whyNoCurl(version, name) {
  const { active, problems, schedules } = deployment;
  if (!active) return t("deployment.none_active");
  if (version !== active) return t("curl.other_version", { version: versionName(active) });
  if (name in schedules) return t("curl.schedule");
  const problem = problems.variables ?? problems.names[name];
  return problem ? `${t("service.stopped")}: ${problem}` : "";
}

/** For bash, zsh and fish, where a backslash between quotes counts if another one or a quote follows it. */
const forShell = (text) => `'${text.replace(/\\(?=[\\']|$)|'/g, "'\\$&'")}'`;

/** A test as a command that calls the real address. The token is never in it. `open` is for what answers without one. */
function curlCommand(test, path, open) {
  const [url, { method, headers, body }] = buildRequest(test, path);
  const how = { GET: "", HEAD: "--head " }[method] ?? `-X ${/^[A-Z]+$/.test(method) ? method : forShell(method)} `;
  const parts = [`curl ${how}${forShell(functionsOrigin() + url.slice("/api".length))}`];
  if (!open) parts.push('-H "X-LiteFunc-Token: $TOKEN"');
  if (headers["Content-Type"]) parts.push(`-H ${forShell(`Content-Type: ${headers["Content-Type"]}`)}`);
  if (typeof body === "string") parts.push(`--data-raw ${forShell(body)}`);
  for (const [name, value] of body instanceof FormData ? body : []) {
    if (typeof value === "string") parts.push(`--form-string ${forShell(`${name}=${value}`)}`);
    else {
      const file = value.name.split(/[\\/]/).at(-1); // never a path: a test can come from someone else
      const written = /[;,"]/.test(file) ? `"${file.replaceAll('"', '\\"')}"` : file;
      parts.push(`-F ${forShell(`${name}=@${written};type=${value.type || "application/octet-stream"}`)}`); // or curl guesses it from the name
    }
  }
  return parts.join(" \\\n  ");
}

async function copyCurl() {
  const chosen = await chosenTest();
  if (!chosen || $("copy-curl").ariaDisabled === "true") return;
  const { owner, id, test } = chosen;
  const open = owner.public.includes(nameOf(id));
  await navigator.clipboard.writeText(curlCommand(test, `/${owner.name}/${nameOf(id)}`, open));
  toast(t(open ? "curl.copied_open" : "curl.copied"));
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
  const label = (v) => (v.active ? `${versionName(v.version)} (${t("deployment.active")})` : versionName(v.version));
  fill("deployment-version", readable.map((v) => [v.version, label(v)]), chosen.version);

  const ids = [...Object.keys(chosen.functions).map((name) => `functions/${name}`), ...Object.keys(chosen.chains).map((name) => `chains/${name}`)];
  const id = fill("deployment-target", ids.map((key) => [key, nameOf(key)]), $("deployment-target").value);
  const reason = whyNoCurl(chosen.version, nameOf(id));
  $("copy-curl").hidden = $("no-curl").hidden = !navigator.clipboard; // only on localhost or https
  $("copy-curl").setAttribute("aria-disabled", String(Boolean(reason)));
  $("no-curl").textContent = reason;
  const { tests, settings } = await api("GET", functionPath("", id)).catch((e) => {
    if (e.status !== 404) throw e;
    return { tests: [] }; // a chain can be gone from the project: the deployment has its own copy
  });
  const wanted = deployment.trial?.id === id ? $("deployment-test").value : undefined;
  fill("deployment-test", [...tests.map(({ name }) => [name, name]), ["", t("deployment.standard_test")]], wanted);
  deployment.trial = { id, tests, settings };
}

/** The test that the form offers now, or null if there is nothing to do with it: the user has moved on, or a trial is running. */
async function chosenTest() {
  const owner = deployment;
  const isRead = () => owner.trial?.id === $("deployment-target").value;
  // what was just chosen is read first, and again if that failed: or the previous choice would run
  await queued(() => deployment !== owner || isRead() || renderTrial(), false)();
  if (deployment !== owner || owner.running || !isRead()) return null;
  const { id, tests, settings } = owner.trial;
  const saved = tests.find((test) => test.name === $("deployment-test").value);
  try {
    return { owner, id, test: saved ? readTest(saved.text) : defaultTest(id, settings ?? null) }; // a chain has none: never those of the open function
  } catch {
    throw new Error(t("test.unreadable", { name: saved.name }));
  }
}

async function runDeployment() {
  const chosen = await chosenTest();
  if (!chosen) return;
  const { owner, id, test } = chosen;
  const request = buildRequest(test, deploymentPath(`/versions/${$("deployment-version").value}/run/${nameOf(id)}`));
  clearTrial();
  const giveBack = holdFocus();
  owner.running = $("deployment-trial").disabled = true;
  $("deployment-outcome").textContent = t("action.busy");
  $("deployment-outcome").className = "muted";
  const other = (message, look = "error") => toast(t("result.other", { name: owner.name, message }), look); // the user has opened another one
  try {
    const read = await readResponse(await fetch(...request), nameOf(id), request[1].headers);
    if (!read) return;
    if (deployment !== owner) return other(read.outcome, read.ok ? "done" : "error");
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
  const [errors, only] = [$("only-deployment-errors").checked, $("only-recorded").checked];
  const [caption, empty] = only
    ? errors ? [t("deployment.log_caption_recorded_errors"), t("log.no_recorded_errors")] : [t("deployment.log_caption_recorded"), t("log.no_recorded")]
    : errors ? [t("deployment.log_caption_errors"), t("log.no_errors")] : [t("deployment.log_caption"), t("log.empty")];
  await showCalls("deployment-", deploymentPath("/calls"), {
    filters: { ...(errors && { errors: 1 }), ...(only && { recorded: 1 }) },
    caption,
    empty,
    who: (call) => {
      const chain = isChain(call.function);
      return [dotted(chip(chain ? "chains" : "functions", nameOf(call.function), [!chain && versionPart(call.version)]), launchText(call), call.token_name), versionChip("deployments", call.deployment_version)];
    },
    head: t("log.deployment"),
    open: openCall,
  });
}

/* ---------- the recording of a call ---------- */

const CALL_TABS = { messages: "debug.messages", request: "debug.request", response: "debug.response" };
/*
 * The chosen call, if it is recorded: `call`, its `messages`, the `tab` on the page and, once asked for, its `recording`. Once
 * that has been read, `test` is what repeats the request, if it is possible, and `attached` says whether there were attachments.
 */
let recorded = null;

/** The log of a call is on the page. If the call is recorded the tabs come out, and the log is the first one. */
function openCall(call) {
  recorded = call?.recorded ? { call, messages: [...$("deployment-call-log").childNodes] } : null;
  $("recording-bar").hidden = !recorded;
  showNoTest("");
  if (recorded) showCallTab("messages");
}

async function showCallTab(tab) {
  const [owner, panel] = [recorded, $("deployment-call-log")];
  owner.tab = tab;
  renderTabs($("recording-tabs"), Object.entries(CALL_TABS).map(([key, label]) => ({ key, label: t(label) })), tab, action(showCallTab));
  panel.scrollTop = 0; // where the other tab was read has nothing to do with this one
  if (tab === "messages") return panel.replaceChildren(...owner.messages);
  const [number] = owner.messages;
  panel.replaceChildren(number, el("p", { class: "muted" }, t("action.busy")));
  const parts = await readRecording(owner).then({ request: requestParts, response: responseParts }[tab], (e) => [el("p", { class: "error" }, errorText(e))]);
  if (recorded === owner && owner.tab === tab) panel.replaceChildren(number, ...parts);
}

/** It is read only once for each chosen call, even if that fails: each reading is written among the actions. */
function readRecording(owner) {
  return (owner.recording ??= api("GET", `/calls/${owner.call.id}/recording`).then((found) => {
    try {
      Object.assign(owner, { test: testFrom(found.request), attached: found.request.files.length > 0 });
    } catch (e) {
      if (recorded === owner) showNoTest(e.message);
    }
    return found;
  }, (e) => {
    if (recorded === owner) showNoTest(errorText(e), "error");
    throw e;
  }));
}

const typeOf = ({ headers }) => headers.find(([name]) => name === "content-type")?.[1];

function requestParts({ request }) {
  const { method, path, params, headers, files } = request;
  // to be read, so only what would be mistaken for something else is encoded
  const query = params.map((pair) => pair.map((text) => text.replace(/[%&+#]/g, encodeURIComponent)).join("=")).join("&");
  const type = typeOf(request);
  const attached = files.map(({ field, name, type, size }) => [field, `${name} · ${contentText(type, size)}`]);
  return [
    el("p", {}, el("strong", {}, method), ` ${path}${query && `?${query}`}`),
    ...pairsList(headers),
    ...(files.length ? [el("p", { class: "muted" }, t("debug.files")), ...pairsList(attached)] : []),
    ...bodyParts(request, type, files.length > 0 || /^\s*multipart\//i.test(type)),
  ];
}

function responseParts({ response, error }) {
  const { status, headers, size } = response;
  const own = headers.findLast(([name]) => name.toLowerCase() === "content-type"); // it wins over the type, and the caller receives only one
  const type = own ? own[1] : response.type;
  return [
    el("p", { class: status >= 400 ? "error" : "" }, `${t("log.status")}: `, el("strong", {}, String(status))),
    ...(error ? [el("p", { class: "error" }, error)] : []),
    ...pairsList([...(type && !own ? [["content-type", type]] : []), ...headers]),
    ...(error && !size ? [] : bodyParts(response, type)), // then the caller has received the error, not an empty body
  ];
}

const contentText = (type, size) => t("result.size", { type: type || t("result.no_type"), size: formatNumber(size) });

/** Names and values, as many times as they came. A value that is not there was hidden before saving it. */
const pairsList = (pairs) =>
  pairs.length ? [el("dl", {}, ...pairs.flatMap(([name, value]) => [el("dt", {}, name), el("dd", {}, value ?? part("muted", "•••", t("debug.hidden")))]))] : [];

/** The text of a body, or why there is none. `isForm` is for the forms with attachments, whose fields are elsewhere. */
function bodyParts({ body, size, cut }, type, isForm = false) {
  const notes = [];
  if (cut) notes.push(size ? t("debug.cut", { size: formatNumber(size) }) : t("debug.missing"));
  if (!size) notes.push(t("debug.empty"));
  else if (isForm) notes.push(t("debug.fields"));
  else if (body === null) notes.push(t("debug.not_text", { content: contentText(type, size) }));
  return [...notes.map((text) => el("p", { class: "muted" }, text)), ...(body ? [el("p", {}, body)] : [])];
}

/**
 * The test that repeats a recorded request, in the shape that `readTest` reads. An error, with the reason, if the function would
 * receive something else: not all of it was recorded, or the form of the tests, the browser or the engine would change it.
 */
function testFrom(request) {
  const { method, path, body, size } = request;
  const type = typeOf(request) ?? "";
  const kind = type.split(";")[0].trim().toLowerCase();
  const isForm = kind === FORM && size > 0;
  const params = [...request.params];
  const refuse = (reason) => {
    throw new Error(t("debug.no_test", { reason }));
  };
  if (request.cut) refuse(t("debug.no_test_cut"));
  if (size && body === null && !isForm) refuse(t("debug.no_test_binary"));
  if (size && ["GET", "HEAD"].includes(method)) refuse(t("debug.no_test_method", { method }));
  if (body?.includes("\r")) refuse(t("debug.no_test_lines")); // a text area makes it \n
  if (/[\r\n]|\s$|\/\.\.?(\/|$)/.test(path)) refuse(t("debug.no_test_path"));
  if (kind === "application/x-www-form-urlencoded") {
    // the engine adds the fields of the body after the parameters of the address: here they are taken away, from the last one
    for (const [name, value] of [...new URLSearchParams(`&${body}`)].reverse()) { // without & it would drop a ? at the start
      const at = params.findLastIndex((pair) => pair[0] === name);
      if (params[at]?.[1] !== value) refuse(t("debug.no_test_fields"));
      params.splice(at, 1);
    }
  }
  const written = parsePairs(formatPairs(params).replaceAll("\r", "\n"));
  const quoted = isForm && params.some(([name]) => name.includes('"')); // the browser sends %22 in its place
  if (quoted || JSON.stringify(written) !== JSON.stringify(params)) refuse(t("debug.no_test_pairs"));
  if (isForm) return { method, path, params: [], type: FORM, body: "", fields: params, files: [] };
  // a test without a type has no body: for HTTP, a body whose type nobody has said is this one
  return { method, path, params, type: type || (body ? "application/octet-stream" : ""), body: body ?? "", fields: [], files: [] };
}

/** Why the chosen call cannot become a test: then the button is off. It can still have the focus, or nobody would hear the reason. */
function showNoTest(reason, look = "muted") {
  $("save-recording").setAttribute("aria-disabled", String(Boolean(reason)));
  $("no-test").className = look;
  $("no-test").textContent = reason;
}

async function saveAsTest() {
  const owner = recorded;
  if (owner.saving) return; // pressed twice: Enter in the dialog also presses the button again
  owner.saving = true;
  await readRecording(owner).catch(() => {}); // it has already said why
  const isThere = () => recorded === owner && $("save-recording").checkVisibility(); // or the user has moved on
  await queued(() => owner.test && isThere() && askTest(owner), false)();
  owner.saving = false;
}

/** Saves a recorded request among the tests of its function, with the name that the user chooses, and opens it there. */
async function askTest({ call, test, attached }) {
  const id = `functions/${call.function}`;
  const { tests } = await api("GET", functionPath("", id));
  const field = el("input", { required: true, pattern: ".*\\S.*", maxlength: "60", autocomplete: "off", spellcheck: "false", value: freeTestName(test.method, tests) });
  const content = [
    el("p", { class: "warnings" }, t("debug.save_test_warning")),
    ...(attached ? [el("p", {}, t("debug.save_test_files"))] : []),
    el("label", {}, t("name.label"), field),
  ];
  const text = JSON.stringify(test, null, 2);
  let saved;
  const send = async () => {
    const name = field.value.trim();
    if (name.includes("/")) throw new Error(t("test.slash"));
    const { fingerprint } = await api("PUT", functionPath(`/tests/${encodeURIComponent(name)}`, id), { text, fingerprint: null }).catch((e) => {
      throw e.status === 409 ? new Error(t("test.replace_text", { name })) : e;
    });
    saved = { name, text, fingerprint };
  };
  if (!(await askAndSend(t("debug.save_test_title", { name: call.function }), content, [t("action.save"), icon("save")], field, send))) return;
  toast(t("debug.test_saved", { name: saved.name }));
  await openTest(id, saved);
}

async function deleteRecordings() {
  if (!recorded) return; // Enter pressed twice in the dialog also presses the button again
  const { deployment: name, function: item } = recorded.call;
  const buttons = [["ok", t("action.delete"), icon("delete")]];
  if (!(await ask(t("debug.delete_title", { name: item, deployment: name }), el("p", {}, t("debug.delete_text")), buttons))) return;
  await api("DELETE", `/deployments/${name}/debug/${item}/recordings`);
  await openDeployment(name, "log");
  $("deployment-call-log").focus(); // the button is gone
}

/* ---------- commands ---------- */

export function connectPages() {
  const commands = {
    "new-version": () => openCompose({ deployment: deployment.name }), "duplicate-deployment": () => openCompose({ source: deployment.name }), "delete-deployment": deleteDeployment, "delete-recordings": deleteRecordings,
    "refresh-deployment-log": () => openDeployment(deployment.name, "log"), // with the notice, which counts the calls
  };
  for (const [id, work] of Object.entries(commands)) $(id).onclick = queued(() => work(), false);
  $("save-recording").onclick = action(saveAsTest);
  $("run-deployment").onclick = action(runDeployment);
  $("copy-curl").onclick = action(copyCurl);
  for (const id of ["deployment-version", "deployment-target"]) $(id).onchange = queued(() => (clearTrial(), renderTrial()), false);
  $("deployment-test").onchange = clearTrial;
  $("only-deployment-errors").onchange = $("only-recorded").onchange = queued(loadDeploymentCalls, false);
  $("deployment-log-until").onchange = queued(({ target }) => !target.validity.rangeUnderflow && loadDeploymentCalls(), false);
}
