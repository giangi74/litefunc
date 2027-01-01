/** The page with all the projects, and the one of a project: what they contain and what is in service. */

import {
  $, accessSign, address, api, callsText, canLeavePage, chip, contentsText, countText, el, errorText, formatDate, icon, itemChip, launchIcon, notIsolated, part, project, queued, readServer, serviceChips, setAddress, showPage, stoppedPart, t, variablesChip, versionName, versionPart,
} from "./console.js";
import { createdOn } from "./deployments.js";

/** The active version of a deployment, in its label. */
const activePart = (version, problem) => versionPart(version, t(problem ? "deployment.stopped" : "deployment.in_service", { version }));

const PARTS = {
  deployments: ({ name, active, functions, chains, variables, problem, calls, errors }) => [
    [itemChip(`deployments/${name}`, [active ? activePart(active, problem) : part("none", t("deployment.none_active"))]), ...(problem ? [el("p", { class: "error" }, `${t("service.stopped")}: ${problem}`)] : [])],
    functions ? contentsText(functions, chains) : muted("overview.nothing"),
    functions ? (variables ? variablesChip(variables) : muted("run.no_variables")) : muted("overview.nothing"),
    active ? callsText({ calls, errors }) : muted("overview.nothing"),
    active ? address(`/${name}/`) : muted("service.stopped"),
  ],
  functions: ({ name, tags, latest, scheduled, public: open, deployments }) => [
    [
      itemChip(`functions/${name}`, [latest ? versionPart(latest, `${t("header.latest")}: ${versionName(latest)}`) : part("none", t("header.never"))], launchIcon(latest, scheduled)),
      ...(!latest || scheduled ? [] : [accessSign(open)]), ...tags.map((tag) => el("span", { class: "tag" }, tag)),
    ],
    inService(serviceChips(deployments, latest, open)),
  ],
  chains: ({ name, steps, error, public: open, deployments }) => [
    [itemChip(`chains/${name}`), ...(error ? [] : [accessSign(open)])],
    error ? el("p", { class: "error" }, error) : steps.join(" → "),
    inService(serviceChips(deployments, null, open)),
  ],
  variables: ({ name, count, members, error, used, deployments }, { groups }) => [
    variablesChip(name),
    ...(groups.length ? [members.length ? members.join(" → ") : muted("overview.nothing")] : []),
    error ? el("p", { class: "error" }, error) : members.length ? el("span", { title: t("overview.count_hint") }, count) : String(count),
    inService(serviceChips(deployments), used ? "overview.not_active" : "overview.no"),
  ],
};

const muted = (key) => el("span", { class: "muted" }, t(key));
const inService = (chips, otherwise = "overview.no") => (chips.length ? el("div", { class: "chips" }, ...chips) : muted(otherwise));

/** The functions stopped in some deployments, as `pausedNotice` wants them. `of` is the project, if it is not the open one. */
export const pausedIn = (deployments, of) =>
  deployments.flatMap(({ name: deployment, paused }) => Object.entries(paused).map(([name, since]) => ({ project: of, deployment, name, since })));

/** A warning about some functions. Each name opens its deployment; `about` gives what there is to say, and to press. */
function functionsNotice(image, title, items, about) {
  if (!items.length) return "";
  const line = (item) => {
    const { project: of, deployment, name } = item;
    const [text, ...others] = about(item);
    return el("li", {}, el("a", { class: "place quiet link", href: `#/${of ?? project}/deployments/${deployment}` }, name), ` · ${[of, deployment, text].filter(Boolean).join(" · ")}`, ...others);
  };
  return el("div", { class: "warnings", role: "note" }, el("h3", {}, image, title), el("ul", {}, ...items.map(line)));
}

/** The warning that something scheduled is not running. In its deployment it can start again. */
export const pausedNotice = (items) =>
  functionsNotice(icon("pause"), t("paused.title"), items, ({ since }) => [since ? t("paused.since", { date: createdOn(since) }) : t("paused.unreadable")]);

/** The functions being debugged in some deployments, as `debugNotice` wants them. `of` is as above. */
export const debugIn = (deployments, of) =>
  deployments.flatMap(({ name: deployment, debug }) => Object.entries(debug).map(([name, limits]) => ({ project: of, deployment, name, ...limits })));

/** Until when a debug lasts, and how many calls it has recorded. */
export function debugText({ until, calls, recorded }) {
  const [date, today] = [until, Date.now() / 1000].map((seconds) => formatDate(seconds, { dateStyle: "short" }));
  const end = t(date === today ? "debug.until" : "debug.until_day", { time: formatDate(until, { timeStyle: "short" }), date });
  return `${end} · ${t("debug.count", { count: countText("calls", recorded), calls })}`;
}

/** The warning that the calls of some functions are being recorded, with a button to stop. `refresh` opens the same page again. */
export const debugNotice = (items, refresh) =>
  functionsNotice(icon("debug"), t("debug.on"), items, ({ deployment, name, ...limits }) => {
    const stop = queued(async () => {
      if (!button.isConnected) return; // pressed twice
      await api("DELETE", `/deployments/${deployment}/debug/${name}`);
      await refresh();
      const page = document.querySelector("main:not([hidden])");
      page.tabIndex = -1;
      page.focus(); // the button is gone
    }, false);
    const button = el("button", { "aria-label": `${t("debug.stop")} ${name} · ${deployment}`, onclick: stop }, icon("cancel"), t("debug.stop_short"));
    return [`${debugText(limits)} `, button];
  });

/** The warning that the engine is stopped. `since` is its last sign of life, 0 if there has never been one, null if it is running. */
export function silentNotice(since, ...more) {
  if (since === null) return "";
  const text = since ? t("engine.silent_since", { date: formatDate(since) }) : t("engine.never");
  return el("div", { class: "warnings", role: "note" }, el("h3", {}, icon("warning"), t("engine.silent")), el("p", {}, text, ...more));
}

/** The warning that no schedule starts, from what the service says about itself. */
export function stoppedNotice({ schedules_stopped: since, settings_error: reason }) {
  if (since === null) return "";
  const text = reason ? t("options.unreadable", { reason }) : since ? t("paused.since", { date: createdOn(since) }) : "";
  const open = el("a", { class: "place quiet link", href: "#settings" }, t("server.title"));
  return el("div", { class: "warnings", role: "note" }, el("h3", {}, icon("pause"), t("schedules.all_stopped")), el("p", {}, text, text && " · ", open));
}

/** The projects or, without any, the first steps. */
export async function showHome() {
  if (!(await canLeavePage())) return;
  let found = [];
  let server, failure;
  try {
    [found, server] = await Promise.all([api("GET", "/home"), readServer()]);
  } catch (e) {
    if (e.status === 401) throw e; // after the login what is open now comes back
    failure = e;
  }
  setAddress("/");
  showPage("home-page");
  $("home-error").textContent = failure ? errorText(failure) : "";
  $("home-isolation").hidden = !server || server.isolation.active;
  $("home-isolation-text").textContent = $("home-isolation").hidden ? "" : notIsolated(server.isolation.reason);
  $("home-silent").replaceChildren(server ? silentNotice(server.engine_silent, " · ", el("a", { class: "place quiet link", href: "#monitor" }, t("monitor.title"))) : "");
  $("home-list").hidden = !found.length; // never old data as if they were current
  $("home-start").hidden = Boolean(failure) || found.length > 0;
  $("home-new-project").hidden = !$("home-start").hidden; // the first step has its own
  $("home-projects").replaceChildren(...found.map(homeRow));
  const everywhere = (items) => found.flatMap(({ name, deployments }) => items(deployments ?? [], name));
  $("home-paused").replaceChildren(server ? stoppedNotice(server) : "", pausedNotice(everywhere(pausedIn)), debugNotice(everywhere(debugIn), showHome));
}

function homeRow({ name, error, functions, chains, variables, deployments, calls, errors }) {
  const open = el("td", {}, el("a", { class: "place quiet link", href: `#/${name}` }, name));
  if (error) return el("tr", {}, open, el("td", { colSpan: 3, class: "error" }, error));
  const chips = deployments.map(({ name: deployment, version, problem }) =>
    Object.assign(chip("deployments", deployment, [version && activePart(version, problem), problem && stoppedPart()], { href: `#/${name}/deployments/${deployment}` }), problem && { title: problem }));
  const empty = !functions && !chains && !variables;
  return el("tr", {}, open,
    el("td", {}, chips.length ? el("div", { class: "chips" }, ...chips) : muted("overview.none")),
    el("td", {}, empty ? muted("home.empty") : contentsText(functions, chains)),
    el("td", {}, ...(chips.length ? callsText({ calls, errors }) : [muted("overview.nothing")])));
}

export async function showProject() {
  if (!(await canLeavePage())) return;
  if (!project) return await showHome();
  const wanted = project;
  let found, server, failure;
  try {
    [found, server] = await Promise.all([api("GET", `/projects/${project}/overview`), readServer()]);
  } catch (e) {
    if (e.status === 401) throw e; // after the login what is open now comes back
    failure = e;
  }
  if (wanted !== project) return;
  setAddress(`/${project}`);
  showPage("project-page");
  $("project-title").textContent = project;
  $("overview-error").textContent = failure ? errorText(failure) : "";
  $("start").hidden = $("overview").hidden = true; // never old data as if they were current
  // shortcut: it looks at the latest versions, not at what is in service; if they differ, Home and the page of the deployment say it
  const scheduled = found?.functions.some((f) => f.scheduled);
  $("overview-paused").replaceChildren(scheduled ? stoppedNotice(server) : "", pausedNotice(pausedIn(found?.deployments ?? [])));
  if (!found) return;
  found.variables.unshift(...found.groups); // in the same table, first as in the sidebar
  $("overview-members").hidden = !found.groups.length;
  for (const [part, cells] of Object.entries(PARTS)) {
    $(`overview-${part}-count`).textContent = found[part].length;
    $(`overview-${part}`).replaceChildren(...found[part].map((item) => el("tr", {}, ...cells(item, found).map((cell) => el("td", {}, ...[cell].flat())))));
    const columns = $(`overview-${part}`).previousElementSibling.rows[0].cells.length;
    if (!found[part].length) $(`overview-${part}`).replaceChildren(el("tr", {}, el("td", { colSpan: columns }, muted("overview.none"))));
  }
  const empty = Object.keys(PARTS).every((part) => !found[part].length);
  $("start").hidden = !empty;
  $("overview").hidden = empty;
}
