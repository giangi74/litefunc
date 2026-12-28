/** The page with all the projects, and the one of a project: what they contain and what is in service. */

import {
  $, address, api, callsText, canLeavePage, contentsText, el, errorText, icon, launchIcon, link, openProject, openSign, project, queued, readServer, serviceChips, showPage, t, variablesChip,
} from "./console.js";
import { createdOn } from "./deployments.js";
import { showSettings } from "./settings.js";

const PARTS = {
  deployments: ({ name, active, functions, chains, variables, problem, calls, errors }) => [
    [link(`deployments/${name}`), ...(problem ? [el("p", { class: "error" }, `${t("service.stopped")}: ${problem}`)] : [])],
    active ?? muted("run.no_variables"),
    functions ? contentsText(functions, chains) : muted("overview.nothing"),
    functions ? (variables ? variablesChip(variables) : muted("run.no_variables")) : muted("overview.nothing"),
    active ? callsText({ calls, errors }) : muted("overview.nothing"),
    active ? address(`/${name}/`) : muted("service.stopped"),
  ],
  functions: ({ name, tags, latest, scheduled, public: open, deployments }) => [
    [el("span", { class: "what functions" }, launchIcon(scheduled), link(`functions/${name}`)), ...tags.map((tag) => el("span", { class: "tag" }, tag)), ...(open ? [openSign()] : [])],
    latest ?? muted("header.never"),
    inService(serviceChips(deployments, latest)),
  ],
  chains: ({ name, steps, error, public: open, deployments }) => [
    [link(`chains/${name}`), ...(open ? [openSign()] : [])],
    error ? el("p", { class: "error" }, error) : steps.join(" → "),
    inService(serviceChips(deployments)),
  ],
  variables: ({ name, count, error, used, deployments }) => [
    link(`variables/${name}`),
    error ? el("p", { class: "error" }, error) : String(count),
    inService(serviceChips(deployments), used ? "overview.not_active" : "overview.no"),
  ],
};

const muted = (key) => el("span", { class: "muted" }, t(key));
const inService = (chips, otherwise = "overview.no") => (chips.length ? el("div", { class: "chips" }, ...chips) : muted(otherwise));

/** The functions stopped in some deployments, as `pausedNotice` wants them. `of` is the project, if it is not the open one. */
export const pausedIn = (deployments, of) =>
  deployments.flatMap(({ name: deployment, paused }) => Object.entries(paused).map(([name, since]) => ({ project: of, deployment, name, since })));

/** The warning that something scheduled is not running. Each name opens its deployment, where it can start again. */
export function pausedNotice(items) {
  if (!items.length) return "";
  const line = ({ project: of, deployment, name, since }) => {
    const open = queued(() => openProject(of ?? project, `deployments/${deployment}`), false);
    const when = since ? t("paused.since", { date: createdOn(since) }) : t("paused.unreadable");
    return el("li", {}, el("button", { class: "quiet link", onclick: open }, name), ` · ${[of, deployment, when].filter(Boolean).join(" · ")}`);
  };
  return el("div", { class: "warnings", role: "note" }, el("h3", {}, icon("pause"), t("paused.title")), el("ul", {}, ...items.map(line)));
}

/** The warning that no schedule starts, from what the service says about itself. */
export function stoppedNotice({ schedules_stopped: since, settings_error: reason }) {
  if (since === null) return "";
  const text = reason ? t("options.unreadable", { reason }) : since ? t("paused.since", { date: createdOn(since) }) : "";
  const open = el("button", { class: "quiet link", onclick: queued(showSettings, false) }, t("server.title"));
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
  showPage("home-page");
  history.replaceState(null, "", location.pathname);
  $("home-error").textContent = failure ? errorText(failure) : "";
  $("home-list").hidden = !found.length; // never old data as if they were current
  $("home-start").hidden = Boolean(failure) || found.length > 0;
  $("home-new-project").hidden = !$("home-start").hidden; // the first step has its own
  $("home-projects").replaceChildren(...found.map(homeRow));
  $("home-paused").replaceChildren(server ? stoppedNotice(server) : "", pausedNotice(found.flatMap(({ name, deployments }) => pausedIn(deployments ?? [], name))));
}

function homeRow({ name, error, functions, chains, variables, deployments, calls, errors }) {
  const open = el("td", {}, el("button", { class: "quiet link", onclick: queued(() => openProject(name), false) }, name));
  if (error) return el("tr", {}, open, el("td", { colSpan: 3, class: "error" }, error));
  const chips = deployments.map(({ name: deployment, version, problem }) =>
    el("button", { class: "chip deployments", ...(problem && { title: problem }), onclick: queued(() => openProject(name, `deployments/${deployment}`), false) },
      icon("deployments"), `${[deployment, version].filter(Boolean).join(" ")}${problem ? ` · ${t("service.stopped")}` : ""}`));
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
  showPage("project-page");
  $("project-title").textContent = project;
  history.replaceState(null, "", `#/${project}`);
  $("overview-error").textContent = failure ? errorText(failure) : "";
  $("start").hidden = $("overview").hidden = true; // never old data as if they were current
  // shortcut: it looks at the drafts, not at what is in service; if they differ, Home and the page of the deployment say it
  const scheduled = found?.functions.some((f) => f.scheduled);
  $("overview-paused").replaceChildren(scheduled ? stoppedNotice(server) : "", pausedNotice(pausedIn(found?.deployments ?? [])));
  if (!found) return;
  for (const [part, cells] of Object.entries(PARTS)) {
    $(`overview-${part}-count`).textContent = found[part].length;
    $(`overview-${part}`).replaceChildren(...found[part].map((item) => el("tr", {}, ...cells(item).map((cell) => el("td", {}, ...[cell].flat())))));
    const columns = $(`overview-${part}`).previousElementSibling.rows[0].cells.length;
    if (!found[part].length) $(`overview-${part}`).replaceChildren(el("tr", {}, el("td", { colSpan: columns }, muted("overview.none"))));
  }
  const empty = Object.keys(PARTS).every((part) => !found[part].length);
  $("start").hidden = !empty;
  $("overview").hidden = empty;
}
