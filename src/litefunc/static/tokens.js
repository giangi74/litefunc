/**
 * The pages of the access tokens: the list, and the form that creates one. The secret stays in the page until it is left.
 * This module and console.js import each other: use what is imported only inside functions.
 */
import { $, action, api, ask, canLeavePage, editForm, el, errorText, icon, openForm, queued, setAddress, showPage, t, toast } from "./console.js";

const ON_PROJECTS = ["call", "read", "deploy", "secrets", "write"];
const PERMISSIONS = [...ON_PROJECTS, "monitor"]; // "monitor" only on every project
const MEANINGS = { call: "tokens.call", read: "tokens.read", deploy: "tokens.deploy", secrets: "tokens.secrets", write: "tokens.write", monitor: "tokens.monitor" };
const HIDE_EXPIRED_KEY = "litefunc-hide-expired-tokens";
const ON_DEPLOYMENTS = ["call", "deploy"];

const day = (date) => new Date(date).toLocaleDateString(document.documentElement.lang, { day: "2-digit", month: "2-digit", year: "numeric" });

/** Until the secret of a new token is copied, leaving its page or making another one asks first: it cannot be read again. */
const SECRET = {
  leave: async () => (await ask(t("new_token.uncopied_title"), el("p", {}, t("new_token.uncopied_text")), [["ok", t("new_token.uncopied"), icon("go"), "loses"]])) === "ok",
};
const secretIsCopied = () => openForm === SECRET && editForm(null);

export function forgetSecret() {
  secretIsCopied(); // or gone: there is nothing left to ask about
  $("token-created").hidden = true;
  $("token-done").textContent = $("token-secret").textContent = "";
}

/* ---------- list ---------- */

let listed = []; // as the service gives them
const order = { by: "created", down: true };
/** What the list is sorted by. A token that never expires comes after all the others. */
const SORTS = {
  name: (a, b) => a.name.localeCompare(b.name, document.documentElement.lang),
  created: (a, b) => new Date(a.created) - new Date(b.created),
  expires: (a, b) => (a.expires ? Date.parse(a.expires) : Number.MAX_VALUE) - (b.expires ? Date.parse(b.expires) : Number.MAX_VALUE),
};

function renderTokens() {
  const expired = listed.some((token) => token.expired);
  $("token-filter").hidden = !expired;
  $("token-list").hidden = !listed.length;
  for (const head of $("token-list").querySelectorAll("[data-sort]")) {
    if (head.dataset.sort === order.by) head.setAttribute("aria-sort", order.down ? "descending" : "ascending");
    else head.removeAttribute("aria-sort");
  }
  const shown = listed.filter((token) => !(token.expired && $("hide-expired").checked)).sort((a, b) => (order.down ? SORTS[order.by](b, a) : SORTS[order.by](a, b)));
  $("token-rows").replaceChildren(...shown.map(tokenRow));
}

export async function showTokens() {
  if (!(await canLeavePage())) return;
  let found = [];
  let failure;
  try {
    found = await api("GET", "/tokens");
  } catch (e) {
    if (e.status === 401) throw e; // after the login what is open now comes back
    failure = e;
  }
  setAddress("tokens");
  showPage("tokens");
  $("tokens-error").textContent = failure ? errorText(failure) : "";
  $("add-token").disabled = Boolean(failure);
  listed = found;
  renderTokens();
}

function tokenRow(token, index) {
  const { id, name, type, permissions, created, expires, expired } = token;
  const grants =
    type === "management"
      ? [t("tokens.management")]
      : Object.entries(permissions).map(([scope, granted]) => `${scope === "*" ? t("tokens.every") : scope}: ${granted.join(", ")}`);
  const revoke = el(
    "button",
    { type: "button", "aria-label": t("tokens.revoke_label", { name, id }), onclick: queued(() => revokeToken(token, index), false) },
    icon("delete"),
    t("tokens.revoke"),
  );
  return el(
    "tr",
    {},
    el("td", {}, name),
    el("td", { "data-head": t("tokens.id") }, el("code", {}, id)),
    el("td", {}, ...grants.map((line) => el("div", {}, line))),
    el("td", { "data-head": t("tokens.created") }, day(created)),
    el("td", { "data-head": t("tokens.expires") }, expired ? el("strong", { class: "error" }, t("tokens.expired")) : expires ? day(expires) : t("tokens.never")),
    el("td", {}, revoke),
  );
}

async function revokeToken({ id, name }, index) {
  const content = el("p", {}, t("tokens.revoke_text", { id }));
  if (!(await ask(t("tokens.revoke_title", { name }), content, [["ok", t("tokens.revoke"), icon("delete")]]))) return;
  try {
    await api("DELETE", `/tokens/${id}`);
  } finally {
    await showTokens(); // also when it was already revoked elsewhere
    const left = $("token-rows").querySelectorAll("button");
    (left[Math.min(index, left.length - 1)] ?? $("add-token")).focus();
  }
}

/* ---------- new token ---------- */

export async function showNewToken() {
  if (!(await canLeavePage())) return;
  const projects = await api("GET", "/projects");
  // the deployments that are not active too; a project whose deployments cannot be read keeps its own row
  const deployments = await Promise.all(projects.map((name) => api("GET", `/projects/${name}/deployments`).catch(() => [])));
  setAddress("tokens/new");
  showPage("new-token");
  forgetSecret();
  $("token-form").reset();
  showDateField();
  $("token-error").textContent = "";
  for (const head of $("token-grants").querySelectorAll("thead th")) head.title = t(MEANINGS[head.firstElementChild.textContent]);
  const rows = projects.flatMap((project, i) => [
    grantRow(project, project, project),
    ...deployments[i].map(({ name }) => grantRow(`${project}/${name}`, `${project}/${name}`, t("new_token.only", { name }))),
  ]);
  $("token-grants").tBodies[0].replaceChildren(grantRow("*", t("tokens.every"), t("new_token.every")), ...rows);
}

/** A row of the table: `place` names it in the boxes, `label` is what is read at its start. */
function grantRow(scope, place, label) {
  const only = scope.includes("/");
  const allowed = scope === "*" ? PERMISSIONS : only ? ON_DEPLOYMENTS : ON_PROJECTS;
  const box = (permission) =>
    !allowed.includes(permission)
      ? el("span", { "aria-hidden": "true" }, "·")
      : el("input", { type: "checkbox", name: scope, value: permission, "aria-label": t("new_token.grant", { permission, place }) });
  return el("tr", only ? { class: "only" } : {}, el("th", { scope: "row" }, label), ...PERMISSIONS.map((p) => el("td", {}, box(p))));
}

/** A permission on every project includes those below, which cannot be chosen any more; without it they are again as they were. */
function includeProjects({ target }) {
  if (target.name !== "*") return;
  for (const box of $("token-grants").querySelectorAll(`input[value=${target.value}]:not([name="*"])`)) {
    if (target.checked) box.dataset.before = box.checked ? "1" : "";
    box.checked = target.checked || Boolean(box.dataset.before);
    box.disabled = target.checked;
  }
}

function showDateField() {
  const chosen = $("token-expiry").value === "date";
  $("token-date-field").hidden = !chosen;
  $("token-date").disabled = !chosen; // a hidden field must not stop the form
  const now = new Date();
  $("token-date").min = new Date(now - now.getTimezoneOffset() * 60_000).toISOString().slice(0, 10); // today, here
}

/** When the token of the form expires, or null. A chosen date lasts until the end of that day, here. */
function expiry() {
  const choice = $("token-expiry").value;
  if (choice === "never") return null;
  if (choice === "date") return new Date(`${$("token-date").value}T23:59:59`).toISOString();
  const date = new Date();
  if (choice === "year") date.setFullYear(date.getFullYear() + 1);
  else date.setDate(date.getDate() + Number(choice));
  return date.toISOString();
}

async function createToken() {
  const management = $("token-management").checked;
  const permissions = {};
  for (const box of management ? [] : $("token-grants").querySelectorAll("input:checked:enabled")) (permissions[box.name] ??= []).push(box.value);
  const type = management ? "management" : "client";
  $("token-error").textContent = "";
  const { name, token } = await api("POST", "/tokens", { name: $("token-name").value, type, permissions, expires: expiry() });
  editForm(SECRET);
  $("token-created").hidden = false;
  $("token-done").textContent = t("new_token.done", { name });
  $("token-secret").textContent = token;
}

/** The focus reads the message and brings the secret into view. Without Copy, it is selected, ready to be copied. */
function showSecret() {
  if (!$("copy-token").hidden) return $("copy-token").focus();
  $("token-secret").focus();
  getSelection().selectAllChildren($("token-secret"));
}

export function connectTokens() {
  $("add-token").onclick = queued(showNewToken, false);
  for (const head of $("token-list").querySelectorAll("[data-sort]")) {
    head.firstElementChild.onclick = () => {
      Object.assign(order, { by: head.dataset.sort, down: order.by === head.dataset.sort && !order.down });
      renderTokens();
    };
  }
  $("hide-expired").checked = Boolean(localStorage.getItem(HIDE_EXPIRED_KEY));
  $("hide-expired").onchange = ({ target }) => {
    if (target.checked) localStorage.setItem(HIDE_EXPIRED_KEY, "1");
    else localStorage.removeItem(HIDE_EXPIRED_KEY);
    renderTokens();
  };
  $("token-grants").onchange = includeProjects;
  $("token-expiry").onchange = showDateField;
  const discard = () => {
    $("token-form").reset();
    showDateField();
  };
  $("token-form").oninput = () => openForm === SECRET || editForm({ name: t("tokens.new"), discard });
  const create = $("create-token");
  const submit = queued(async () => {
    try {
      if (openForm === SECRET && !(await SECRET.leave())) {
        create.disabled = false;
        return showSecret();
      }
      await createToken();
      create.disabled = false;
      showSecret();
    } catch (e) {
      create.disabled = false; // before the focus: a disabled button cannot take it
      if (e.status === 401) throw e;
      $("token-error").textContent = errorText(e);
      create.focus();
    }
  }, false);
  $("token-form").onsubmit = (event) => {
    event.preventDefault();
    create.disabled = true; // two clicks must not make two tokens
    submit();
  };
  $("copy-token").hidden = !navigator.clipboard; // only on localhost or https
  $("copy-token").onclick = action(async () => {
    await navigator.clipboard.writeText($("token-secret").textContent);
    secretIsCopied();
    toast(t("new_token.copied"));
  });
  $("token-secret").oncopy = secretIsCopied; // by hand
  window.addEventListener("pagehide", forgetSecret); // the Back button can bring the page back as it was
}
