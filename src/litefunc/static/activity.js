/**
 * The page Activity: which token did what, the latest first.
 * This module and console.js import each other: use what is imported only inside functions.
 */
import { $, api, canLeavePage, el, errorText, formatDate, queued, redraw, setAddress, showPage, t } from "./console.js";

let oldest; // the time of the last row: the earlier ones come before it, also if new ones arrive

/** The latest 100 actions that the filters let through, or the latest 100 before a time. */
async function read(before) {
  const query = new URLSearchParams();
  for (const name of ["kind", "project", "token"]) {
    const { value } = $(`activity-${name}`);
    if (value) query.set(name, value);
  }
  if ($("activity-minor").checked) query.set("minor", "1");
  if (before) query.set("before", before);
  return await api("GET", `/actions?${query}`);
}

export async function showActivity() {
  if (!(await canLeavePage())) return;
  let found, failure;
  try {
    found = await read();
  } catch (e) {
    if (e.status === 401) throw e; // after the login what is open now comes back
    failure = e;
  }
  setAddress("activity");
  showPage("activity");
  $("activity-error").textContent = failure ? errorText(failure) : "";
  $("action-list").hidden = !found;
  $("activity-damaged").hidden = !found?.damaged;
  $("more-actions").hidden = !found?.more;
  if (!found) return;
  $("activity-damaged").textContent = t("activity.damaged", { count: found.damaged });
  fillFilter($("activity-project"), found.projects.map((name) => [name, name]));
  fillFilter($("activity-token"), found.tokens.map(({ id, name }) => [id, id === "terminal" ? t("activity.terminal") : `${name} (${id})`]));
  $("action-rows").replaceChildren();
  addRows(found.actions);
  if (!found.actions.length) $("action-rows").append(el("tr", {}, el("td", { colSpan: 5, class: "muted" }, t("activity.empty"))));
}

/** The choices of a filter, after "All". The chosen one stays, also if no row has it any more. */
function fillFilter(select, choices) {
  const { value: chosen } = select;
  const options = choices.map(([value, label]) => el("option", { value }, label));
  if (chosen && !options.some(({ value }) => value === chosen)) options.push(select.selectedOptions[0].cloneNode(true));
  redraw(select, select.options[0].cloneNode(true), ...options); // it can be open
  select.value = chosen;
}

function addRows(actions) {
  $("action-rows").append(...actions.map(actionRow));
  oldest = actions.at(-1)?.time;
}

function actionRow({ time, token, name, action, project, target, detail, status }) {
  const about = detail && action.endsWith(".run") ? t("log.number", { id: detail }) : detail;
  // a trial has its call even if the function answers 403
  const outcome = status < 400 ? "activity.ok" : status === 403 && detail === null ? "activity.refused" : "activity.failed";
  return el(
    "tr",
    {},
    el("td", {}, formatDate(time)),
    // two tokens can have the same name, and one can be called like the terminal
    el("td", { "data-head": t("login.token") }, ...(token ? [name, " ", el("span", { class: "muted" }, token)] : [t("activity.terminal")])),
    el("td", {}, t(`activity.${action}`), ...(about ? [el("div", { class: "muted" }, about)] : [])),
    el("td", { "data-head": t("activity.place") }, [project, target].filter(Boolean).join(" / ") || "–"),
    el("td", { class: status < 400 ? "" : "error" }, t(outcome, { status })),
  );
}

async function showMore() {
  const button = $("more-actions");
  if (button.hidden) return; // pressed twice, or the filters have changed meanwhile
  const { actions, more } = await read(oldest);
  const last = $("action-rows").lastElementChild;
  addRows(actions);
  if (document.activeElement === button && last.nextElementSibling) { // the reading goes on from there, and the button may go away
    last.nextElementSibling.tabIndex = -1;
    last.nextElementSibling.focus();
  }
  button.hidden = !more;
}

export function connectActivity() {
  for (const id of ["activity-kind", "activity-project", "activity-token", "activity-minor"]) $(id).onchange = queued(showActivity, false);
  $("refresh-activity").onclick = queued(showActivity, false);
  $("more-actions").onclick = queued(showMore, false);
}
