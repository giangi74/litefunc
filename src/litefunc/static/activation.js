/** The page to read before activating a version of a deployment: activating changes at once what answers to the callers. */

import {
  $, action, api, callsText, canLeavePage, chip, contentsText, diffFile, el, formatDate, functionsOrigin, leaveFor, part, project, queued, setAddress, showPage, t, toast, variablesChip, versionName, versionPart,
} from "./console.js";
import { createdOn, differences, openDeployment, tryVersion } from "./deployments.js";
import { cronText } from "./schedule.js";

export const NOTHING = { functions: {}, chains: {}, variables: null }; // what answers without an active version
const logName = ({ kind, name }) => (kind === "chains" ? `chains/${name}` : name);
const muted = (text) => el("span", { class: "muted" }, text);

/** Makes again the changes that are open: after a change of theme they would keep the old colours. */
export function drawChanges() {
  for (const box of document.querySelectorAll("#activation-changes .diff")) {
    box.replaceChildren();
    box.parentElement.dispatchEvent(new Event("toggle"));
  }
}

const placeOf = (name) => `/${project}/deployments/${name}`;

/** `created` if it has just been: Back must lead to the deployment, not to the form already sent. */
export async function openActivation(name, version, created = false) {
  if (!(await canLeavePage())) return;
  const found = await api("GET", `/deployments/${name}`);
  const next = found.versions.find((v) => v.version === version);
  if (!next || next.error || next.active) return await openDeployment(name);
  const about = await api("GET", `/deployments/${name}/versions/${version}/activation`);
  const now = found.versions.find((v) => v.active);
  const readable = now && !now.error ? now : null;
  const changes = differences(readable ?? NOTHING, next);

  if (created) {
    await leaveFor(placeOf(name));
    setAddress(placeOf(name), "/versions");
  }
  setAddress(`${placeOf(name)}/activate/${version}`);
  showPage("activation-page", `deployments/${name}`);
  $("activation-name").textContent = name;
  $("activation-title").textContent = t("activation.title", { version });
  $("activation-now").replaceChildren(...nowPanel(found, now));
  $("activation-next").replaceChildren(...panel("activation.after", next));

  const problems = reasons(about.problems);
  const stuck = Object.entries(about.required).filter(([, { strict }]) => strict);
  const refusal = next.variables ? "deployment.lacking" : "deployment.lacking_no_variables";
  const warnings = [
    ...problems.map((reason) => t("activation.cannot_answer", { reason })),
    ...stuck.map(([name, { names }]) => t(refusal, { name, names: names.join(", "), where: next.variables })),
    ...listWarnings(found, about, changes, next),
  ];
  $("activation-warnings").hidden = !warnings.length;
  $("activation-warnings").lastElementChild.replaceChildren(...warnings.map((text) => el("li", {}, ...[text].flat())));

  const items = readable ? changes : changes.filter((c) => c.kind !== "variables"); // the panel says which ones
  $("activation-trials").textContent = t("activation.trial", { version });
  $("activation-table").hidden = !items.length;
  $("activation-changes").replaceChildren(...items.flatMap((change) => changeRows(change, found, about)));
  const changed = new Set(changes.map(({ kind, name }) => `${kind}/${name}`));
  const same = ["functions", "chains"].flatMap((kind) =>
    Object.keys(next[kind]).filter((item) => !changed.has(`${kind}/${item}`)).map((item) => chip(kind, item, [kind === "functions" && versionPart(next.functions[item])])));
  if (readable?.variables && readable.variables === next.variables) same.push(variablesChip(next.variables));
  $("activation-same").replaceChildren(...(!items.length ? [t("activation.nothing", { version: now?.version })] : same.length ? [t("activation.same"), ...same.flatMap((label) => [" ", label])] : []));

  $("activation-back").textContent = found.active ? t("activation.back", { version: found.active }) : "";
  $("activation-cancel").onclick = queued(async () => {
    await leaveFor(placeOf(name));
    await openDeployment(name);
  }, false);
  $("activation-try").lastElementChild.textContent = t("activation.try", { version });
  $("activation-try").onclick = queued(async () => {
    await openDeployment(name, "trial");
    await tryVersion(version);
  }, false);
  $("activation-confirm").lastElementChild.textContent = t("activation.confirm", { version });
  $("activation-confirm").disabled = problems.length + stuck.length > 0;
  $("activation-confirm").onclick = queued(() => activate(name, version, found.active), false);
}

/** `active` is the version that the page showed as active: if it is no longer that one, the service refuses. */
async function activate(name, version, active) {
  const button = $("activation-confirm");
  button.disabled = true;
  try {
    await api("POST", `/deployments/${name}/activate`, { version, active });
  } catch (e) {
    button.disabled = false;
    if ([404, 409, 422].includes(e.status)) await openActivation(name, version); // what was read no longer holds
    throw e;
  }
  await leaveFor(placeOf(name));
  await openDeployment(name);
  toast(t("deployment.activated", { name, version }));
}

const reasons = ({ variables, names }) => (variables ? [variables] : Object.entries(names).map(([name, reason]) => `${name}: ${reason}`));

function panel(title, { version, created, functions, chains, variables }, problem = null) {
  return [
    el("p", { class: "muted" }, t(title)),
    el("h3", {}, versionName(version)),
    ...(problem ? [el("p", { class: "error" }, `${t("service.stopped")}: ${problem}`)] : []),
    el("p", {}, t("deployment.created_on", { date: createdOn(created) })),
    el("p", {}, contentsText(Object.keys(functions).length, Object.keys(chains).length)),
    el("p", {}, `${t("sidebar.variables")}: `, variables ? variablesChip(variables) : t("run.no_variables")),
  ];
}

function nowPanel({ name, active, problems }, now) {
  if (now && !now.error) return panel("activation.now", now, reasons(problems).join("; "));
  const address = `${functionsOrigin()}/${name}/`;
  const text = active
    ? el("p", { class: "error" }, `${t("service.stopped")}: ${now?.error ?? t("deployment.no_version", { name, version: active })}`)
    : el("p", {}, t("activation.no_answer", { address }));
  return [el("p", { class: "muted" }, t("activation.now")), el("h3", {}, active ?? t("run.no_variables")), text];
}

function listWarnings({ name: deployment, calls }, { missing, required, trials, schedules: { before, after }, paused, public: open }, changes, next) {
  const names = (items) => items.map((c) => c.name).join(", ");
  const gone = (c) => c.change === "removed" && !(c.name in next.functions) && !(c.name in next.chains);
  // a function that starts by itself has no address
  const stopped = changes.filter((c) => !(c.name in before) && (gone(c) || (c.change === "changed" && c.kind === "functions" && c.name in after)));
  const opened = open.after.filter((name) => !open.before.includes(name));
  // what disappears or starts by itself from now on has its own warning
  const closed = open.before.filter((name) => !open.after.includes(name) && (name in next.functions || name in next.chains) && !(name in after));
  const address = (name) => el("strong", {}, `/${deployment}/${name}`);
  const when = ({ timezone, times }) => `${times.map(({ cron }) => cronText(cron)).join("; ")} (${timezone})`;
  const starting = Object.keys(after).filter((name) => !(name in paused) && !(name in before && when(before[name]) === when(after[name])));
  const older = changes.filter((c) => c.kind === "functions" && c.change === "changed" && Number(c.after) < Number(c.before));
  const checked = changes.filter((c) => c.kind !== "variables" && c.change !== "removed");
  const never = checked.filter((c) => !trials[logName(c)]);
  const failed = checked.filter((c) => trials[logName(c)]?.status >= 400);
  return [
    ...stopped.map((c) => [
      address(c.name), ` ${t("activation.stops")} ${t("overview.day")}: `, ...callsText(calls[logName(c)] ?? { calls: 0, errors: 0 }), ".",
    ]),
    ...opened.map((name) => [address(name), ` ${t("activation.opens")}`]),
    ...closed.map((name) => [address(name), ` ${t("activation.closes")}`]),
    ...starting.map((name) => t("activation.starts", { name, times: when(after[name]) })),
    ...Object.keys(before).filter((name) => !(name in after)).map((name) => t("activation.no_schedule", { name })),
    ...Object.keys(paused).map((name) => t("activation.still_paused", { name })),
    ...older.map(({ name, before, after }) => t("activation.older", { name, before, after })),
    ...(missing.length ? [t("activation.missing", { names: missing.join(", ") })] : []),
    ...Object.entries(required).filter(([, { strict }]) => !strict).map(([name, { names }]) => t("variables.lacking", { name, names: names.join(", ") })),
    ...(never.length ? [t("activation.never_tried", { names: names(never) })] : []),
    ...(failed.length ? [t("activation.failed", { names: names(failed) })] : []),
  ];
}

const CHANGES = { added: "activation.added", removed: "activation.removed", changed: "activation.changed" };

/** What changes for a function, a chain or the variables. Below, closed until asked for, the changed lines. */
function changeRows(change, { calls }, { trials, steps, chains }) {
  const { kind, name, before, after } = change;
  const nothing = muted(t("overview.nothing"));
  const value = (side, content) => {
    if (content === null) return kind === "variables" ? muted(t("run.no_variables")) : nothing.cloneNode(true);
    if (kind === "chains") return steps[side][name]?.join(" → ") ?? nothing.cloneNode(true);
    return el("span", { class: `chip ${kind}` }, part(side === "before" ? "was" : "now", kind === "functions" ? versionName(content) : content));
  };
  const trial = trials[logName(change)];
  const outcome = trial && `${trial.status < 400 ? t("result.ok") : t("result.failed")} ${trial.status}`;
  const tried = kind === "variables" || change.change === "removed"
    ? nothing.cloneNode(true)
    : trial ? [el("span", { class: trial.status < 400 ? "" : "error" }, outcome), `, ${formatDate(trial.start)}`] : muted(t("activation.no_trial"));
  const counted = kind === "variables" || change.change === "added" ? [nothing.cloneNode(true)] : callsText(calls[logName(change)] ?? { calls: 0, errors: 0 });
  const row = el("tr", {},
    el("td", {}, chip(kind, name ?? t("sidebar.variables"))),
    el("td", {}, el("span", { class: `change ${change.change}` }, t(CHANGES[change.change]))),
    el("td", {}, value("before", before)),
    el("td", {}, value("after", after)),
    el("td", {}, ...counted),
    el("td", {}, ...[tried].flat()),
  );
  if (kind === "variables" || change.change !== "changed") return [row];

  const box = el("div", { class: "diff" });
  const read = action(async () => {
    if (!details.open || box.childElementCount) return;
    const files = kind === "chains" ? [chains[name]] : await api("GET", `/projects/${project}/functions/${name}/diff/${before}/${after}`);
    box.replaceChildren(...(files.length ? await Promise.all(files.map(diffFile)) : [muted(t("diff.same", { before: versionName(before), after: versionName(after) }))]));
  });
  const details = el("details", { ontoggle: read }, el("summary", {}, t("activation.see")), box);
  return [row, el("tr", { class: "more" }, el("td", { colSpan: 6 }, details))];
}
