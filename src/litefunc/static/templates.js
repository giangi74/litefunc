/**
 * The page of the templates of functions: the built-in ones and the saved ones, which can be deleted.
 * This module and console.js import each other: use what is imported only inside functions.
 */
import { $, api, ask, canLeavePage, el, errorText, icon, queued, showPage, t } from "./console.js";

export async function showTemplates() {
  if (!(await canLeavePage())) return;
  let found = [];
  let failure;
  try {
    found = await api("GET", "/templates");
  } catch (e) {
    if (e.status === 401) throw e; // after the login what is open now comes back
    failure = e;
  }
  showPage("templates");
  history.replaceState(null, "", "#templates");
  const own = found.filter((template) => !template.builtin);
  $("templates-error").textContent = failure ? errorText(failure) : "";
  $("template-list").hidden = Boolean(failure);
  $("own-templates").hidden = !own.length;
  $("no-templates").hidden = own.length > 0;
  $("template-rows-builtin").replaceChildren(...found.filter((template) => template.builtin).map((template) => templateRow(template)));
  $("template-rows-own").replaceChildren(...own.map((template, i) => templateRow(template, deleteButton(template, i))));
}

const templateRow = ({ title, description }, ...buttons) =>
  el("tr", {}, el("th", { scope: "row" }, title), el("td", {}, description), ...buttons.map((button) => el("td", {}, button)));

const deleteButton = ({ name }, index) =>
  el("button", { type: "button", "aria-label": t("templates.delete_label", { name }), onclick: queued(() => deleteTemplate(name, index), false) },
    icon("delete"), t("action.delete"));

async function deleteTemplate(name, index) {
  const content = el("p", {}, t("templates.delete_text"));
  if (!(await ask(t("templates.delete_title", { name }), content, [["ok", t("action.delete"), icon("delete")]]))) return;
  try {
    await api("DELETE", `/templates/${name}`);
  } finally {
    await showTemplates(); // also when it was already deleted elsewhere
    const left = $("template-rows-own").querySelectorAll("button");
    (left[Math.min(index, left.length - 1)] ?? [$("open-templates"), $("server-toggle")].find((button) => button.checkVisibility())).focus();
  }
}

export function connectTemplates() {
  $("open-templates").onclick = queued(showTemplates, false);
}
