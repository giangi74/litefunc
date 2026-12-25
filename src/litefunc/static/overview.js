/** The page of a project: what it contains and what is in service. */

import { $, address, api, callsText, contentsText, el, errorText, link, project, serviceChips, showPage, t, variablesChip } from "./console.js";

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

export async function showProject() {
  const wanted = project;
  let found, failure;
  try {
    found = project && (await api("GET", `/projects/${project}/overview`));
  } catch (e) {
    if (e.status === 401) throw e; // after the login what is open now comes back
    failure = e;
  }
  if (wanted !== project) return;
  showPage(project ? "project-page" : "empty");
  $("project-title").textContent = project;
  history.replaceState(null, "", project ? `#/${project}` : location.pathname);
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
