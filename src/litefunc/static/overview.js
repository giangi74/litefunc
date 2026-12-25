/** The page with all the projects, and the one of a project: what they contain and what is in service. */

import {
  $, address, api, callsText, contentsText, el, errorText, icon, link, openProject, project, queued, serviceChips, showPage, t, variablesChip,
} from "./console.js";

const PARTS = {
  deployments: ({ name, active, functions, chains, variables, problem, calls, errors }) => [
    [link(`deployments/${name}`), ...(problem ? [el("p", { class: "error" }, `${t("service.stopped")}: ${problem}`)] : [])],
    active ?? muted("run.no_variables"),
    functions ? contentsText(functions, chains) : muted("overview.nothing"),
    functions ? (variables ? variablesChip(variables) : muted("run.no_variables")) : muted("overview.nothing"),
    active ? callsText({ calls, errors }) : muted("overview.nothing"),
    active ? address(`/${name}/`) : muted("service.stopped"),
  ],
  functions: ({ name, tags, latest, deployments }) => [
    [link(`functions/${name}`), ...tags.map((tag) => el("span", { class: "tag" }, tag))],
    latest ?? muted("header.never"),
    inService(serviceChips(deployments, latest)),
  ],
  chains: ({ name, steps, error, deployments }) => [
    link(`chains/${name}`),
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

/** The projects or, without any, the first steps. */
export async function showHome() {
  let found = [];
  let failure;
  try {
    found = await api("GET", "/home");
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
  if (!project) return await showHome();
  const wanted = project;
  let found, failure;
  try {
    found = await api("GET", `/projects/${project}/overview`);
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
