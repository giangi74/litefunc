import { drawChanges, openActivation } from "./activation.js";
import { connectActivity, showActivity } from "./activity.js";
import { connectCompose, openCompose } from "./compose.js";
import { closePages, connectPages, openDeployment, putIn } from "./deployments.js";
import { closeFiles, connectFiles, drawFiles } from "./files.js";
import { connectGroupPage, openGroup } from "./group.js";
import { pausedNotice, showHome, showProject, silentNotice } from "./overview.js";
import { connectSettings, showSettings } from "./settings.js";
import { connectSchedule, readRetry, readSchedule, showRetry, showSchedule } from "./schedule.js";
import { connectSuggestions } from "./suggestions.js";
import { showTemplates } from "./templates.js";
import { connectTokens, forgetSecret, showNewToken, showTokens } from "./tokens.js";
import { canLeaveVariables, connectVariablesPage, openVariables, variablesHaveUnsaved } from "./variables-page.js";

export {
  $, accessSign, action, address, api, ask, askAndSend, askToDelete, buildRequest, callsText, canLeavePage, chip, contentsText, countText, defaultTest, diffFile, dotted, download, editForm, editor, el, encodePath, errorText, fieldName, FIXED, fn, forgetFile, FORM, formatDate, formatNumber, formatPairs, formatSize, freeTestName, functionPath, functionsOrigin, holdFocus, icon, isChain, isDirty, itemChip, launchIcon, launchText, leaveFor, loadSidebar,
  nameInput, nameOf, newerPart, noResult, notIsolated, offerToSave, openFile, openForm, openTabs, openTest, parsePairs, part, project, queued, readResponse, readServer, readTest, redraw, renderResult, renderTabs, resolveConflict, saveFile, serviceChips,
  setAddress, setContent, showCalls, showPage, sign, stoppedPart, syncWithDisk, t, texts, toast, usualOrigin, variables, variablesChip, versionChip, versionName, versionPart,
};

const $ = (id) => document.getElementById(id);
const TABS = { code: "tab.code", test: "tab.test", settings: "tab.settings", log: "tab.log", versions: "tab.versions" };
const RESULT_TABS = { result: "result.result", log: "result.log", errors: "result.errors" };
const METHODS = ["GET", "POST", "PUT", "PATCH", "DELETE"];
const FORM = "multipart/form-data";
const FIXED = ["function.yaml", "handler.py", "requirements.txt"]; // the files the engine looks for by name: they always have a tab
const NAME = "[a-z0-9][a-z0-9\\-]{0,62}";

let monaco, editor;
const PROJECT_KEY = "litefunc-project";
let project = null; // the name of the open project
/*
 * The open function or chain, always of the open project: server detail plus the state of the page. `id` is
 * "functions/<name>" or "chains/<name>". A chain is like a function with one file, without settings, draft and versions.
 */
let fn = null;
let tab = "code";
const busy = new Map(); // address of a function or chain -> "run" or "publish"

/* ---------- language ---------- */

const LANGUAGE_KEY = "litefunc-language";
const DEFAULT_LANGUAGE = "en";
let language = DEFAULT_LANGUAGE;
let texts = {};

const t = (key, values = {}) => (texts[key] ?? key).replace(/\{(\w+)\}/g, (found, name) => values[name] ?? found);

/** The name of a field, and after it, lighter, how to fill it: "Tags, separated by commas", "Memory (MB)". */
function fieldName(text) {
  const [, name, hint] = /^(.+?)((?:, | \().+)$/.exec(text) ?? [null, text];
  return hint ? [name, el("span", { class: "hint" }, hint)] : [name];
}

/** Loads the texts and writes them in the page. Without a choice, follows the languages of the browser. */
async function loadLanguage() {
  const available = await api("GET", "/languages");
  const wanted = [localStorage.getItem(LANGUAGE_KEY), ...navigator.languages].map((l) => l?.toLowerCase());
  language = wanted.flatMap((l) => [l, l?.split("-")[0]]).find((l) => l in available) ?? DEFAULT_LANGUAGE;
  const response = await fetch(`/console/locales/${language}.json`);
  if (!response.ok) throw new Error(`${response.status} ${response.url}`);
  texts = await response.json();

  document.documentElement.lang = language;
  for (const node of document.querySelectorAll("[data-text]")) node.replaceChildren(...(node.parentElement.matches("label") ? fieldName(t(node.dataset.text)) : [t(node.dataset.text)]));
  for (const [data, attribute] of [["placeholder", "placeholder"], ["label", "aria-label"], ["tip", "aria-label"]]) {
    for (const node of document.querySelectorAll(`[data-${data}]`)) node.setAttribute(attribute, t(node.dataset[data]));
  }
  for (const link of document.querySelectorAll("a.guide")) link.href = `/console/guide/${t("guide.file")}${link.dataset.section ? `#${link.dataset.section}` : ""}`;
  for (const select of document.querySelectorAll("select.language")) {
    select.replaceChildren(...Object.entries(available).map(([code, name]) => el("option", { value: code, lang: code }, name)));
    select.value = language;
    select.onchange = queued(() => changeLanguage(select), false);
  }
}

/** The page starts again, because the editor cannot change language while it is open. */
async function changeLanguage(select) {
  const wanted = select.value;
  select.value = language; // the user can stop, and saving can fail
  if (!(await canLeave())) return;
  localStorage.setItem(LANGUAGE_KEY, wanted);
  forgetUnsaved();
  location.reload();
}

/* ---------- theme ---------- */

const THEME_KEY = "litefunc-theme"; // read by theme.js too
const systemDark = matchMedia("(prefers-color-scheme: dark)");
const isDark = () => ({ light: false, dark: true })[localStorage.getItem(THEME_KEY)] ?? systemDark.matches;

/** What does not follow the CSS by itself: the editor, and the controls that say the theme. */
function showTheme() {
  const dark = isDark();
  monaco.editor.setTheme(dark ? "vs-dark" : "vs");
  const button = $("theme");
  button.dataset.tip = dark ? "theme.to_light" : "theme.to_dark";
  button.setAttribute("aria-label", t(button.dataset.tip));
  button.replaceChildren(icon(dark ? "sun" : "moon"));
  $("theme-choice").value = localStorage.getItem(THEME_KEY) ?? "";
}

function connectTheme() {
  const drawDiffs = queued(async () => { // their colours are those of the theme they were made with
    await renderDiff();
    drawChanges();
  });
  const changed = () => {
    showTheme();
    drawDiffs();
  };
  const choose = (wanted) => {
    if (wanted) localStorage.setItem(THEME_KEY, wanted);
    else localStorage.removeItem(THEME_KEY);
    window.applyTheme(); // of theme.js
    changed();
  };
  // back to the theme of the system, it follows it again
  $("theme").onclick = () => choose(isDark() === systemDark.matches ? (isDark() ? "light" : "dark") : "");
  $("theme-choice").onchange = (e) => choose(e.target.value);
  systemDark.addEventListener("change", changed);
  window.addEventListener("storage", (e) => e.key === THEME_KEY && changed()); // chosen in another tab
  showTheme();
}

/* ---------- helpers ---------- */

/** Creates an element. Text always goes through text nodes, never through HTML. */
function el(tag, props = {}, ...children) {
  const node = document.createElement(tag);
  for (const [key, value] of Object.entries(props)) {
    if (value == null) continue; // a property would write it as a word: "undefined"
    if (key.startsWith("on")) node.addEventListener(key.slice(2), value);
    else if (key in node && typeof value !== "string") node[key] = value;
    else node.setAttribute(key, value);
  }
  node.append(...children);
  return node;
}

/**
 * Puts the nodes in an element, unless it already has equal ones: a control made again while it is pressed loses the click.
 * What stays keeps its first handlers, so they must not depend on this call.
 */
function redraw(element, ...nodes) {
  const next = element.cloneNode();
  next.append(...nodes);
  if (!next.isEqualNode(element)) element.replaceChildren(...next.childNodes);
}

/** One of the icons in icons.svg. */
function icon(name) {
  const [svg, use] = ["svg", "use"].map((tag) => document.createElementNS("http://www.w3.org/2000/svg", tag));
  svg.setAttribute("class", "icon");
  svg.setAttribute("aria-hidden", "true");
  use.setAttribute("href", `/console/icons.svg#${name}`);
  svg.append(use);
  return svg;
}

/** An icon that says something by itself. */
const sign = (image, text) => el("span", { class: "sign", role: "img", title: text, "aria-label": text }, image);
/** How the latest version of a function starts: by itself, or called through HTTP. */
const launchIcon = (latest, scheduled) => (!latest ? sign(icon("functions"), t("header.never")) : scheduled ? sign(icon("schedule"), t("kind.schedule")) : sign(icon("http"), t("kind.http")));
/** Who can call a function or a chain: anyone, or only who has a token. With `named` it is also written. */
function accessSign(open, named = false) {
  const [image, label, hint] = open ? [icon("public"), t("public.label"), t("public.hint")] : [icon("token"), t("protected.label"), t("protected.hint")];
  return el("span", { class: open ? "access public" : "access", title: hint, ...(!named && { role: "img", "aria-label": hint }) }, image, named ? label : "");
}

/* A name and what goes with it are in one label, with the colour of what they are about. */

/** What comes after the name in a label. If it is not clear by itself `hint` says it, also to who cannot see it. */
const part = (look, content, hint) => el("span", { class: look, ...(hint && { role: "img", title: hint, "aria-label": hint }) }, ...[content].flat());

/** The label of a deployment, a function, a chain or some variables. With `href` it opens its page. */
const chip = (kind, name, parts = [], { href, image = icon(kind) } = {}) =>
  el(href ? "a" : "span", { class: `${href ? "place " : ""}chip ${kind}`, href }, el("span", { class: "who" }, image, name), ...parts.filter(Boolean).flatMap((p) => [" ", p]));

/** How a version is written: the service only has its number. */
const versionName = (version) => (version === "draft" ? t("log.draft") : `v${version}`);
const versionPart = (version, hint) => part("version", versionName(version), hint);
/** The number of a version without a name, where it is clear which one it is. */
const versionChip = (kind, version) => el("span", { class: `chip ${kind}` }, part("version", [icon(kind), versionName(version)]));

/** The project has something newer than what is in service: a version of a function or, without `version`, another text of a chain. */
const newerPart = (version, shown = false) =>
  part(`newer ${version ? "functions" : "chains"}`, [icon("newer"), shown && version ? versionName(version) : ""], version ? t("deployment.available", { version }) : t("deployment.modified"));
const stoppedPart = () => part("stopped", [icon("warning"), t("service.stopped")]);

/** What is there, with a dot between one and the other. */
const dotted = (...items) => items.filter(Boolean).flatMap((item, i) => (i ? [" · ", item] : [item]));

class ApiError extends Error {
  constructor(status, error) {
    super(error?.message ?? t("error.status", { status }));
    this.status = status;
    this.current = error?.current;
  }
}

/* ---------- who is asking ---------- */

// kept until the tab is closed
const TOKEN_KEY = "litefunc-token";
const TOKEN_HEADER = "X-LiteFunc-Token";
let functionsUrl = null;
let serverName = "";

/** Where the functions answer, as whoever installed the service says, or else on this computer at the usual port of the engine. */
const functionsOrigin = () => functionsUrl?.replace(/\/$/, "") || usualOrigin();
const usualOrigin = () => `${location.protocol}//${location.hostname}:8080`;

/** The headers that say who is asking. Nothing is sent without a token: the login asks for one. */
function credentials(token) {
  token ??= sessionStorage.getItem(TOKEN_KEY);
  if (!token) {
    showLogin();
    throw new ApiError(401);
  }
  return { [TOKEN_HEADER]: token };
}

/** The token among the headers that were sent is not valid any more. A late answer about an earlier token changes nothing. */
function loggedOut(sent) {
  if (sent[TOKEN_HEADER] !== sessionStorage.getItem(TOKEN_KEY)) return;
  sessionStorage.removeItem(TOKEN_KEY);
  showLogin();
}

/** What the service says about itself once it knows who is asking. */
function readStatus(status) {
  $("version").textContent = `v${status.version}`;
  functionsUrl = status.functions_url;
  const renamed = serverName !== status.name;
  serverName = status.name;
  $("brand-name").textContent = $("login-name").textContent = serverName;
  if (renamed) showTitle(); // not always: while a page is opening, the title would go to the step of the history before it
  return status;
}

const readServer = async () => readStatus(await api("GET", "/status"));

/** Calls the service. The body is a file, sent as it is, or a value, sent as JSON. */
async function request(method, path, body, token) {
  const json = body && !(body instanceof Blob);
  const headers = { "Accept-Language": language, ...(json && { "Content-Type": "application/json" }), ...(path !== "/languages" && credentials(token)) };
  const response = await fetch(`/api${path}`, { method, headers, body: json ? JSON.stringify(body) : body });
  if (response.ok) return response;
  const data = await response.json().catch(() => null);
  if (response.status === 401 && !token) loggedOut(headers); // a token being tried is not the one in use
  throw new ApiError(response.status, data?.error);
}

async function api(method, path, body) {
  const response = await request(method, path, body);
  return response.status === 204 ? null : await response.json().catch(() => null);
}

/** Saves a file produced by the service on the user's computer. */
async function download(path, name) {
  const href = URL.createObjectURL(await (await request("GET", path)).blob());
  el("a", { href, download: name }).click();
  setTimeout(() => URL.revokeObjectURL(href), 60_000);
}

const encodePath = (path) => path.split("/").map(encodeURIComponent).join("/");
const isChain = (id) => id.startsWith("chains/");
const nameOf = (id) => id.split("/").at(-1);
const functionPath = (rest = "", id = fn.id) => `/projects/${project}/${id}${rest}`;
const isOpen = (path) => Boolean(fn) && functionPath() === path;
const formatDate = (seconds, options = { dateStyle: "short", timeStyle: "medium" }) => new Date(seconds * 1000).toLocaleString(language, options);

let toastTimer;
/** Says how something went: "done", "note" if there is something to know, "error". With `stays`, until the user closes it: it can need time to be read. */
function toast(text, look = "done", stays = look === "error") {
  const box = $("toast");
  clearTimeout(toastTimer);
  box.className = look;
  if (!text) return box.replaceChildren();
  const close = el("button", { type: "button", class: "quiet square", "aria-label": t("action.close"), onclick: () => toast("") }, icon("cancel"));
  box.replaceChildren(icon(look === "done" ? "confirm" : "warning"), el("span", {}, text), ...(stays ? [close] : []));
  if (!stays) toastTimer = setTimeout(() => toast(""), 5000);
}

const errorText = (e) => (e instanceof TypeError && /fetch|load/i.test(e.message) ? t("error.offline") : e.message);

/** Runs an action started by the user and shows its errors. */
function action(work) {
  return async (...args) => {
    if (args[0] instanceof Event) args[0].preventDefault();
    try {
      await work(...args);
    } catch (e) {
      if (!(e instanceof ApiError)) console.error(e);
      if (e.status !== 401) toast(errorText(e), "error");
    }
  };
}

let turn = Promise.resolve();
/**
 * Runs one piece of work at a time, so that the open function cannot change halfway through.
 * Work requested for a function that is no longer open is dropped. Never call it from inside other queued work.
 */
function inTurn(work, sameFunction = true) {
  const owner = fn;
  const result = turn.then(() => (sameFunction && owner !== fn ? undefined : work()));
  turn = result.finally(markUnsaved).catch(() => {});
  return result;
}
const queued = (work, sameFunction) => action((...args) => inTurn(() => work(...args), sameFunction));

/** Shows a dialog with buttons [value, label, icon]; "loses" after them if the last one, which confirms, makes something be lost. Resolves to the value of the chosen one, or to "" if it is closed. */
function ask(title, content, buttons) {
  const dialog = $("dialog");
  if (dialog.open) return Promise.resolve("");
  if (hasMoved()) {
    toast(t("dialog.left", { title }), "note"); // about a page that is being left: like Cancel
    return Promise.resolve("");
  }
  $("dialog-title").textContent = title;
  $("dialog-content").replaceChildren(...[content].flat());
  $("dialog-buttons").replaceChildren(
    el("button", { value: "", formnovalidate: "" }, icon("cancel"), t("action.cancel")),
    ...buttons.map(([value, label, image, look = ""], i) => el("button", { value, class: i === buttons.length - 1 ? `primary ${look}` : "" }, image, label)),
  );
  // Enter in a field must confirm, not press the first button, which is Cancel
  dialog.onkeydown = (e) => {
    if (e.key === "Enter" && e.target.matches("input, select")) {
      e.preventDefault();
      $("dialog-buttons").lastChild.click();
    }
  };
  dialog.returnValue = "";
  dialog.showModal();
  return new Promise((resolve) => dialog.addEventListener("close", () => resolve(dialog.returnValue), { once: true }));
}

/**
 * Asks, then sends the answer. If that fails the dialog opens again: the choices stay, and the reason is next to `field`
 * until it is changed. `button` is [label, icon]. False if the user stopped.
 */
async function askAndSend(title, content, button, field, send) {
  const problem = el("p", { id: "dialog-error", class: "error", role: "alert" });
  const clear = () => {
    problem.remove();
    for (const name of ["aria-invalid", "aria-describedby"]) field.removeAttribute(name);
  };
  field.addEventListener("input", clear);
  for (;;) {
    const answer = ask(title, content, [["ok", ...button]]);
    if (problem.textContent) {
      // only now that the dialog is open, so that it is announced
      field.closest("label").after(problem);
      field.setAttribute("aria-invalid", "true");
      field.setAttribute("aria-describedby", problem.id);
      field.focus();
    }
    if (!(await answer)) return false;
    clear();
    try {
      await send();
      return true;
    } catch (e) {
      if (e.status === 401 || hasMoved()) throw e; // the dialog would not open again
      problem.textContent = errorText(e);
    }
  }
}

/** Asks to write the name again before deleting something for good. False if the user stopped. */
const askToDelete = (title, text, name, send) => {
  const field = el("input", { autocomplete: "off", spellcheck: "false" });
  const label = el("label", {}, el("span", {}, `${t("delete.write_name")} `, el("strong", {}, name)), field);
  return askAndSend(title, [el("p", {}, text), label], [t("action.delete"), icon("delete")], field, async () => {
    if (field.value !== name) throw new Error(t("delete.wrong_name", { name }));
    await send();
  });
};

/** Shows the name of the icons, and the keys of the commands that have them, on hover and on keyboard focus. */
function connectTooltips() {
  const tooltip = $("tooltip");
  const hide = () => (tooltip.hidden = true);
  const show = (e) => {
    const target = e.target.closest("[data-tip], [data-keys]");
    if (!target || (e.type === "focusin" && !target.matches(":focus-visible"))) return hide();
    const { tip, keys } = target.dataset;
    const text = [tip && !target.innerText.trim() && t(tip), keys && t(keys)].filter(Boolean).join(" · ");
    if (!text) return hide();
    tooltip.textContent = text;
    tooltip.hidden = false;
    const box = target.getBoundingClientRect();
    const { offsetWidth: width, offsetHeight: height } = tooltip;
    const below = box.bottom + 6;
    tooltip.style.left = `${Math.max(6, Math.min(box.left + (box.width - width) / 2, innerWidth - width - 6))}px`;
    tooltip.style.top = `${below + height > innerHeight ? box.top - height - 6 : below}px`;
  };
  document.addEventListener("pointerover", show);
  document.addEventListener("focusin", show);
  for (const event of ["focusout", "pointerdown", "scroll"]) document.addEventListener(event, hide, true);
  document.addEventListener("keydown", hide, true);
}

/**
 * The menus are elements with the class `menu` and `popover`, opened by the button that names them in `popovertarget`.
 * Opening, Esc, a click outside, the focus that comes back and what a screen reader hears are up to the browser.
 */
function connectMenus() {
  const place = (menu) => {
    const { left, bottom } = document.querySelector(`[popovertarget="${menu.id}"]`).getBoundingClientRect();
    menu.style.left = `${Math.max(6, Math.min(left, innerWidth - menu.offsetWidth - 6))}px`;
    menu.style.top = `${bottom + 4}px`;
    menu.style.maxHeight = `${innerHeight - bottom - 10}px`;
  };
  // in the next frame it has a size, and it has not been painted yet
  document.addEventListener("beforetoggle", ({ target: menu, newState }) => {
    if (menu.matches(".menu") && newState === "open") requestAnimationFrame(() => place(menu));
  }, true);
  let chosen = false;
  // before the work of the item, which then finds the focus on the button
  document.addEventListener("click", (e) => {
    if (chosen && e.detail > 1) {
      e.preventDefault(); // the second half of a double click would be for what was under the menu
      return e.stopPropagation();
    }
    const item = e.target.closest(".menu :is(button, a)");
    chosen = Boolean(item);
    item?.closest(".menu").hidePopover();
  }, true);
}

/**
 * The links to the pages of the console are `a` with the class `place`. A simple click opens them here, also when the page is
 * already open; with a key, for example for another tab, it is for the browser. No other link is touched.
 */
function connectPlaces() {
  document.addEventListener("click", (e) => {
    const place = e.target.closest("a.place[href]");
    if (!place || e.ctrlKey || e.metaKey || e.shiftKey || e.altKey) return;
    queued(() => openAddress(place.hash), false)(e); // read when its turn comes: the project or the choices can be others
  });
}

/** Builds accessible tabs: arrows move, only the selected one is reached with Tab. Those with `closable` have a button that closes them, as Delete does. */
function renderTabs(container, items, selected, choose, close) {
  const hadFocus = container.contains(document.activeElement);
  Object.assign(container, { choose, close, keys: items.map((i) => i.key) }); // the latest, also for the buttons that stay
  redraw(
    container,
    ...items.map(({ key, label, unsaved, title, closable }) => {
      const tab = el(
        "button",
        {
          type: "button",
          role: "tab",
          class: unsaved ? "unsaved" : "",
          title,
          "aria-selected": String(key === selected),
          tabIndex: key === selected ? 0 : -1,
          onclick: () => container.choose(key),
          onkeydown: (e) => {
            const { keys } = container;
            const step = { ArrowRight: 1, ArrowLeft: -1 }[e.key];
            if (step) {
              e.preventDefault(); // the row would also scroll by itself, past the chosen tab
              container.choose(keys[(keys.indexOf(key) + step + keys.length) % keys.length]);
            }
            if (closable && ["Delete", "Backspace"].includes(e.key)) container.close(key);
          },
        },
        label,
      );
      if (!closable) return tab;
      const name = t("files.close_tab", { path: key });
      return el("span", { class: "closable", role: "presentation" }, tab, el("button", { type: "button", tabIndex: -1, title: name, "aria-label": name, onclick: () => container.close(key) }, icon("cancel")));
    }),
  );
  if (hadFocus) container.querySelector("[aria-selected=true]")?.focus();
}

/* ---------- login ---------- */

function showLogin() {
  closeFiles(); // it would cover the login
  document.title = brand();
  $("boot").hidden = $("app").hidden = true;
  forgetSecret(); // whoever logs in next must not find it
  $("login").hidden = false;
  $("login-form").onsubmit = async (event) => {
    event.preventDefault();
    const button = $("login-form").querySelector("button");
    button.disabled = true;
    button.lastElementChild.textContent = t("login.entering");
    try {
      await enterWithToken($("login-token").value.trim());
    } catch (e) {
      $("login-error").textContent = errorText(e);
      return $("login-token").focus();
    } finally {
      button.disabled = false;
      button.lastElementChild.textContent = t("login.enter");
    }
    $("login-token").value = $("login-error").textContent = "";
    $("login").hidden = true;
    await action(start)();
  };
  $("login-token").focus();
}

/** Keeps the token only if the service accepts it for the console. */
async function enterWithToken(token) {
  // what cannot travel in a header is sent as a wrong token, so that the service says so
  const sent = /^[\x21-\x7e]+$/.test(token) ? token : "?";
  const status = await (await request("GET", "/status", undefined, sent)).json();
  if (!status.logged_in) throw new Error(t("login.management"));
  sessionStorage.setItem(TOKEN_KEY, token);
  readStatus(status);
}

async function start() {
  $("boot").hidden = true;
  $("app").hidden = false;
  const kept = Boolean(fn || openForm); // the token had expired: unsaved work is still open
  if (kept) showTitle();
  await inTurn(() => followAddress(!kept), false); // the menu can already be used: what is chosen meanwhile opens after this
}

/* ---------- address ---------- */

let shownAt = { page: null, hash: null }; // the shown page, and its whole address
let followed = null; // the address that is being opened because the browser is already there
let arrived = false; // what it says, or what takes its place, is shown

/** True if the browser has gone elsewhere, for example with Back, since the work in progress started: that opens after this. */
const hasMoved = () => location.hash !== (followed ?? shownAt.hash);

/** Each step of the history remembers the page `before` it, if it is known. */
const writeAddress = (step, before = null) =>
  step ? history.pushState({ before }, "", shownAt.hash) : history.replaceState(history.state, "", shownAt.hash);

/**
 * Writes in the address what is shown. Another `page` is a step of the history; another `rest` (a tab, a period) of the
 * same page takes the place of the last one, and so does another page if `step` is false. While the address itself is being
 * followed, it never adds steps. To be called before showPage, or the browser gives the new title to the step before.
 */
function setAddress(page, rest = "", step = page !== shownAt.page) {
  const elsewhere = followed !== null || hasMoved(); // followAddress writes it, or is about to open another one
  const before = shownAt.page;
  shownAt = { page, hash: `#${page}${rest}` };
  arrived = true;
  if (!elsewhere) writeAddress(step, before);
}

/**
 * To be called just before opening `page`, when what is shown is gone, or done: Back must not stop there. The new page
 * takes its place or, if it is already the step before, the browser goes back to it.
 */
async function leaveFor(page) {
  if (followed !== null || hasMoved()) return;
  if (history.state?.before === page) {
    await new Promise((resolve) => {
      window.addEventListener("popstate", resolve, { once: true });
      setTimeout(resolve, 1000); // the browser may have forgotten that step: it keeps only the latest ones
      history.back();
    });
    shownAt.hash = location.hash;
  }
  shownAt.page = page;
}

/**
 * Opens the address where the browser already is: at the start, after Back or Forward, or written by hand. If the page
 * does not change, because the user stopped or the service does not answer, the address of what is shown comes back.
 * `anew` also reads the menu again.
 */
async function followAddress(anew = false) {
  if ($("app").hidden || (!anew && location.hash === shownAt.hash)) return; // after the login; or already there
  followed = location.hash;
  arrived = false;
  const before = project;
  try {
    await openAddress(followed, anew);
  } catch (e) {
    // what the service refuses must not stop Back here every time; what was open in the project of before is closed; and at
    // the start there is nothing to stay on
    if (e.status !== 401 && !arrived && (e.status || project !== before || !shownAt.page)) await showProject();
    if (e.status === 404) await loadSidebar(); // it still had what is gone
    throw e;
  } finally {
    const moved = hasMoved();
    followed = null;
    if (!moved && location.hash !== shownAt.hash && !$("app").hidden) writeAddress(!arrived);
  }
}

/** Opens what an address says: the current one, or that of a link. If it says nothing, the page of all the projects. */
async function openAddress(address = location.hash, anew = false) {
  const [path, query] = address.split("?");
  const [, wanted, kind, name, wantedTab, version] = /^#\/([^/]+)(?:\/([^/]+))?(?:\/([^/]+))?(?:\/([^/]+))?(?:\/([^/]+))?$/.exec(path) ?? [];
  const id = name && `${kind}/${name}`;
  const inMenu = () => sidebarItems().some((item) => item.dataset.id === id) || functions.some((f) => `functions/${f.name}` === id); // the filter can hide it
  const another = wanted && wanted !== project;
  if (another && !(await canLeave())) return;
  if (anew || !project || another || (id && !inMenu())) await loadSidebar(wanted, project ?? localStorage.getItem(PROJECT_KEY));
  if (path === "#dashboard") return await showDashboard(new URLSearchParams(query));
  if (path === "#monitor") return await showMonitor();
  if (path === "#tokens") return await showTokens();
  if (path === "#tokens/new") return await showNewToken();
  if (path === "#activity") return await showActivity();
  if (path === "#templates") return await showTemplates();
  if (path === "#settings") return await showSettings();
  if (!project || wanted !== project) return await showHome();
  if (kind === "new-deployment") return await openCompose();
  if (!id || !inMenu()) return await showProject();
  await openItem(id, wantedTab, version);
}

/* ---------- projects ---------- */

/** Reads the projects and the contents of one of them: the first that exists among the wanted ones, or any other. */
async function loadSidebar(...wanted) {
  const projects = await api("GET", "/projects");
  const chosen = [...wanted, project, projects[0]].find((name) => projects.includes(name)) ?? null;
  const kinds = ["functions", "chains", "variables", "groups", "deployments"];
  const [found, chains, foundVariables, foundGroups, deployments] = await Promise.all(kinds.map((kind) => (chosen ? api("GET", `/projects/${chosen}/${kind}`) : [])));
  // only now that everything has been read: what is open must always belong to the open project
  if (chosen !== project) {
    closeFunction();
    closePages();
    project = chosen;
  }
  if (project) localStorage.setItem(PROJECT_KEY, project);
  $("project-choice").replaceChildren(...projects.map((name) => el("option", {}, name)));
  $("project-choice").value = project ?? "";
  for (const id of ["project-choice", "upload", "new-function", "new-chain", "new-variables"]) $(id).disabled = !project;
  renderProjectPlaces();

  functions = found;
  variables = foundVariables;
  groups = foundGroups;
  $("new-group").disabled = !variables.length; // it is made of them
  const pauseSign = ({ paused }) => (Object.keys(paused).length ? sign(icon("pause"), t("paused.title")) : "");
  const items = {
    deployments: deployments.map((d) => sidebarItem(`deployments/${d.name}`, "", pauseSign(d))),
    chains: chains.map((c) => sidebarItem(`chains/${c.name}`)),
    variables: [...groups.map((name) => sidebarItem(`variables/${name}`, sign(icon("groups"), t("group.title")))), ...variables.map((name) => sidebarItem(`variables/${name}`))],
  };
  for (const [kind, nodes] of Object.entries(items)) {
    $(kind).replaceChildren(...nodes);
    $(`${kind}-count`).textContent = nodes.length;
  }
  renderVariablesChoice(fn ? $("variables-choice").value : undefined);
  renderFunctions();
}

/** The links of the menu about the open project. Without one they lead nowhere. That of the dashboard keeps what was chosen in it. */
function renderProjectPlaces() {
  $("open-dashboard").href = `#dashboard${chosenStats()}`;
  for (const [id, rest] of [["open-project", ""], ["new-deployment", "/new-deployment"]]) {
    if (project) $(id).href = `#/${project}${rest}`;
    else $(id).removeAttribute("href");
    $(id).setAttribute("aria-disabled", String(!project));
  }
}

const tabsKey = () => `litefunc-files-${project}/${fn.id}`; // the files left open, and the one in front
const choiceKey = () => `litefunc-group-${project}`; // the variables chosen by hand for the trials

/** The variables for the trials: the wanted ones or, without a name, the last chosen by hand. */
function renderVariablesChoice(wanted) {
  const remembered = localStorage.getItem(choiceKey());
  const known = [...groups, ...variables];
  const chosen = wanted ?? (known.includes(remembered) ? remembered : "");
  // a wanted name that no longer exists stays in the menu: the trial then says so, instead of using other variables
  const names = !chosen || known.includes(chosen) ? known : [...known, chosen];
  $("variables-choice").replaceChildren(el("option", { value: "" }, t("run.no_variables")), ...names.map((name) => el("option", {}, name)));
  $("variables-choice").value = chosen;
}

async function changeProject() {
  try {
    await openAddress(`#/${$("project-choice").value}`);
  } finally { // the open project does not change if the user stops
    $("project-choice").value = project ?? "";
  }
}

async function newProject() {
  if (!(await canLeave())) return;
  const name = nameInput();
  const content = [el("p", {}, t("project.text")), el("label", {}, t("name.label"), name)];
  const send = () => api("POST", "/projects", { name: name.value });
  if (!(await askAndSend(t("new_project.title"), content, [t("action.create"), icon("add")], name, send))) return;
  await loadSidebar(name.value);
  await showProject();
}

async function deleteProject() {
  if ($("project-page").hidden) return; // Enter pressed twice in the dialog also presses the button again: the project is gone
  const path = `/projects/${project}`;
  const deployments = (await api("GET", `${path}/deployments`)).map((d) => d.name).join(", ");
  if (deployments) {
    await ask(t("project.not_deletable", { name: project }), el("p", {}, t("project.delete_first", { deployments })), []);
    return;
  }
  if (!(await askToDelete(t("project.delete_title", { name: project }), t("project.delete_text"), project, () => api("DELETE", path)))) return;
  await loadSidebar();
  await leaveFor("/");
  await showHome();
}

/* ---------- functions ---------- */

const sidebarItems = () => [...$("sidebar").querySelectorAll("[data-id]")];
let functions = []; // all of them, as last read from the service
let variables = []; // their names, likewise
let groups = []; // of variables, likewise. They have other names than the variables, and are chosen in the same places
let chosenTag = null;

function openItem(id, tab, version) {
  const [kind, name] = id.split("/");
  if (kind === "deployments" && tab === "activate" && version) return openActivation(name, version);
  if (kind === "deployments" && tab === "new-version") return openCompose({ deployment: name });
  if (kind === "deployments") return openDeployment(name, tab);
  if (groups.includes(name) && kind === "variables") return openGroup(name);
  return kind === "variables" ? openVariables(name) : openFunction(id, tab);
}

const sidebarItem = (id, before = "", after = "") =>
  el("li", {}, el("a", { class: "place", href: `#/${project}/${id}`, "data-id": id, title: nameOf(id) }, before, el("span", { class: "text" }, nameOf(id)), after));

/** The list of the functions, with the tags in use above it. */
function renderFunctions() {
  const tags = [...new Set(functions.flatMap((f) => f.tags))].sort((a, b) => a.localeCompare(b, language));
  if (!tags.includes(chosenTag)) chosenTag = null;
  const choose = (tag) => {
    chosenTag = tag === chosenTag ? null : tag;
    renderFunctions();
    $("tag-filter").children[tags.indexOf(tag)].focus();
  };
  $("tag-filter").replaceChildren(
    ...tags.map((tag) => el("button", { "aria-pressed": String(tag === chosenTag), title: tag, onclick: () => choose(tag) }, tag)),
  );
  const shown = functions.filter((f) => !chosenTag || f.tags.includes(chosenTag));
  $("functions").replaceChildren(...shown.map(({ name, latest, scheduled }) => sidebarItem(`functions/${name}`, launchIcon(latest, scheduled))));
  $("functions-count").textContent = chosenTag ? `${shown.length}/${functions.length}` : functions.length;
  markCurrent();
}

const NARROW_KEY = "litefunc-narrow-sidebar";

/** Reduces the sidebar to its icons, or opens it again; the browser remembers it. */
function showSidebar(open) {
  $("app").classList.toggle("narrow-sidebar", !open);
  const button = $("toggle-sidebar");
  button.dataset.tip = open ? "sidebar.close" : "sidebar.open";
  button.setAttribute("aria-label", t(button.dataset.tip));
  button.setAttribute("aria-expanded", String(open));
  if (open) localStorage.removeItem(NARROW_KEY);
  else localStorage.setItem(NARROW_KEY, "1");
}

const closedKey = (group) => `litefunc-closed-${group}`;

/** Shows a section of the sidebar as the browser remembers it or, while it holds the shown page, open. */
function showGroup(group, holdsPage = false) {
  const open = holdsPage || !localStorage.getItem(closedKey(group));
  if (!open && $(`${group}-body`).contains(document.activeElement)) $(`${group}-toggle`).focus(); // what had the focus is hidden
  $(`${group}-toggle`).setAttribute("aria-expanded", String(open));
  $(`${group}-body`).hidden = !open;
}

/** The sections of the sidebar open and close; the browser remembers it. */
function connectGroup(group) {
  const toggle = $(`${group}-toggle`);
  const choose = (open) => {
    if (open) localStorage.removeItem(closedKey(group));
    else localStorage.setItem(closedKey(group), "1");
    showGroup(group);
  };
  showGroup(group);
  toggle.onclick = () => choose(toggle.getAttribute("aria-expanded") !== "true");
  if (group === "server") return; // the reduced sidebar shows its pages, without a shortcut
  $(`${group}-shortcut`).onclick = () => {
    showSidebar(true);
    choose(true);
    toggle.focus(); // the icon that had the focus is gone
    toggle.scrollIntoView({ block: "nearest" });
  };
}

function markCurrent() {
  for (const [button, page] of [["home", "home-page"], ["project", "project-page"], ["dashboard", "dashboard"], ["monitor", "monitor"], ["activity", "activity"], ["templates", "templates"], ["settings", "settings"]]) {
    $(`open-${button}`).setAttribute("aria-current", String(!$(page).hidden));
  }
  $("open-tokens").setAttribute("aria-current", String(!$("tokens").hidden || !$("new-token").hidden));
  for (const item of sidebarItems()) item.setAttribute("aria-current", String(item.dataset.id === shown));
}

let shown = null; // the item of the sidebar that the page belongs to
let shownPage = null;
/** Shows one of the pages. The open function and variables stay open behind the others, with their unsaved edits. */
function showPage(page, id = null) {
  if (page !== shownPage || id !== shown) closeFiles(); // it is about the function of before
  if (page !== shownPage) {
    openForm = null; // something written in the other page while this one was being read
    showGroup("server", ["monitor", "tokens", "new-token", "activity", "templates", "settings"].includes(page));
  }
  shown = id;
  shownPage = page;
  for (const other of ["home-page", "project-page", "variables-page", "group-page", "deployment-page", "activation-page", "compose-page", "work", "dashboard", "monitor", "tokens", "new-token", "activity", "templates", "settings"]) $(other).hidden = other !== page;
  if (page !== "new-token") forgetSecret();
  document.querySelector(".menu:popover-open")?.hidePopover(); // it is about the page of before
  for (const node of document.querySelectorAll("[data-project]")) node.textContent = project;
  showTitle();
  markCurrent();
}

function focusPage() {
  const page = $(shownPage);
  if (!page) return; // still opening the first one
  page.tabIndex = -1;
  page.focus();
}

/** This server, told from the others if it has a name. */
const brand = () => [serverName, "LiteFunc"].filter(Boolean).join(" · ");

/** The title of the tab of the browser. */
function showTitle() {
  const pages = { "home-page": t("home.title"), "compose-page": t("new_deployment.title"), dashboard: t("dashboard.title"), monitor: t("monitor.title"), tokens: t("tokens.title"), "new-token": t("tokens.new"), activity: t("activity.title"), templates: t("templates.title"), settings: t("server.title") };
  const ofAll = ["home-page", "dashboard", "monitor", "tokens", "new-token", "activity", "templates", "settings"].includes(shownPage); // about every project, not only the open one
  const names = [shown ? nameOf(shown) : pages[shownPage], !ofAll && project].filter(Boolean);
  document.title = names.length ? `${names.join(" · ")} – ${brand()}` : brand();
}

const isDirty = (file) => file.model && file.model.getAlternativeVersionId() !== file.savedVersion;
/** The tabs of the open function with something to save. The libraries are in two: their field edits the file. */
const unsavedTabs = () => ({
  code: [...fn.files.values()].some(isDirty),
  test: fn.testDirty,
  settings: changedFields().length > 0 || isDirty(fn.files.get("requirements.txt") ?? {}),
});
const draftHasUnsaved = () => unsavedTabs().code || unsavedTabs().settings;
const functionHasUnsaved = () => Boolean(fn) && Object.values(unsavedTabs()).some(Boolean);

/** Marks the tabs with something to save, and the button that saves it. They are not made again: a button replaced while it is pressed loses the click. */
function markUnsaved() {
  if (!fn) return;
  const unsaved = unsavedTabs();
  Object.keys(tabs()).forEach((key, i) => $("tabs").children[i]?.classList.toggle("unsaved", Boolean(unsaved[key])));
  const any = functionHasUnsaved();
  $("save").classList.toggle("unsaved", any);
  if (any) $("save").setAttribute("aria-label", t("unsaved.save"));
  else $("save").removeAttribute("aria-label");
}

let openForm = null;
/**
 * The form of the shown page whose edits would be lost by leaving it: { name, save, discard }, or null. Functions and
 * variables do not need it, they stay open behind the other pages. Without `save` the edits can only be discarded; `discard`
 * puts the form back as it was, because the page may stay: the user can still stop at the next question. With `leave` it
 * is the form that asks, and says whether the page can be left.
 */
const editForm = (form) => (openForm = form);

const hasUnsaved = () => functionHasUnsaved() || variablesHaveUnsaved() || Boolean(openForm);

/** The user has chosen to lose the edits: the page can be left. */
function forgetUnsaved() {
  fn = openForm = null;
  closePages();
}

/** Before leaving something with unsaved edits: they can be discarded or, with `save`, saved. False if the user stopped. */
async function offerToSave(name, save) {
  const answer = await ask(t("unsaved.title"), t("unsaved.text", { name }), [
    ["discard", t("unsaved.discard"), icon("delete")],
    ...(save ? [["save", t("action.save"), icon("save")]] : []),
  ]);
  let done = answer === "discard";
  if (answer === "save") await action(async () => (done = Boolean(await save())))(); // an error stops too
  if (!done) arrived = false; // what the save has shown is about the page that stays
  return done;
}

const canLeaveFunction = async () => !functionHasUnsaved() || (await offerToSave(fn.name, saveEverything));
const canLeave = async () => (await canLeavePage()) && (await canLeaveFunction()) && (await canLeaveVariables());

/** Before showing another page, or this one again. False if the user stopped. */
async function canLeavePage() {
  if (openForm && !(await (openForm.leave ? openForm.leave() : offerToSave(openForm.name, openForm.save)))) return false;
  openForm?.discard?.(); // if it was saved, it is no longer an edited form
  openForm = null;
  return true;
}

function closeFunction() {
  for (const file of fn?.files.values() ?? []) file.model?.dispose();
  editor.setModel(null);
  closeDiff();
  fn = null;
}

async function openFunction(id, wanted = tab) {
  if (!(await canLeavePage())) return;
  if (id === fn?.id) {
    await showTab(wanted in tabs() ? wanted : tab);
    return await refreshVersions(); // it was behind another page: what is in service may have changed
  }
  if (!(await canLeaveFunction())) return;
  const detail = await api("GET", functionPath("", id));
  closeFunction();
  fn = { ...detail, id, files: new Map(), tabs: [], path: null, form: {}, refused: "", testDirty: false, test: "", testFiles: [], chosen: {} };
  for (const file of detail.files) fn.files.set(file.path, { ...file });
  const left = JSON.parse(localStorage.getItem(tabsKey()) ?? "{}");
  fn.tabs = (left.tabs ?? []).filter((path) => fn.files.has(path));

  if (!sidebarItems().some((item) => item.dataset.id === id)) {
    chosenTag = null; // the filter was hiding it
    renderFunctions();
  }
  tab = wanted in tabs() ? wanted : "code";
  setAddress(`/${project}/${id}`, `/${tab}`);
  showPage("work", id);
  $("title").textContent = fn.name;
  $("work-title").className = `title ${isChain(id) ? "chains" : "functions"}`;
  renderKind();
  for (const control of ["publish", "save-template", "download", "open-files", "test-path-label"]) $(control).hidden = isChain(id);
  clearResult();
  renderHeader();
  renderBusy();
  renderChainVersions();
  chooseTest(fn.tests[0]?.name ?? "");
  await refreshForm();
  await openFile([left.path, "handler.py", openTabs()[0]].find((path) => fn.files.has(path)));
  await showTab(tab);
}

const kindOf = () => (isChain(fn.id) ? "chains" : fn.settings.values.schedule ? "schedule" : "http");
const isPublic = () => (isChain(fn.id) ? fn.public : kindOf() === "http" && fn.settings.values.public); // a schedule has no address

function renderKind() {
  const kind = kindOf();
  $("kind").replaceChildren(...dotted(t({ chains: "dashboard.chain", schedule: "kind.schedule", http: "kind.http" }[kind]), kind !== "schedule" && accessSign(isPublic(), true)));
  $("badge").setAttribute("href", `/console/icons.svg#${kind}`);
}

function renderHeader() {
  const { latest, deployments } = fn;
  const used = deployments.length > 0;
  if (isChain(fn.id)) $("latest").textContent = used ? "" : t("header.chain");
  else $("latest").replaceChildren(...(latest ? [t("header.latest"), " ", versionChip("functions", latest)] : [t("header.never")]));
  $("latest").className = used || latest ? "" : "state"; // then only this text says it
  const focused = $("status").contains(document.activeElement) && document.activeElement.textContent;
  const missing = !used && (latest || isChain(fn.id)); // nobody can call it yet
  const names = sidebarItems().map((item) => item.dataset.id).filter((id) => id.startsWith("deployments/")).map(nameOf);
  const put = putButton(names.length ? { popovertarget: "service-menu" } : { onclick: putting(null) }, t("service.put"));
  $("service-menu").setAttribute("aria-label", t(used ? "home.deployments" : "service.put"));
  redraw($("service-menu"), ...(missing ? putItems(names) : used ? [usesList(deployments, latest)] : []));
  const answers = deployments.some((use) => !use.problem);
  const state = el("span", { class: answers ? "state on" : "state" }, answers ? t("service.label") : t("service.none"));
  redraw($("service"), ...(used || latest ? [state] : []), ...(used ? [usesButton(deployments, latest)] : []), ...(missing ? [put] : []));
  if (focused) [...$("status").querySelectorAll("a, button")].find((b) => b.textContent === focused)?.focus(); // the button is a new one
  const stopped = deployments.filter((use) => use.paused !== null);
  redraw($("function-paused"), pausedNotice(stopped.map(({ deployment, paused }) => ({ deployment, name: fn.name, since: paused }))));
}

/** True if a deployment uses a version of the function older than the latest, or another text of the chain. */
const isBehind = ({ version, changed }, latest) => (version ? Number(latest) > Number(version) : changed);

const putting = (deployment) => action(() => withBusy("put", () => inTurn(() => putOpenIn(deployment))));
const putButton = (props, label) => el("button", { class: "put-in", disabled: busy.has(functionPath()), ...props }, icon("deployments"), label);
const putInButton = (deployment) => putButton({ onclick: putting(deployment) }, t("service.put_in", { name: deployment }));

/** Whether a deployment answers anyone, while according to the project what is open asks for a token. */
const isStillOpen = (use) => use.public && !use.problem && !isPublic();

/** In how many deployments what is open is, and how many need attention. It is one line however many they are: it opens the list. */
function usesButton(uses, latest) {
  const tally = (look, image, hint, matches) => {
    const count = uses.filter(matches).length;
    return count > 0 && part(`tally ${look}`, [icon(image), formatNumber(count)], `${hint}: ${formatNumber(count)}`);
  };
  const tallies = [
    tally("stopped", "warning", t("service.stopped"), (use) => use.problem),
    tally("variables", "public", t("public.hint"), isStillOpen),
    tally(isChain(fn.id) ? "chains" : "functions", "newer", t("service.behind"), (use) => isBehind(use, latest)),
  ];
  return el("button", { class: "uses-button", popovertarget: "service-menu" }, countText("deployments", uses.length), ...tallies.filter(Boolean).flatMap((node) => [" ", node]));
}

/** Each deployment with what is open, first those that have an older version, with the button that updates them. */
function usesList(uses, latest) {
  const behind = (use) => isBehind(use, latest);
  const sorted = [...uses.filter(behind), ...uses.filter((use) => !behind(use))];
  const chips = serviceChips(sorted, latest, isPublic());
  return el("div", { class: "uses" }, ...sorted.flatMap((use, i) => [
    chips[i],
    behind(use) ? putInButton(use.deployment) : el("span", { class: "muted" }, use.problem ? "" : t("service.current")),
  ]));
}

/** The items of the menu that puts what is open in a deployment that does not have it, or in a new one. */
const putItems = (deployments) => [
  ...deployments.map((name) => el("button", { onclick: putting(name) }, icon("deployments"), t("service.put_in_named", { name }))),
  el("button", { onclick: putting(null) }, icon("add"), t("service.put_in_new")),
];

/** Puts in a deployment, or in a new one if it is null, the latest version of the open function, or the open chain, saved first. */
async function putOpenIn(deployment) {
  if ($("work").hidden) return; // the user has moved on
  if (!isChain(fn.id)) return await putIn(deployment, "functions", fn.name, fn.latest);
  if (!(await saveAll())) return;
  const { functions, chains } = await api("GET", `/projects/${project}/parts`);
  if (!Object.hasOwn(chains, fn.name)) throw new Error(t("service.chain_unreadable", { name: fn.name })); // or the version would be without it
  const used = fn.functions.map((f) => f.name);
  await putIn(deployment, "chains", fn.name, chains[fn.name], functions.filter((f) => used.includes(f.name)));
}

/** The label of something in the sidebar, which opens its page. */
const itemChip = (id, parts, image) => chip(id.split("/")[0], nameOf(id), parts, { href: `#/${project}/${id}`, image });
const variablesChip = (name) => {
  const image = groups.includes(name) ? sign(icon("groups"), t("group.title")) : sign(icon("variables"), t("sidebar.variables"));
  return itemChip(`variables/${name}`, [], image);
};

const COUNTS = {
  deployments: ["count.deployment", "count.deployments"],
  functions: ["count.function", "count.functions"],
  chains: ["count.chain", "count.chains"],
  calls: ["count.call", "count.calls"],
  errors: ["count.error", "count.errors"],
  files: ["count.file", "count.files"],
};
const countText = (kind, count) => t(COUNTS[kind][count === 1 ? 0 : 1], { count: formatNumber(count) });
const contentsText = (functions, chains) => [countText("functions", functions), ...(chains ? [countText("chains", chains)] : [])].join(", ");
const callsText = ({ calls, errors }) => [countText("calls", calls), ...(errors ? [", ", el("span", { class: "error" }, countText("errors", errors))] : [])];

/** The full address of what answers there, with a button to copy it where the browser allows it: on localhost or with HTTPS. */
function address(path) {
  const copy = action(async () => {
    await navigator.clipboard.writeText(functionsOrigin() + path);
    toast(t("address.copied"));
  });
  const button = el("button", { class: "square", "data-tip": "address.copy", "aria-label": t("address.copy"), onclick: copy }, icon("copy"));
  return el("span", { class: "address" }, el("span", {}, el("span", { class: "host" }, functionsOrigin()), path), ...(navigator.clipboard ? [button] : []));
}

/** A link for each deployment that has something in service, as the service lists them. `latest` is the newest version of a function.
 * `open` says whether anyone can call it according to the project: if not, a deployment that still answers anyone has the globe. */
function serviceChips(uses, latest = null, open = true) {
  return uses.map((use) => {
    const { deployment, version, problem, paused } = use;
    const parts = problem
      ? [stoppedPart()]
      : [
          version && part("version functions", [icon("functions"), versionName(version)], t("service.function_version", { version })),
          isBehind(use, latest) && newerPart(version && latest),
          paused !== null && part("paused", icon("pause"), t("paused.short")),
          use.public && !open && part("open variables", icon("public"), t("public.hint")),
        ];
    return itemChip(`deployments/${deployment}`, parts);
  });
}

const nameInput = () => el("input", { required: true, pattern: NAME, autocomplete: "off", spellcheck: "false", title: t("name.hint") });

async function newFunction() {
  const found = await api("GET", "/templates");
  const name = nameInput();
  const group = (label, builtin) => {
    const options = found.filter((f) => f.builtin === builtin).map((f) => el("option", { value: f.name }, f.title));
    return options.length ? [el("optgroup", { label }, ...options)] : [];
  };
  const template = el("select", { "aria-describedby": "template-about" }, ...group(t("templates.builtin"), true), ...group(t("templates.own"), false));
  const about = el("p", { id: "template-about", class: "muted" });
  const describe = () => (about.textContent = found.find((f) => f.name === template.value).description);
  template.onchange = describe;
  describe();
  const content = [el("label", {}, t("name.label"), name), el("label", {}, t("new_function.template"), template), about];
  const send = () => api("POST", `/projects/${project}/functions`, { name: name.value, template: template.value });
  if (!(await askAndSend(t("new_function.title"), content, [t("action.create"), icon("add")], name, send))) return;
  await loadSidebar();
  tab = "code";
  await openFunction(`functions/${name.value}`);
}

async function uploadPackage() {
  const input = el("input", { type: "file", accept: ".zip,application/zip", required: true });
  const getTemplate = action(() => download("/packages/template", `${t("package.example")}.zip`));
  const content = [
    el("p", {}, t("package.upload_text")),
    el("button", { type: "button", onclick: getTemplate }, icon("download"), t("package.get_template")),
    el("label", {}, t("package.file"), input),
  ];
  if (!(await ask(t("package.upload"), content, [["ok", t("package.continue"), icon("go")]]))) return;

  const file = input.files[0];
  const found = await api("POST", `/projects/${project}/packages/inspect`, file);
  const count = found.filter((f) => f.state === "new").length;
  const list = el("ul", {}, ...found.map((f) => el("li", {}, el("strong", {}, f.name), ...describePackage(f).map((text) => el("p", { class: "muted" }, text)))));
  const notes = found.some((f) => f.extra) ? [el("p", {}, t("package.extra"))] : [];
  if (!(await ask(file.name, [list, ...notes], count ? [["ok", t("package.confirm", { count }), icon("upload")]] : []))) return;

  const created = await api("POST", `/projects/${project}/packages`, file);
  await loadSidebar();
  toast(t("package.done", { names: created.join(", ") || "0" }));
  if (created.length) await openFunction(`functions/${created[0]}`);
}

function describePackage({ state, files, version, variables }) {
  if (state === "exists") return [t("package.exists")];
  if (state === "invalid") return [t("package.invalid")];
  if (state === "empty") return [t("package.empty")];
  const texts = [version ? t("package.new_published", { files, version }) : t("package.new_draft", { files })];
  if (variables.length) texts.push(t("package.fill_in", { names: variables.join(", ") }));
  return texts;
}

/** For work done on the copy on disk: offers to save first. False if the user stopped. */
async function savedFirst() {
  if (!functionHasUnsaved()) return true;
  if (!(await ask(t("unsaved.title"), t("unsaved.text", { name: fn.name }), [["save", t("action.save"), icon("save")]]))) return false;
  return await saveEverything();
}

async function downloadFunction() {
  if (!(await savedFirst())) return;
  const option = (label) => {
    const input = el("input", { type: "checkbox" });
    return [input, el("label", {}, input, el("span", {}, label))];
  };
  const [logs, withLogs] = option(t("package.logs"));
  const [history, withHistory] = option(t("package.history"));
  const text = fn.latest ? t("package.contains_version", { version: fn.latest }) : t("package.contains_draft");
  if (!(await ask(t("package.download"), [el("p", {}, text), withLogs, withHistory], [["ok", t("package.get"), icon("download")]]))) return;

  const query = new URLSearchParams(Object.entries({ logs, history }).filter(([, input]) => input.checked).map(([key]) => [key, "1"]));
  await download(`${functionPath("/package")}?${query}`, `${fn.name}.zip`);
}

async function newChain() {
  const name = nameInput();
  const send = () => api("POST", `/projects/${project}/chains`, { name: name.value });
  if (!(await askAndSend(t("new_chain.title"), el("label", {}, t("name.label"), name), [t("action.create"), icon("add")], name, send))) return;
  await loadSidebar();
  tab = "code";
  await openFunction(`chains/${name.value}`);
}

async function duplicate() {
  if (!(await savedFirst())) return;
  const name = nameInput();
  const text = t(isChain(fn.id) ? "duplicate.chain" : "duplicate.function");
  const content = [el("p", {}, text), el("label", {}, t("name.label"), name)];
  const send = () => api("POST", functionPath("/duplicate"), { name: name.value });
  if (!(await askAndSend(t("duplicate.title", { name: fn.name }), content, [t("action.duplicate"), icon("duplicate")], name, send))) return;
  await loadSidebar();
  await openFunction(`${fn.id.split("/")[0]}/${name.value}`);
}

async function saveAsTemplate() {
  if (!(await savedFirst())) return;
  const name = nameInput();
  name.value = fn.name;
  const description = el("input", { maxlength: "120", autocomplete: "off" });
  const content = [el("p", {}, t("save_template.text")), el("label", {}, t("name.label"), name), el("label", {}, t("templates.description"), description)];
  const send = () => api("POST", "/templates", { name: name.value, description: description.value, project, function: fn.name });
  if (!(await askAndSend(t("save_template.title"), content, [t("action.save"), icon("save")], name, send))) return;
  toast(t("save_template.done", { name: name.value }));
}

/** Deletes the open function or chain. */
async function deleteOpen() {
  const { id, name } = fn;
  const text = t(isChain(id) ? "delete.chain" : "delete.function", { name });
  const zip = isChain(id) ? [] : [["zip", t("package.download"), icon("download")]];
  const answer = await ask(t("delete.title"), el("p", {}, text), [...zip, ["ok", t("action.delete"), icon("delete")]]);
  if (answer === "zip") return await downloadFunction();
  if (!answer) return;
  await api("DELETE", functionPath());
  closeFunction();
  await loadSidebar();
  await leaveFor(`/${project}`);
  await showProject();
}

/* ---------- tabs ---------- */

function tabs() {
  if (!isChain(fn.id)) return TABS;
  const { code, test, log } = TABS;
  return { code, test, log };
}

async function showTab(key) {
  tab = key;
  setAddress(`/${project}/${fn.id}`, `/${tab}`);
  showPage("work", fn.id);
  const unsaved = unsavedTabs();
  renderTabs($("tabs"), Object.entries(tabs()).map(([k, label]) => ({ key: k, label: t(label), unsaved: unsaved[k] })), tab, queued(showTab));
  for (const k of Object.keys(TABS)) $(`tab-${k}`).hidden = k !== tab;
  $("result").hidden = tab !== "code" && tab !== "test";
  if (tab === "settings") await refreshForm();
  if (tab === "log") await loadCalls();
  if (tab === "versions") await renderVersions();
}

/* ---------- dashboard ---------- */

const formatNumber = (number, options) => number.toLocaleString(language, options);

/** When each column of the chart starts, in local time: the last 24 hours, or the last days, today included. */
function chartEdges(days) {
  const now = new Date();
  if (days > 1) return Array.from({ length: days }, (_, i) => new Date(now.getFullYear(), now.getMonth(), now.getDate() - days + 1 + i));
  const hour = now.setMinutes(0, 0, 0);
  return Array.from({ length: 24 }, (_, i) => new Date(hour - (23 - i) * 3_600_000));
}

/** The project, the period and the trials chosen in the page, as its address has them. */
function chosenStats() {
  const days = Number($("period").value);
  const of = $("dashboard-project").value;
  const chosen = [...(of ? [`project=${of}`] : []), ...(days > 1 ? [`days=${days}`] : []), ...($("with-tests").checked ? ["tests=1"] : [])].join("&");
  return chosen && `?${chosen}`;
}

/** Of all the projects, or only of one. `wanted` has what its address says; without it, those chosen in the page. */
async function showDashboard(wanted = null) {
  if (!(await canLeavePage())) return;
  const [choice, projects] = [$("dashboard-project"), [...$("project-choice").options].map(({ value }) => value)];
  const of = wanted ? wanted.get("project") : choice.value;
  redraw(choice, choice.options[0].cloneNode(true), ...projects.map((name) => el("option", {}, name)));
  choice.value = projects.includes(of) ? of : "";
  if (wanted) {
    const options = [...$("period").options];
    (options.find((o) => o.value === wanted.get("days")) ?? options[0]).selected = true;
    $("with-tests").checked = wanted.get("tests") === "1";
  }
  const chosen = chosenStats();
  renderProjectPlaces();
  const days = Number($("period").value);
  const edges = chartEdges(days);
  const query = new URLSearchParams(edges.map((edge) => ["edge", edge / 1000]));
  if ($("with-tests").checked) query.set("tests", "1");
  if (choice.value) query.set("project", choice.value);
  const { totals, functions, chains, timeline } = await api("GET", `/dashboard?${query}`);

  setAddress("dashboard", chosen);
  showPage("dashboard");
  $("dashboard").classList.toggle("one-project", Boolean(query.get("project")));
  $("total-calls").textContent = formatNumber(totals.calls);
  $("total-errors").textContent = formatErrors(totals);
  $("total-typical").textContent = totals.calls ? formatDuration(totals.typical) : "–";
  $("stats-functions").replaceChildren(...functions.map(statsRow));
  if (!functions.length) $("stats-functions").append(el("tr", {}, el("td", { colSpan: 8, class: "muted" }, t("dashboard.empty"))));
  $("stats-chains").replaceChildren(...chains.map(statsRow));
  $("chain-stats").hidden = !chains.length;
  renderChart(edges, timeline, days);
}

const formatDuration = (ms) => `${formatNumber(ms)} ms`;
const formatErrors = ({ calls, errors }) =>
  errors ? `${formatNumber(errors)} (${formatNumber(errors / calls, { style: "percent", maximumFractionDigits: 1 })})` : "0";

function statsRow(stats) {
  const id = isChain(stats.name) ? stats.name : `functions/${stats.name}`;
  // a chain can be only in the deployment, no longer in the project
  const gone = isChain(id) && !stats.in_project;
  const href = `#/${stats.project}/${gone && stats.deployment ? `deployments/${stats.deployment}` : id}/log`;
  const name = el("a", { class: "place quiet", href, title: t("dashboard.open_log") }, nameOf(stats.name));
  return el("tr", { onclick: ({ target }) => target.closest("a") || name.click() }, // the click on the name arrives here too
    el("td", {}, name),
    el("td", { class: "name of-project" }, stats.project),
    el("td", { class: "name" }, stats.deployment ?? t("log.trial")),
    el("td", {}, formatNumber(stats.calls)),
    el("td", { class: stats.errors ? "error" : "" }, formatErrors(stats)),
    el("td", {}, formatDuration(stats.typical)),
    el("td", {}, formatDuration(stats.slow)),
    el("td", {}, formatDate(stats.last)),
  );
}

/** The top of the scale: 2, 4, 10, 20, 40, 100…, so that its half is a round number too. */
function chartTop(values) {
  const highest = Math.max(...values);
  let top = 2;
  while (top < highest) top *= String(top).startsWith("4") ? 2.5 : 2;
  return top;
}

const gridLines = (top, format) =>
  [0, top / 2, top].map((value) => {
    const line = el("div", { class: "grid" }, el("span", {}, format(value)));
    line.style.bottom = `${(value / top) * 100}%`;
    return line;
  });

function renderChart(edges, timeline, days) {
  const format = days > 1 ? { day: "numeric", month: "short" } : { hour: "2-digit", minute: "2-digit" };
  const names = edges.map((edge) => edge.toLocaleString(language, format));
  const top = chartTop(timeline.map(({ calls }) => calls));

  const part = (kind, count) => {
    const node = el("div", { class: kind });
    node.style.height = `${(count / top) * 100}%`;
    return node;
  };
  const every = { 1: 4, 7: 1, 30: 5 }[days];
  const bands = timeline.map(({ calls, errors }, i) =>
    el("div",
      {
        class: "band",
        onmouseenter: () => ($("chart-detail").textContent = t("dashboard.detail", { when: names[i], calls: formatNumber(calls), errors: formatNumber(errors) })),
        onmouseleave: () => ($("chart-detail").textContent = ""),
      },
      ...(errors ? [part("errors", errors)] : []),
      ...(calls > errors ? [part("calls", calls - errors)] : []),
      ...((timeline.length - 1 - i) % every ? [] : [el("span", {}, names[i])]),
    ),
  );
  $("chart-detail").textContent = "";
  $("chart").replaceChildren(...gridLines(top, formatNumber), ...bands);
  $("chart-data").replaceChildren(
    ...timeline.map(({ calls, errors }, i) => el("tr", {}, el("td", {}, names[i]), el("td", {}, formatNumber(calls)), el("td", {}, formatNumber(errors)))),
  );
}

/* ---------- monitor ---------- */

const HOUR = 3600;
const REFRESH = 10; // seconds, like the samples of the service
const MB = 1024 ** 2;
const DISK_PARTS = { functions: "monitor.disk_functions", log: "monitor.disk_log", libraries: "monitor.disk_libraries" };
const NOT_ISOLATED = { outside: "isolation.outside", ubuntu: "isolation.ubuntu", refused: "isolation.refused" };
const formatPercent = (value) => formatNumber(value / 100, { style: "percent", maximumFractionDigits: 1 });
const formatTime = (seconds, options = {}) => new Date(seconds * 1000).toLocaleTimeString(language, options);

function formatSize(bytes) {
  if (!bytes) return "0 MB";
  const [unit, name] = [[MB * MB, "TB"], [MB * 1024, "GB"], [MB, "MB"]].find(([size]) => bytes >= size) ?? [1024, "KB"];
  return `${formatNumber(bytes / unit, { maximumFractionDigits: unit <= MB && bytes >= 10 * unit ? 0 : 1 })} ${name}`;
}

async function showMonitor() {
  if (!(await canLeavePage())) return;
  const live = await api("GET", "/monitor");
  setAddress("monitor");
  showPage("monitor");
  renderMonitor(live);
  action(loadDisk)(); // it can take a while: the rest of the page must not wait
}

let monitorTimer;
/** Reads the new samples, then again after a while, as long as the page is open. */
async function refreshMonitor() {
  if ($("monitor").hidden) return;
  if ($("app").hidden || document.hidden) return scheduleMonitor();
  try {
    renderMonitor(await api("GET", "/monitor"));
  } catch (e) {
    scheduleMonitor();
    throw e;
  }
}

function scheduleMonitor() {
  clearTimeout(monitorTimer);
  monitorTimer = setTimeout(action(refreshMonitor), REFRESH * 1000);
}

/** What can happen when the functions are not isolated, and why they are not. */
const notIsolated = (reason) => `${t("isolation.risk")} ${t(NOT_ISOLATED[reason])}`;

/** Whether each function runs in its box, and if not why: the message of bwrap goes in as text. */
function renderIsolation({ active, reason, detail }) {
  $("isolation-state").className = `guard ${active ? "on" : "off"}`;
  redraw($("isolation-state"), icon(active ? "confirm" : "warning"), t(active ? "isolation.on" : "isolation.off"));
  $("isolation-text").textContent = active ? t("isolation.on_detail") : notIsolated(reason);
  $("isolation-how").hidden = reason !== "ubuntu";
  $("isolation-said").hidden = reason !== "refused" || !detail;
  redraw($("isolation-said"), detail); // left alone while it does not change, or a selection to copy would be lost
}

function renderMonitor({ available, samples, cores, memory_limit, isolation, engine_silent: silent }) {
  scheduleMonitor();
  renderIsolation(isolation);
  $("monitor-silent").replaceChildren(silentNotice(silent));
  $("monitor-unavailable").hidden = available || silent !== null;
  for (const node of document.querySelectorAll("#monitor .usage")) node.hidden = !available;
  if (!available) return;
  const last = silent === null && samples.at(-1); // never old numbers as if they were current
  $("cpu-now").textContent = last ? formatPercent(last.cpu) : "–";
  $("memory-now").textContent = last ? formatSize(last.memory) : "–";
  $("cpu-limit").textContent = t("monitor.cores", { count: formatNumber(cores) });
  $("memory-limit").textContent = t("monitor.of", { size: formatSize(memory_limit) });
  renderUsage("cpu", samples.map(({ time, cpu }) => [time, cpu]), formatPercent);
  renderUsage("memory", samples.map(({ time, memory }) => [time, memory / MB]), (value) => formatSize(value * MB));
  $("usage-data").replaceChildren(
    ...samples.toReversed().map(({ time, cpu, memory }) => el("tr", {}, el("td", {}, formatTime(time)), el("td", {}, formatPercent(cpu)), el("td", {}, formatSize(memory)))),
  );
}

/** Draws the last hour. `points` holds pairs of time and value. */
function renderUsage(id, points, format) {
  const end = points.at(-1)?.[0] ?? Date.now() / 1000;
  const top = chartTop(points.map(([, value]) => value));
  const x = (time) => (1 - (end - time) / HOUR) * 100;
  const svg = (tag, props, ...children) => {
    const node = document.createElementNS("http://www.w3.org/2000/svg", tag);
    for (const [key, value] of Object.entries(props)) node.setAttribute(key, value);
    node.append(...children);
    return node;
  };
  // a new stretch after an interruption, for example while the computer was asleep
  const stretches = [];
  points.forEach(([time, value], i) => {
    if (!i || time - points[i - 1][0] > 3 * REFRESH) stretches.push([]);
    stretches.at(-1).push([x(time), 100 - (value / top) * 100]);
  });
  const shapes = stretches.flatMap((stretch) => {
    const line = `M${stretch.map((point) => point.join(" ")).join("L")}`;
    return [svg("path", { class: "area", d: `${line}L${stretch.at(-1)[0]} 100L${stretch[0][0]} 100Z` }), svg("path", { d: line })];
  });
  const hours = [0, 25, 50, 75, 100].map((position) => {
    const label = el("span", { class: "hour" }, formatTime(end - (1 - position / 100) * HOUR, { hour: "2-digit", minute: "2-digit" }));
    label.style.left = `${position}%`;
    return label;
  });
  const cursor = el("div", { class: "cursor", hidden: true });
  const plot = el("div",
    {
      class: "plot",
      onpointermove: (e) => {
        if (!points.length) return;
        const box = plot.getBoundingClientRect();
        const wanted = end - (1 - (e.clientX - box.left) / box.width) * HOUR;
        const [time, value] = points.reduce((best, point) => (Math.abs(point[0] - wanted) < Math.abs(best[0] - wanted) ? point : best));
        cursor.hidden = false;
        cursor.style.left = `${x(time)}%`;
        $(`${id}-detail`).textContent = `${formatTime(time)} · ${format(value)}`;
      },
      onpointerleave: () => {
        cursor.hidden = true;
        $(`${id}-detail`).textContent = "";
      },
    },
    svg("svg", { viewBox: "0 0 100 100", preserveAspectRatio: "none" }, ...shapes), cursor, ...hours,
  );
  $(`${id}-detail`).textContent = "";
  $(`${id}-chart`).replaceChildren(...gridLines(top, format), plot);
}

async function loadDisk() {
  const parts = await api("GET", "/monitor/disk");
  $("disk").replaceChildren(
    ...parts.map(({ name, used, free, total }) => el("tr", {}, el("td", {}, t(DISK_PARTS[name])), ...[used, free, total].map((size) => el("td", {}, formatSize(size))))),
  );
}

/* ---------- files ---------- */

/** The files with a tab: the fixed ones, then `fn.tabs`, which are the others in the order they were opened. */
const openTabs = () => (isChain(fn.id) ? [...fn.files.keys()] : [...FIXED, ...fn.tabs].filter((path) => fn.files.has(path)));

function renderFiles() {
  const open = openTabs();
  const twice = (path) => open.filter((other) => nameOf(other) === nameOf(path)).length > 1;
  const items = open.map((path) => (
    { key: path, label: twice(path) ? path : nameOf(path), title: path, unsaved: isDirty(fn.files.get(path)), closable: fn.tabs.includes(path) }
  ));
  renderTabs($("files"), items, fn.path, queued(openFile), queued(closeTab));
  fadeTabs();
  if (fn.path) localStorage.setItem(tabsKey(), JSON.stringify({ tabs: fn.tabs, path: fn.path }));
  $("open-files").lastElementChild.textContent = t("files.open", { count: formatNumber(fn.files.size) });
  markUnsaved();
  drawFiles();
}

/** The row of the tabs fades where there are others. */
function fadeTabs() {
  const row = $("files");
  row.classList.toggle("more-before", row.scrollLeft > 2);
  row.classList.toggle("more-after", row.scrollLeft + row.clientWidth < row.scrollWidth - 2);
}

/** Closes a tab, not its file. With unsaved edits it asks first, so that a file with edits always has its tab. */
async function closeTab(path) {
  const file = fn.files.get(path);
  if (isDirty(file) && !(await offerToSave(path, () => saveFile(path)))) return;
  if (fn.path === path) {
    const open = openTabs();
    await openFile(open[open.indexOf(path) + 1] ?? open[open.indexOf(path) - 1]);
  }
  if (file.fingerprint === null) forgetFile(path); // it was only here
  fn.tabs = fn.tabs.filter((other) => other !== path);
  file.model?.dispose();
  Object.assign(file, { model: null, editable: undefined, view: null }); // read again when it is opened
  renderFiles();
}

/** Replaces the text of an open file, keeping the undo history. */
function replaceText({ model }, text) {
  model.pushEditOperations([], [{ range: model.getFullModelRange(), text }], () => null);
}

/** Puts the content read from the server into the file, keeping the undo history if it is open. */
function setContent(file, { text, fingerprint }) {
  file.fingerprint = fingerprint;
  if (text === null) {
    file.model?.dispose();
    file.model = null;
    file.editable = false;
    return;
  }
  file.editable = true;
  if (!file.model) {
    const uri = monaco.Uri.from({ scheme: "draft", path: `/${fn.id}/${file.path}` });
    file.model = monaco.editor.createModel(text, undefined, uri);
    file.model.onDidChangeContent(() => {
      renderFiles();
      checkSyntax(file);
    });
    checkSyntax(file);
  } else if (file.model.getValue(undefined, true) !== text) {
    replaceText(file, text);
  }
  file.savedVersion = file.model.getAlternativeVersionId();
}

async function loadFile(path) {
  const owner = fn;
  const file = owner.files.get(path);
  if (file.editable === undefined) {
    const content = await api("GET", functionPath(`/files/${encodePath(path)}`));
    if (owner === fn && file.editable === undefined) setContent(file, content);
  }
  return file;
}

async function openFile(path) {
  if (!path) {
    fn.path = null;
    editor.setModel(null);
    return renderFiles();
  }
  const owner = fn;
  const file = await loadFile(path);
  if (owner !== fn) return;
  if (fn.path) fn.files.get(fn.path) && (fn.files.get(fn.path).view = editor.saveViewState());
  const another = fn.path !== path;
  fn.path = path;
  if (!openTabs().includes(path)) fn.tabs.push(path);
  $("editor").hidden = !file.editable;
  $("not-editable").hidden = file.editable;
  editor.setModel(file.model ?? null);
  if (path === "function.yaml") markSettings();
  if (file.view) editor.restoreViewState(file.view);
  renderFiles();
  if (another) $("files").querySelector("[aria-selected=true]").scrollIntoView({ block: "nearest", inline: "nearest" });
}

function forgetFile(path) {
  fn.files.get(path)?.model?.dispose();
  fn.files.delete(path);
  fn.tabs = fn.tabs.filter((other) => other !== path); // if it comes back, it is another file
}

/** Brings a file to the state found on disk: null if it is gone. */
async function applyDisk(path, current) {
  if (current) {
    if (!fn.files.has(path)) fn.files.set(path, { path });
    setContent(fn.files.get(path), current);
  } else forgetFile(path);
  if (fn.path === path) await openFile(current ? path : openTabs()[0]);
  renderFiles();
}

/** Asks which copy to keep. Resolves to the content to continue from, or null to stop. */
async function resolveConflict(what, current, mine) {
  const text = current ? t("conflict.changed", { name: what }) : t("conflict.deleted", { name: what });
  const answer = await ask(t("conflict.title"), el("p", {}, text), [
    ["disk", current ? t("conflict.disk") : t("conflict.accept"), icon("refresh")],
    ["mine", t("conflict.mine"), icon("save")],
  ]);
  if (!answer) return null;
  return { text: answer === "mine" ? mine : (current?.text ?? null), fingerprint: current?.fingerprint ?? null, mine: answer === "mine" };
}

/** Saves one file. False if the user stopped at a conflict. */
async function saveFile(path) {
  const file = fn.files.get(path);
  if (!isDirty(file)) return true;
  for (;;) {
    const text = file.model.getValue(undefined, true);
    const version = file.model.getAlternativeVersionId();
    try {
      const saved = await api("PUT", functionPath(`/files/${encodePath(path)}`), { text, fingerprint: file.fingerprint });
      file.fingerprint = saved.fingerprint;
      file.savedVersion = version;
      renderFiles();
      if (path === "function.yaml") await refreshSettings();
      if (isChain(fn.id)) await refreshChain();
      return true;
    } catch (e) {
      if (e.status !== 409) throw e;
      if (!(await applyConflict(path, e.current, text))) return false;
      if (!fn.files.has(path) || !isDirty(file)) return true;
    }
  }
}

async function applyConflict(path, current, text) {
  const choice = await resolveConflict(path, current, text);
  if (!choice) return false;
  if (choice.mine) fn.files.get(path).fingerprint = choice.fingerprint;
  else {
    await applyDisk(path, current);
    await (path === "function.yaml" ? refreshSettings() : isChain(fn.id) ? refreshChain() : refreshForm());
  }
  return true;
}

/** False if the user stopped at a conflict. */
async function saveFiles() {
  for (const [path, file] of [...fn.files]) if (isDirty(file) && !(await saveFile(path))) return false;
  return true;
}

/** Saves files and settings, which is all that running and publishing need. False if something was not saved. */
async function saveAll() {
  if (!(await saveFiles()) || !(await saveSettings())) return false;
  if (tab === "versions" && $("diff-unsaved")) await action(showDiff)(); // it was waiting for this; if it fails, the rest goes on
  return true;
}

/**
 * Saves the open test too, if it was edited, and before the settings: when these are refused it is already saved.
 * Returns { test }, the name of the test or "" without one, or false if something was not saved.
 */
async function saveEverything() {
  if (!(await saveFiles())) return false;
  const test = fn.testDirty ? await saveTest() : "";
  return test !== null && (await saveAll()) && { test };
}

/** Looks for changes made with other editors: refreshes untouched files, asks about the others. True if the list of the versions has changed. */
async function syncWithDisk() {
  if (!fn || $("app").hidden) return;
  const detail = await api("GET", functionPath());
  const newer = versionsChanged(detail);
  const onDisk = new Map(detail.files.map((f) => [f.path, f]));
  Object.assign(fn, {
    latest: detail.latest, versions: detail.versions, stash: detail.stash, settings: detail.settings, functions: detail.functions, deployments: detail.deployments, public: detail.public,
  });
  renderKind();
  renderHeader();
  renderChainVersions();
  for (const [path, found] of onDisk) {
    const file = fn.files.get(path);
    if (file) Object.assign(file, { size: found.size, is_text: found.is_text });
    if (!file) fn.files.set(path, { ...found });
    else if (file.editable === undefined) file.fingerprint = found.fingerprint;
    else if (file.fingerprint !== found.fingerprint) {
      const current = await api("GET", functionPath(`/files/${encodePath(path)}`));
      if (isDirty(file)) await applyConflict(path, current, file.model.getValue(undefined, true));
      else setContent(file, current);
    }
  }
  for (const [path, file] of [...fn.files]) {
    if (onDisk.has(path)) continue;
    if (isDirty(file)) {
      if (file.fingerprint !== null) await applyConflict(path, null, file.model.getValue(undefined, true));
    } else forgetFile(path);
  }
  await refreshForm();
  await openFile(fn.files.has(fn.path) ? fn.path : openTabs()[0]);
  return newer;
}

const syntaxTimers = new WeakMap();
function checkSyntax(file) {
  if (!file.path.endsWith(".py")) return;
  clearTimeout(syntaxTimers.get(file));
  syntaxTimers.set(
    file,
    setTimeout(async () => {
      const { model } = file;
      if (!model || model.isDisposed()) return;
      const version = model.getVersionId();
      const { error } = await api("POST", "/syntax", { text: model.getValue() }).catch(() => ({ error: null }));
      if (model.isDisposed() || model.getVersionId() !== version) return;
      mark(model, "syntax", error && { line: error.line, column: error.column, message: error.message });
    }, 500),
  );
}

function mark(model, owner, error) {
  if (!error) return monaco.editor.setModelMarkers(model, owner, []);
  const line = Math.min(error.line, model.getLineCount());
  const column = Math.min(error.column ?? model.getLineFirstNonWhitespaceColumn(line) ?? 1, model.getLineMaxColumn(line));
  monaco.editor.setModelMarkers(model, owner, [
    {
      severity: monaco.MarkerSeverity.Error,
      message: error.message,
      startLineNumber: line,
      startColumn: column || 1,
      endLineNumber: line,
      endColumn: model.getLineMaxColumn(line),
    },
  ]);
}

/* ---------- tests ---------- */

const parsePairs = (text) =>
  text.split("\n").filter((l) => l.trim()).map((line) => {
    const at = line.indexOf("=");
    return at < 0 ? [line.trim(), ""] : [line.slice(0, at).trim(), line.slice(at + 1)];
  });
const formatPairs = (pairs) => pairs.map(([k, v]) => `${k}=${v}`).join("\n");

function defaultTest(id = fn.id, settings = fn.settings) {
  const methods = isChain(id) ? ["POST"] : (settings?.values.methods ?? METHODS);
  const method = methods.includes("POST") ? "POST" : methods[0];
  const empty = method === "GET";
  return { method, path: "", params: [], type: empty ? "" : "application/json", body: empty ? "" : "{}", fields: [], files: [] };
}

/** Reads a saved test. Tests can be written by hand: params and fields may be objects, the body may be JSON. */
function readTest(text) {
  const test = JSON.parse(text);
  const pairs = (value) => (Array.isArray(value) ? value : Object.entries(value ?? {})).map(([k, v]) => [String(k), String(v)]);
  const files = test.files ?? [];
  if (Array.isArray(test) || !files.every((f) => typeof f.base64 === "string")) throw new TypeError("not a test");
  const body = test.body ?? "";
  return {
    method: String(test.method ?? "GET"),
    path: String(test.path ?? ""),
    params: pairs(test.params),
    type: String(test.type ?? (body === "" ? "" : "application/json")),
    body: typeof body === "string" ? body : JSON.stringify(body, null, 2),
    fields: pairs(test.fields),
    files,
    variables: test.variables?.toString(), // missing in the tests saved before it existed
  };
}

function chooseTest(name) {
  const saved = fn.tests.find((t) => t.name === name);
  let test;
  try {
    test = saved ? readTest(saved.text) : defaultTest();
  } catch {
    test = defaultTest();
    toast(t("test.unreadable", { name }), "error");
  }
  fn.test = saved ? name : "";
  fn.testDirty = false;
  renderTestChoice();
  $("test-name").value = fn.test;
  const methods = [...new Set([...(isChain(fn.id) ? ["POST"] : METHODS), test.method])];
  $("test-method").replaceChildren(...methods.map((m) => el("option", {}, m)));
  $("test-method").value = test.method;
  $("test-path").value = test.path;
  $("test-params").value = formatPairs(test.params);
  if ([...$("test-type").options].every((o) => o.value !== test.type)) $("test-type").append(el("option", { value: test.type }, test.type));
  $("test-type").value = test.type;
  $("test-body").value = test.type === FORM ? formatPairs(test.fields) : test.body;
  fn.testFiles = test.files;
  renderVariablesChoice(test.variables);
  renderTestBody();
}

/** Puts in the list a test as it has just been written on the disk. */
function listTest(test) {
  fn.tests = [...fn.tests.filter((t) => t.name !== test.name), test].sort((a, b) => (a.name < b.name ? -1 : 1));
}

/** Before showing another test. False if the user stopped. */
const canLeaveTest = async () => !fn.testDirty || (await offerToSave($("test-name").value || t("test.unnamed"), async () => (await saveTest()) !== null));

/** Opens a function on a test that another page has just saved. */
async function openTest(id, test) {
  if (id === fn?.id) { // its tests were read before
    listTest(test);
    renderTestChoice();
    if (!(await canLeaveTest())) return;
  }
  await openFunction(id, "test");
  if (id !== fn?.id) return; // the user has stayed on what was open
  chooseTest(test.name);
  focusPage(); // the button that was pressed is in the other one
}

function renderTestChoice() {
  $("test-choice").replaceChildren(
    ...fn.tests.map((t) => el("option", { value: t.name }, t.name)),
    ...(fn.tests.length ? [el("hr"), el("option", { value: "" }, t("test.new"))] : [el("option", { value: "" }, t("test.unnamed"))]),
  );
  $("test-choice").value = fn.test;
  $("delete-test").disabled = !fn.test;
}

function renderTestBody() {
  const type = $("test-type").value;
  $("test-body-label").hidden = !type;
  $("test-body-title").replaceChildren(...fieldName(type === FORM ? t("test.fields") : t("test.body")));
  $("test-files-box").hidden = type !== FORM;
  $("test-files").replaceChildren(
    ...fn.testFiles.map((file, i) =>
      el("li", {}, `${file.field}: ${file.name}`,
        el("button", { type: "button", "aria-label": t("test.remove_file", { name: file.name }), onclick: () => {
          fn.testFiles = fn.testFiles.filter((_, j) => j !== i);
          fn.testDirty = true;
          renderTestBody();
        } }, icon("delete"), t("test.remove"))),
    ),
  );
}

function currentTest() {
  const type = $("test-type").value;
  const test = { method: $("test-method").value, path: $("test-path").value.trim(), params: parsePairs($("test-params").value), type, variables: $("variables-choice").value };
  if (type === FORM) return { ...test, fields: parsePairs($("test-body").value), files: fn.testFiles };
  return { ...test, body: type ? $("test-body").value : "" };
}

async function addTestFile() {
  const file = $("test-file").files[0];
  if (!file) return;
  const url = await new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(reader.result);
    reader.onerror = () => reject(new Error(t("test.file_unreadable", { name: file.name })));
    reader.readAsDataURL(file);
  });
  const base64 = url.slice(url.indexOf(",") + 1);
  fn.testFiles = [...fn.testFiles, { field: $("test-file-field").value || "file", name: file.name, type: file.type, base64 }];
  fn.testDirty = true;
  $("test-file").value = "";
  renderTestBody();
}

/** The name of a test saved without one: its method and the first free number. */
const freeTestName = (method, tests) => {
  for (let i = 1; ; i++) if (!tests.some(({ name }) => name === `${method} ${i}`)) return `${method} ${i}`;
};

/** Saves the open test. Returns its name, or "" if the user accepted that it had been deleted, or null if the user stopped. */
async function saveTest() {
  const invented = freeTestName($("test-method").value, fn.tests);
  const read = () => [$("test-name").value.trim() || invented, JSON.stringify(currentTest(), null, 2)];
  const [name, written] = read();
  if (name.includes("/")) throw new Error(t("test.slash"));
  let fingerprint = fn.tests.find((t) => t.name === name)?.fingerprint ?? null;
  if (fingerprint && name !== fn.test) {
    if (!(await ask(t("test.replace_title"), el("p", {}, t("test.replace_text", { name })), [["ok", t("test.replace"), icon("save"), "loses"]]))) return null;
  }
  let text = written;
  for (;;) {
    try {
      const saved = await api("PUT", functionPath(`/tests/${encodeURIComponent(name)}`), { text, fingerprint });
      listTest({ name, text, fingerprint: saved.fingerprint });
      break;
    } catch (e) {
      if (e.status !== 409) throw e;
      const choice = await resolveConflict(`${name}.json`, e.current, text);
      if (!choice) return null;
      if (choice.text === null) {
        fn.tests = fn.tests.filter((t) => t.name !== name);
        chooseTest(fn.tests[0]?.name ?? "");
        return "";
      }
      ({ text, fingerprint } = choice);
    }
  }
  if (text !== written) chooseTest(name); // the copy on disk
  else {
    // the form is not filled again: with Ctrl+S one can save while writing in it, and go on
    const [nameNow, now] = read();
    fn.test = name;
    fn.testDirty = nameNow !== name || now !== written;
    $("test-name").value ||= name;
    renderTestChoice();
  }
  return name;
}

async function deleteTest() {
  const test = fn.tests.find((t) => t.name === fn.test);
  if (!(await ask(t("test.delete_title"), el("p", {}, t("test.delete_text", { name: test.name })), [["ok", t("action.delete"), icon("delete")]]))) return;
  await api("DELETE", functionPath(`/tests/${encodeURIComponent(test.name)}`), { fingerprint: test.fingerprint });
  fn.tests = fn.tests.filter((t) => t !== test);
  chooseTest(fn.tests[0]?.name ?? "");
}

/** For the trials of a chain: which version of each of its functions to use, at first all drafts. */
function renderChainVersions() {
  const used = fn.functions ?? [];
  $("chain-versions").hidden = !used.length;
  const box = $("chain-versions").lastElementChild;
  redraw(
    box,
    ...used.map(({ name, versions }) => {
      const select = el("select", { "data-step": name, onchange: () => (fn.chosen[name] = select.value) },
        el("option", { value: "draft" }, t("log.draft")), ...versions.map((version) => el("option", { value: version }, versionName(version))));
      return el("label", {}, el("span", {}, name), " ", select);
    }),
  );
  [...box.querySelectorAll("select")].forEach((select, i) => {
    const { name, versions } = used[i];
    select.value = versions.includes(fn.chosen[name]) ? fn.chosen[name] : "draft";
  });
}

async function refreshChain() {
  const { functions, deployments, public: open } = await api("GET", functionPath());
  Object.assign(fn, { functions, deployments, public: open });
  renderKind();
  renderHeader();
  renderChainVersions();
}

/** The headers that say what a trial must use. */
function trialHeaders() {
  const versions = [...$("chain-versions").querySelectorAll("select")].map((select) => `${select.dataset.step}=${select.value}`);
  const chosen = $("variables-choice").value;
  return { ...(chosen && { "x-litefunc-variables": chosen }), ...(versions.length && { "x-litefunc-versions": versions.join(",") }) };
}

/* ---------- run and publish ---------- */

function renderBusy() {
  if (!fn) return;
  const work = busy.get(functionPath());
  for (const id of ["save", "run", "publish", "delete"]) $(id).disabled = Boolean(work);
  for (const button of document.querySelectorAll("#versions-box .load, .put-in")) button.disabled = Boolean(work);
  $("run").lastElementChild.textContent = work === "run" ? t("action.busy") : t("action.run");
  $("publish").lastElementChild.textContent = work === "publish" ? t("action.publishing") : t("action.publish");
}

/** A control that is disabled while it works loses the focus. Returns what gives it back, unless the user has moved on. */
const holdFocus = () => {
  const { activeElement: focused } = document;
  return () => document.activeElement === document.body && focused.focus();
};

/** Runs or publishes the open function, or puts it in a deployment. Meanwhile the user can open another one: messages then name the first. */
async function withBusy(kind, work) {
  const path = fn && functionPath();
  if (!path || busy.has(path)) return;
  busy.set(path, kind);
  const giveBack = holdFocus();
  renderBusy();
  try {
    await work(path);
  } catch (e) {
    if (isOpen(path) || e.status === 401) throw e;
    toast(t("result.other", { name: nameOf(path), message: errorText(e) }), "error");
  } finally {
    busy.delete(path);
    renderBusy();
    if (isOpen(path)) giveBack(); // or the same button would now work on another function
  }
}

function buildRequest(test, path, headers = {}) {
  if (test.path && !test.path.startsWith("/")) throw new Error(t("test.path_start"));
  if (test.path.split("/").some((p) => p === "." || p === "..")) throw new Error(t("test.path_dots"));
  const query = new URLSearchParams(test.params).toString();
  const url = `/api${path}${encodePath(test.path)}${query && `?${query}`}`;
  const options = { method: test.method, headers: { "Accept-Language": language, ...headers, ...credentials() }, redirect: "manual" };
  if (test.method === "GET" || test.method === "HEAD" || !test.type) return [url, options];
  if (test.type === FORM) {
    options.body = new FormData();
    for (const [name, value] of test.fields) options.body.append(name, value);
    for (const f of test.files) {
      const bytes = Uint8Array.from(atob(f.base64), (c) => c.charCodeAt(0));
      options.body.append(f.field, new Blob([bytes], { type: f.type }), f.name);
    }
  } else {
    options.headers["Content-Type"] = test.type;
    options.body = test.body;
  }
  return [url, options];
}

const noResult = () => ({ shown: "result", result: [el("p", { class: "muted" }, t("result.hint"))], log: [], errors: [] });

function clearResult() {
  $("outcome").textContent = "";
  fn.result = noResult();
  renderResult();
}

/** What prevented the action stays on the page: the message at the bottom goes away after a few seconds. */
function showFailure(e) {
  $("outcome").textContent = t("result.failed");
  $("outcome").className = "error";
  Object.assign(fn.result, { shown: "errors", result: [el("p", { class: "muted" }, t("result.see_errors"))], errors: [el("pre", { class: "error" }, errorText(e))] });
  renderResult();
}

const run = () =>
  withBusy("run", async (path) => {
    const request = await inTurn(async () => {
      clearResult(); // the previous result must not pass for the one of this run
      let built;
      try {
        if (!(await saveAll())) return null;
        built = buildRequest(currentTest(), functionPath("/run"), trialHeaders());
      } catch (e) {
        if (e.status === 401) throw e;
        showFailure(e);
        throw e;
      }
      $("outcome").textContent = t("action.busy");
      $("outcome").className = "muted";
      for (const file of fn.files.values()) if (file.model) mark(file.model, "run", null);
      if (tab !== "code" && tab !== "test") await showTab("code");
      return built;
    });
    if (!request) return;
    try {
      await showResponse(await fetch(...request), path, request[1].headers);
    } catch (e) {
      if (isOpen(path)) $("outcome").textContent = "";
      throw e;
    }
  });

/** Reads the response of a trial, ready to be shown by renderResult. Null if the token among the headers `sent` has expired. */
async function readResponse(response, name, sent) {
  const redirect = response.type === "opaqueredirect";
  const callId = response.headers.get("x-call-id");
  if (response.status === 401 && !callId) {
    loggedOut(sent);
    return null;
  }
  const type = response.headers.get("content-type") ?? "";
  const blob = await response.blob();
  const call = callId && (await api("GET", `/calls/${callId}`).catch(() => null)); // calls refused before starting are not logged
  let error = null;
  if (!response.ok && type.startsWith("application/json")) {
    const body = await blob.text().then(JSON.parse).catch(() => null);
    if (body?.error?.call && body.error.call === callId) error = body.error; // an engine error, not a response of the function
    else if (!callId) error = body?.error;
  }
  let result;
  if (redirect) result = [el("p", {}, t("result.redirect_text"))];
  else if (error) result = [el("p", { class: "muted" }, t("result.see_errors"))];
  else result = await renderBody(blob, type, name);

  const ok = response.ok || redirect;
  const missing = JSON.parse(response.headers.get("x-missing-variables") ?? "[]").join(", ");
  const status = redirect ? t("result.redirect") : `${ok ? t("result.ok") : t("result.failed")} ${response.status}${call ? `, ${call.duration_ms} ms` : ""}`;
  const outcome = missing ? `${status} · ${t("result.missing", { names: missing })}` : status;
  return {
    ok,
    outcome,
    error,
    shown: error ? "errors" : "result",
    result,
    log: call?.log ? [el("pre", {}, call.log)] : [el("p", { class: "muted" }, t("result.no_messages"))],
    errors: error ? [el("pre", { class: "error" }, error.step ? t("result.step", error) : error.message)] : [el("p", { class: "muted" }, t("result.no_errors"))],
  };
}

async function showResponse(response, path, sent) {
  const read = await readResponse(response, nameOf(path), sent);
  if (!read) return;
  if (!isOpen(path)) return toast(t("result.other", { name: nameOf(path), message: read.outcome }), read.ok ? "done" : "error"); // the user has opened another function
  $("outcome").textContent = read.outcome;
  $("outcome").className = read.ok ? "" : "error";
  if (read.error) read.errors.push(...linkToLine(read.error));
  fn.result = read;
  renderResult();
}

async function renderBody(blob, type, name) {
  const kind = type.split(";")[0].trim().toLowerCase();
  if (!blob.size) return [el("p", { class: "muted" }, t("result.empty"))];
  // opened in a tab the blob has the type given here, not the response's: in "image/png;x, text/html" that would be a page
  if (/^image\/(?!svg)[\w.+-]+$/.test(kind)) return [el("img", { src: URL.createObjectURL(new Blob([blob], { type: kind })), alt: t("result.image") })];
  if (/^text\/|json$|xml$|javascript$/.test(kind) && blob.size < 2_000_000) {
    const charset = /charset=([^;]+)/i.exec(type)?.[1].trim() ?? "utf-8";
    let text = await blob.arrayBuffer().then((b) => new TextDecoder(charset).decode(b)).catch(() => blob.text());
    if (kind.endsWith("json")) {
      try {
        text = JSON.stringify(JSON.parse(text), null, 2);
      } catch { /* shown as it is */ }
    }
    return [el("p", { class: "muted" }, type), el("pre", {}, text)];
  }
  const text = t("result.size", { type: kind || t("result.no_type"), size: blob.size.toLocaleString(language) });
  // opened in a tab, a response of its own type could run as a page of the console: as bytes it can only be saved
  const file = new Blob([blob], { type: "application/octet-stream" });
  return [el("p", {}, text), el("a", { href: URL.createObjectURL(file), download: t("result.file_name", { name }) }, icon("download"), " ", t("result.download"))];
}

/** Marks the line of the draft where the error happened, and offers to go there. */
function linkToLine(error) {
  const [, path, line] = /\(([^()]+), \S+ (\d+)\)$/.exec(error.message) ?? [];
  const file = fn.files.get(path);
  if (!file) return [];
  const show = async (reveal) => {
    const { model } = await loadFile(path);
    if (!model) return;
    mark(model, "run", { line: Number(line), message: error.message });
    if (!reveal) return;
    await showTab("code");
    await openFile(path);
    editor.revealLineInCenter(Number(line));
    editor.setPosition({ lineNumber: Number(line), column: model.getLineFirstNonWhitespaceColumn(Number(line)) || 1 });
    editor.focus();
  };
  queued(() => show(false))();
  return [el("p", {}, el("button", { type: "button", onclick: queued(() => show(true)) }, icon("go"), t("result.go_to", { path, line })))];
}

/** Shows a result in the page of the functions, or in another one, whose elements have a prefix. */
function renderResult(result = fn.result, prefix = "") {
  renderTabs($(`${prefix}result-tabs`), Object.entries(RESULT_TABS).map(([key, label]) => ({ key, label: t(label) })), result.shown, (key) => {
    result.shown = key;
    renderResult(result, prefix);
  });
  $(`${prefix}result-body`).replaceChildren(...result[result.shown]);
}

const publish = () =>
  withBusy("publish", async (path) => {
    const inService = fn.deployments.some((use) => !use.problem);
    if (!(await inTurn(saveAll))) return;
    const of = project;
    let version, created;
    try {
      ({ version, created } = await api("POST", `${path}/publish`));
    } catch (e) {
      if (isOpen(path) && e.status !== 401) {
        await inTurn(async () => {
          clearResult();
          if (tab !== "code" && tab !== "test") {
            // the others do not show the result; but another page, where something may be being written, stays
            if ($("work").hidden) tab = "code";
            else await showTab("code");
          }
          showFailure(e);
        });
      }
      throw e;
    }
    const done = { name: nameOf(path), version };
    if (!created) return toast(t("publish.same", done), "note");
    toast(inService ? t("publish.done_in_service", done) : t("publish.done", done));
    const listed = await api("GET", `/projects/${of}/functions`);
    if (of === project) {
      functions = listed;
      renderFunctions(); // the icon says how the latest version starts
    }
    if (isOpen(path)) await inTurn(refreshVersions);
  });

/* ---------- settings ---------- */

const SETTINGS = ["timeout", "memory", "max_request", "methods", "tags", "schedule", "retry", "public", "variables"];

/*
 * fn.form holds, for each field, the value on disk when the field was last filled. A field that differs
 * from it was changed by the user; a value on disk that differs from it was changed elsewhere.
 * Libraries need none of this: the field edits the open requirements.txt directly.
 */

function formValues() {
  const methods = [...$("methods").querySelectorAll(":checked")].map((c) => c.value);
  return {
    timeout: $("timeout").value,
    memory: $("memory").value,
    max_request: $("max_request").value,
    methods: methods.sort().join(" "),
    tags: $("tags").value,
    schedule: JSON.stringify(readSchedule()),
    retry: JSON.stringify(readRetry()),
    public: String($("access-anyone").checked),
    variables: JSON.stringify(readRequired()),
  };
}

/** The variables that the function needs, or null. */
function readRequired() {
  const names = $("required").value.split("\n").map((name) => name.trim()).filter(Boolean);
  return names.length ? { names, strict: $("strict").checked } : null;
}

/** Without names there is nothing to be strict about. */
const checkRequired = () => ($("strict").disabled = !readRequired());

/** The same values as last read from disk. */
function diskValues() {
  const { timeout, memory, max_request, methods, tags, schedule, retry, public: open, variables } = fn.settings.values;
  return {
    timeout: String(timeout),
    memory: String(memory),
    max_request: String(max_request),
    methods: [...methods].sort().join(" "),
    tags: tags.join(", "),
    schedule: JSON.stringify(schedule),
    retry: JSON.stringify(retry),
    public: String(open),
    variables: JSON.stringify(variables && { names: variables.names, strict: variables.strict }),
  };
}

function changedFields() {
  const now = formValues();
  return Object.keys(now).filter((key) => fn.form[key] !== undefined && now[key] !== fn.form[key]);
}

function showField(key, value) {
  if (fn.form[key] === value && !changedFields().includes(key)) return;
  fn.form[key] = value;
  if (key === "schedule") return showSchedule(JSON.parse(value));
  if (key === "retry") return showRetry(JSON.parse(value));
  if (key === "variables") {
    const { names, strict } = JSON.parse(value) ?? { names: [], strict: false };
    $("required").value = names.join("\n");
    $("strict").checked = strict;
    return checkRequired();
  }
  if (key === "public") return ($(value === "true" ? "access-anyone" : "access-token").checked = true);
  if (key !== "methods") {
    $(key).value = value;
    return;
  }
  const chosen = value.split(" ").filter(Boolean);
  $("methods").replaceChildren(
    ...[...new Set([...METHODS, ...chosen])].map((m) => el("label", {}, el("input", { type: "checkbox", value: m, checked: chosen.includes(m) }), m)),
  );
}

/** Above the form: why the file cannot be read, and why the service refused the last settings. */
function showRefusal(reason = fn.refused) {
  fn.refused = reason;
  const { error } = fn.settings;
  $("settings-error").textContent = [error && t("form.rewrite", { error }), reason].filter(Boolean).join("\n");
  const rewrite = $("rewrite-settings");
  if (!error && document.activeElement === rewrite) $("timeout").focus(); // the button goes away
  rewrite.hidden = !error;
}

/** Shows what is on disk, except in the fields changed by the user. */
async function refreshForm() {
  if (isChain(fn.id)) return;
  const listed = functions.find((f) => f.name === fn.name);
  const { tags } = fn.settings.values;
  if (listed && String(listed.tags) !== String(tags)) {
    listed.tags = tags;
    renderFunctions();
  }
  renderKind();
  renderHeader();
  const requirements = fn.files.has("requirements.txt") ? await loadFile("requirements.txt") : null;
  const text = requirements?.model?.getValue(monaco.editor.EndOfLinePreference.LF) ?? "";
  if ($("requirements").value !== text) $("requirements").value = text;
  $("requirements").disabled = Boolean(requirements && !requirements.model);

  showRefusal();
  const now = formValues();
  const changed = changedFields();
  for (const [key, value] of Object.entries(diskValues())) if (!changed.includes(key) || now[key] === value) showField(key, value);
}

async function refreshSettings() {
  fn.settings = (await api("GET", functionPath())).settings;
  markSettings();
  await refreshForm();
}

/** In the editor, the line of function.yaml that is wrong. */
function markSettings() {
  const { model } = fn.files.get("function.yaml") ?? {};
  const { error, line } = fn.settings;
  if (model) mark(model, "settings", error && { line: line ?? 1, message: error });
}

function editRequirements() {
  const path = "requirements.txt";
  if (!fn.files.has(path)) {
    fn.files.set(path, { path });
    setContent(fn.files.get(path), { text: "", fingerprint: null });
  }
  const file = fn.files.get(path);
  if (file.model) replaceText(file, $("requirements").value);
}

/** Asks about the fields changed both here and on disk. False if the user stopped. */
async function settle() {
  const now = formValues();
  const disk = diskValues();
  const both = changedFields().filter((k) => disk[k] !== fn.form[k] && disk[k] !== now[k]);
  if (!both.length) return true;
  const choice = await resolveConflict("function.yaml", {}, "");
  if (!choice) return false;
  for (const key of both) {
    if (choice.mine) fn.form[key] = disk[key];
    else showField(key, disk[key]);
  }
  return true;
}

/** Saves the fields changed by the user. `repair` rewrites an unreadable function.yaml. False if the user stopped. */
async function saveSettings(repair = false) {
  repair &&= Boolean(fn.settings.error);
  if (!repair && !changedFields().length) {
    if (fn.refused) showRefusal(""); // what was refused is no longer in the form
    return true;
  }
  if (!$("settings-form").checkValidity()) {
    await showTab("settings"); // the explanation shows only on a visible field
    $("settings-form").reportValidity();
    return false;
  }

  while (repair || changedFields().length) {
    if (fn.settings.error && !repair) throw new Error(t("form.broken"));
    if (!(await settle())) return false;
    const now = formValues();
    const keys = SETTINGS.filter((k) => repair || now[k] !== fn.form[k]);
    if (!keys.length) break;
    const separators = { methods: " ", tags: "," };
    const list = (k) => now[k].split(separators[k]).map((v) => v.trim()).filter(Boolean);
    const read = (k) => (k in separators ? list(k) : ["schedule", "retry", "public", "variables"].includes(k) ? JSON.parse(now[k]) : Number(now[k]));
    const values = Object.fromEntries(keys.map((k) => [k, read(k)]));
    const fingerprint = fn.files.get("function.yaml")?.fingerprint ?? null;
    let current;
    let conflict = false;
    try {
      current = await api("PUT", functionPath("/settings"), { values, fingerprint });
      for (const key of keys) fn.form[key] = now[key];
    } catch (e) {
      if (e.status !== 409) {
        if (e.status !== 401) showRefusal(errorText(e));
        throw e;
      }
      conflict = true;
      ({ current } = e);
    }
    await applyDisk("function.yaml", current);
    await refreshSettings();
    if (conflict && repair) throw new Error(t("form.changed"));
    repair = false;
  }
  showRefusal("");
  return true;
}

/* ---------- log ---------- */

/** What started a call, if it was a schedule, and which attempt it is after the first. */
const launchText = ({ schedule, attempt }) =>
  [schedule && t("log.schedule", { number: schedule }), attempt > 1 && t("log.attempt", { number: attempt })].filter(Boolean).join(" · ");

async function loadCalls() {
  const owner = fn;
  const errors = $("only-errors").checked;
  await showCalls("", functionPath("/calls"), {
    filters: errors ? { errors: 1 } : {},
    caption: errors ? t("log.caption_errors") : t("log.caption"),
    empty: errors ? t("log.no_errors") : t("log.empty"),
    who: (call) => {
      const { test, deployment, deployment_version: version } = call;
      const used = isChain(owner.id) || call.version === "draft" ? call.version.split(", ").map(versionName).join(", ") : versionChip("functions", call.version);
      return [dotted(test && t("log.trial"), deployment && chip("deployments", deployment, [versionPart(version)]), launchText(call), call.token_name), used];
    },
    left: () => owner !== fn,
  });
}

const CALLS = 100;

/** The latest calls or, with [side, time], the closest ones "before" or "after" it. And whether there are `more` beyond them. */
async function readCalls(address, filters, [side, time] = []) {
  const query = new URLSearchParams(filters);
  if (!filters.recorded) query.set("limit", CALLS + 1); // one more says that there are others. Those recorded come all together
  if (side) query.set(side, time);
  const calls = await api("GET", `${address}?${query}`);
  const more = !filters.recorded && calls.length > CALLS;
  if (more) calls.splice(side === "after" ? 0 : -1, 1);
  return { calls, more };
}

/**
 * Fills the log of a page, whose elements have a `prefix`: the latest calls or, if a time is chosen, those up to that
 * minute. The two buttons add the ones before and after those on the page. They start from a time and not from a number of
 * rows, which would change as new calls arrive.
 *
 * `who` gives the contents of the second and third column, and `head` is the name of the third. A click on a call shows its
 * whole number and its log, then `open` gets the call: null as long as none is chosen. `left` says if the page has gone.
 */
async function showCalls(prefix, address, { filters, caption, empty, who, head = t("log.version"), open = () => {}, left = () => false }) {
  const [table, text, newer, older, until] = ["calls", "call-log", "newer", "older", "log-until"].map((id) => $(prefix + id));
  until.parentElement.hidden = Boolean(filters.recorded);
  const end = !filters.recorded && until.value && until.validity.valid ? new Date(until.value).getTime() / 1000 + 60 : null; // with its whole minute
  const { calls, more } = await readCalls(address, filters, end === null ? [] : ["before", end]);
  const top = calls[0]?.start ?? end;
  const above = end !== null && (await api("GET", `${address}?${new URLSearchParams({ ...filters, after: top, limit: 1 })}`)).length > 0;
  if (left()) return;

  let chosen;
  const row = (call) => {
    const show = action(async () => {
      const click = (chosen = {});
      const { log } = await api("GET", `/calls/${call.id}`);
      if (chosen !== click || !line.isConnected) return; // meanwhile another one was chosen, or the same one again, or the list was read again
      for (const other of table.children) other.setAttribute("aria-current", String(other === line));
      const token = call.token && t("log.token", { name: call.token_name, id: call.token });
      text.replaceChildren(el("span", { class: "muted" }, ...dotted(t("log.number", { id: call.id }), token)), `\n\n${log || t("result.no_messages")}`);
      open(call);
    });
    const [from, version] = who(call);
    const line = el("tr", {},
      el("td", {}, el("button", { onclick: show }, formatDate(call.start)), el("code", { class: "muted" }, call.id), call.recorded ? sign(icon("debug"), t("debug.recorded")) : ""),
      el("td", {}, ...from),
      el("td", { "data-head": head }, version),
      el("td", { "data-head": t("log.status"), class: call.status >= 400 ? "error" : "" }, String(call.status)),
      el("td", { "data-head": t("log.duration") }, `${call.duration_ms} ms`),
      el("td", { "data-head": t("monitor.cpu") }, call.cpu_ms === null ? "–" : `${call.cpu_ms} ms`),
      el("td", { "data-head": t("monitor.memory") }, call.memory === null ? "–" : formatSize(call.memory)),
      el("td", {}, call.error ?? ""),
    );
    return line;
  };

  $(`${prefix}log-caption`).textContent = caption;
  text.textContent = t("log.choose");
  open(null);
  const nothing = el("tr", {}, el("td", { colSpan: 8, class: "muted" }, end === null ? empty : t("log.none_until")));
  table.replaceChildren(...(calls.length ? calls.map(row) : [nothing]));
  table.parentElement.parentElement.scrollTop = 0;

  const edges = { before: calls.at(-1)?.start, after: top };
  for (const [button, side, beyond] of [[older, "before", more], [newer, "after", above]]) {
    button.hidden = !beyond;
    button.onclick = queued(async () => {
      const first = table.firstElementChild;
      const found = await readCalls(address, filters, [side, edges[side]]);
      if (!first.isConnected || left()) return; // the list was read again
      button.hidden = !found.more;
      if (!found.calls.length) return; // the last ones have expired
      const rows = found.calls.map(row);
      const box = table.parentElement.parentElement;
      const below = box.scrollHeight - box.scrollTop;
      if (side === "before") table.append(...rows);
      else table.prepend(...rows);
      nothing.remove();
      if (side === "after") box.scrollTop = box.scrollHeight - below; // what was being read stays where it is
      edges[side] = found.calls.at(side === "before" ? -1 : 0).start;
      rows.at(side === "before" ? 0 : -1).querySelector("button").focus({ preventScroll: side === "after" }); // the reading goes on from there, and the button may go away
    }, false);
  }
}

/* ---------- versions ---------- */

const versionsChanged = ({ versions, stash }) => JSON.stringify([versions, stash]) !== JSON.stringify([fn.versions, fn.stash]);

async function refreshVersions() {
  const { latest, versions, stash, deployments } = await api("GET", functionPath());
  const changed = versionsChanged({ versions, stash });
  Object.assign(fn, { latest, versions, stash, deployments });
  renderHeader();
  if (tab === "versions" && changed) await renderVersions(); // comparing big files can take seconds
}

/** The buttons of a version, or of a draft kept aside. */
const sideButtons = (side, ...others) =>
  el("div", { class: "row" },
    el("button", { class: "square", "data-tip": "versions.compare", "aria-label": t("versions.compare"), onclick: queued(() => showDiff(side, "draft")) }, icon("compare")),
    el("button", { class: "load", disabled: busy.has(functionPath()), onclick: queued(() => loadDraft(side)) }, icon("edit"), t("stash.load")),
    ...others,
  );

/** The versions and the drafts kept aside, with the comparison of the two sides that are chosen. */
async function renderVersions() {
  $("versions").replaceChildren(
    ...fn.versions.map(({ version, date }) => el("tr", {}, el("td", {}, versionChip("functions", version)), el("td", {}, formatDate(date)), el("td", {}, sideButtons(version)))),
  );
  if (!fn.versions.length) $("versions").replaceChildren(el("tr", {}, el("td", { colSpan: 3, class: "muted" }, t("versions.never"))));

  $("stash-title").hidden = !fn.stash.length;
  $("stashes").replaceChildren(
    ...fn.stash.map((stash) =>
      el("tr", {},
        el("td", {}, stashName(stash)),
        el("td", {}, formatDate(stash.date)),
        el("td", {}, sideButtons(stash.id, el("button", { onclick: queued(() => deleteStash(stash)) }, icon("delete"), t("action.delete")))),
      ),
    ),
  );

  const sides = ["draft", ...fn.versions.map((v) => v.version), ...fn.stash.map((s) => s.id)];
  $("diff-bar").hidden = $("diff").hidden = sides.length < 2;
  for (const [id, initial] of [["diff-from", sides[1]], ["diff-to", "draft"]]) {
    const { value: chosen, dataset } = $(id);
    $(id).replaceChildren(...sides.map((side) => el("option", { value: side }, sideName(side))));
    $(id).value = sides.includes(chosen) && chosen !== dataset.initial ? chosen : initial; // the latest version may be a new one
    dataset.initial = initial;
  }
  if (sides.length > 1) await showDiff();
}

const stashName = ({ name, version }) => name || (version ? t("stash.before", { version }) : t("stash.unnamed"));

function sideName(side) {
  const stash = fn.stash.find((s) => s.id === side);
  return stash ? `${stashName(stash)}, ${formatDate(stash.date)}` : versionName(side);
}

async function stashDraft() {
  if (!(await savedFirst())) return;
  const name = el("input", { maxlength: 60, autocomplete: "off" });
  const content = [el("p", {}, t("stash.text")), el("label", {}, t("stash.name"), name)];
  if (!(await ask(t("stash.action"), content, [["ok", t("stash.save"), icon("stash")]]))) return;
  await api("POST", functionPath("/stash"), { label: name.value });
  await refreshVersions();
  toast(t("stash.done"));
}

/** Puts a version, or a draft kept aside, in the draft. No question: the service keeps the current draft aside. */
async function loadDraft(side) {
  if (!(await savedFirst())) return;
  const name = fn.stash.some((s) => s.id === side) ? stashName(fn.stash.find((s) => s.id === side)) : side;
  const { changed, stashed } = await api("POST", functionPath("/load"), { side });
  await syncWithDisk();
  toast(changed ? t(stashed ? "stash.loaded_kept" : "stash.loaded", { name }) : t("stash.already", { name }), changed ? "done" : "note");
  await renderVersions();
}

async function deleteStash(stash) {
  const text = t("stash.delete_text", { name: stashName(stash) });
  if (!(await ask(t("stash.delete_title"), el("p", {}, text), [["ok", t("action.delete"), icon("delete")]]))) return;
  await api("DELETE", functionPath(`/stash/${stash.id}`));
  await refreshVersions();
}

let compared = null; // the comparison on the page: { before, after, found }

function closeDiff() {
  for (const id of ["diff-from", "diff-to"]) $(id).replaceChildren();
  clearDiff();
}

function clearDiff() {
  compared = null;
  $("diff-summary").textContent = "";
  $("diff").replaceChildren();
}

/** Compares two versions, or a version and the draft. Never saves by itself: opening a tab must not write anything. */
async function showDiff(before = $("diff-from").value, after = $("diff-to").value) {
  // before any waiting: the user may choose again in the meantime
  $("diff-from").value = before;
  $("diff-to").value = after;
  clearDiff(); // it may show other sides, or the draft of before
  if ([before, after].includes("draft") && draftHasUnsaved()) {
    const saveAndCompare = queued(async () => {
      if ((await saveAll()) && document.activeElement === document.body) $("diff").focus(); // the button is gone
    });
    $("diff").replaceChildren(
      el("div", { id: "diff-unsaved", class: "row" }, el("p", {}, t("diff.unsaved")), el("button", { onclick: saveAndCompare }, icon("save"), t("diff.save"))),
    );
    return;
  }
  compared = { before, after, found: await api("GET", functionPath(`/diff/${before}/${after}`)) };
  await renderDiff();
  $("diff").scrollTop = 0;
}

/** One file under the other, over the whole width. */
async function renderDiff() {
  if (!compared) return;
  const { before, after, found } = compared;
  const files = await Promise.all(found.map(diffFile));
  const count = (kind) => files.reduce((sum, file) => sum + file.querySelectorAll(`tr.${kind}`).length, 0);
  $("diff-summary").textContent = files.length ? t("diff.summary", { files: files.length, added: count("added"), removed: count("removed") }) : "";
  const same = el("p", { class: "muted" }, t("diff.same", { before: sideName(before), after: sideName(after) }));
  $("diff").replaceChildren(...(files.length ? files : [same]));
}

/** The lines of a file as HTML, with the colours of the editor. */
async function colouredLines(text, path) {
  const language = monaco.languages.getLanguages().find((l) => l.extensions?.some((x) => path.endsWith(x)))?.id;
  return (await monaco.editor.colorize(text, language ?? "plaintext", { tabSize: 4 })).split("<br/>");
}

async function diffFile({ path, state, before, after, hunks }) {
  const states = { added: t("diff.added"), removed: t("diff.removed"), changed: t("diff.changed") };
  const title = el("summary", {}, el("strong", {}, path), el("span", { class: "muted" }, states[state]));
  if (!hunks?.length) {
    const why = hunks === null ? t("diff.not_text") : state === "changed" ? t("diff.endings") : t("diff.empty");
    return el("details", { open: true }, title, el("p", { class: "notice" }, why));
  }
  const [old, now] = await Promise.all([colouredLines(before, path), colouredLines(after, path)]);
  const row = (kind, sign, oldNumber, newNumber, html) => {
    const line = el("td", { class: "line" });
    line.innerHTML = html; // the only HTML written by the page: the editor made it, and it escapes the text of the file
    return el("tr", { class: kind }, el("td", { class: "number" }, oldNumber), el("td", { class: "number" }, newNumber), el("td", { class: "sign" }, sign), line);
  };
  const range = (from, to) => `${to > from ? from + 1 : from},${to - from}`;
  const rows = [];
  for (const hunk of hunks) {
    const [[, i1, , j1], [, , i2, , j2]] = [hunk[0], hunk.at(-1)]; // the tag, then i1, i2, j1, j2
    rows.push(el("tr", { class: "hunk" }, el("td", { colSpan: 4 }, `@@ -${range(i1, i2)} +${range(j1, j2)} @@`)));
    for (const [tag, fromOld, toOld, fromNew, toNew] of hunk) {
      if (tag === "equal") {
        for (let i = 0; i < toOld - fromOld; i++) rows.push(row("", "", fromOld + i + 1, fromNew + i + 1, now[fromNew + i]));
        continue;
      }
      for (let i = fromOld; i < toOld; i++) rows.push(row("removed", "−", i + 1, "", old[i]));
      for (let i = fromNew; i < toNew; i++) rows.push(row("added", "+", "", i + 1, now[i]));
    }
  }
  return el("details", { open: true }, title, el("table", {}, el("tbody", {}, ...rows)));
}

/* ---------- startup ---------- */

/** Why the console does not open, in words for the user. */
class BootError extends Error {}

const loadScript = (src) =>
  new Promise((resolve, reject) => document.head.append(el("script", { src, onload: resolve, onerror: () => reject(new BootError(t("editor.missing"))) })));

async function loadMonaco() {
  const base = "/console/monaco/min/vs";
  // the language file is a plain script and must come before the editor; without it the editor is in English
  if (language !== "en") await loadScript(`${base}/nls/lang/${language}.js`).catch(console.warn);
  await loadScript(`${base}/loader.js`);
  window.require.config({ paths: { vs: base } });
  return await new Promise((resolve, reject) =>
    window.require(["vs/editor/editor.main"], (loaded) => resolve(loaded?.editor ? loaded : window.monaco), (cause) => reject(new BootError(t("editor.failed"), { cause }))),
  );
}

const save = action(async () => {
  if (!fn || busy.has(functionPath())) return;
  toast(""); // the message of the time before must not pass for the one of this time
  const saved = await inTurn(saveEverything);
  if (!saved) return;
  const { test: name } = saved;
  if (isChain(fn.id)) toast(name ? t("files.chain_saved_with_test", { name }) : t("files.chain_saved"));
  else if (fn.settings.error) toast(t("files.saved_wrong", { error: fn.settings.error }), "note", true);
  else toast(name ? t("files.saved_with_test", { name }) : t("files.saved"));
});

function connect() {
  $("save").onclick = save;
  $("run").onclick = action(run);
  $("publish").onclick = action(publish);
  $("refresh-dashboard").onclick = queued(() => showDashboard(), false);
  $("refresh-monitor").onclick = queued(showMonitor, false);
  for (const id of ["dashboard-project", "period", "with-tests"]) $(id).onchange = queued(() => showDashboard(), false);
  $("project-choice").onchange = queued(changeProject, false);
  for (const id of ["new-project", "first-project", "home-new-project"]) $(id).onclick = queued(newProject, false);
  $("delete-project").onclick = queued(deleteProject, false);
  $("skip").onclick = focusPage;
  connectTooltips();
  connectMenus();
  connectPlaces();
  showSidebar(!localStorage.getItem(NARROW_KEY));
  $("toggle-sidebar").onclick = () => showSidebar($("app").classList.contains("narrow-sidebar"));
  for (const group of ["deployments", "functions", "chains", "variables", "server"]) connectGroup(group);
  for (const id of ["new-function", "start-function"]) $(id).onclick = queued(newFunction);
  for (const id of ["upload", "start-upload"]) $(id).onclick = queued(uploadPackage);
  $("download").onclick = queued(downloadFunction);
  $("duplicate").onclick = queued(duplicate);
  $("save-template").onclick = queued(saveAsTemplate);
  $("delete").onclick = queued(deleteOpen);
  $("new-chain").onclick = queued(newChain);
  connectPages();
  connectCompose();
  connectVariablesPage();
  connectGroupPage();
  connectSchedule();
  connectTokens();
  connectActivity();
  connectSettings();
  connectFiles();
  $("files").onscroll = fadeTabs;
  new ResizeObserver(fadeTabs).observe($("files"));
  $("variables-choice").onchange = () => {
    localStorage.setItem(choiceKey(), $("variables-choice").value);
    if (fn.test) fn.testDirty = true; // it is part of the saved test
  };
  $("refresh-log").onclick = $("only-errors").onchange = queued(loadCalls);
  $("log-until").onchange = queued(({ target }) => !target.validity.rangeUnderflow && loadCalls()); // a year being typed: 0002, 0020, 0202
  $("logout").onclick = queued(async () => {
    if (!(await canLeave())) return;
    sessionStorage.removeItem(TOKEN_KEY); // it stays valid: it is only forgotten here
    forgetUnsaved();
    location.reload();
  });

  $("delete-test").onclick = queued(deleteTest);
  $("test-form").oninput = (e) => {
    if (!e.target.closest("#test-file, #test-file-field, #chain-versions")) fn.testDirty = true; // the others are not part of the test
  };
  $("test-type").onchange = renderTestBody;
  $("test-file").onchange = queued(addTestFile);
  $("test-choice").onchange = queued(async () => {
    const name = $("test-choice").value;
    if (!(await canLeaveTest())) {
      $("test-choice").value = fn.test;
      return;
    }
    chooseTest(name);
    if (!name) await showTab("test");
  });

  $("stash").onclick = queued(stashDraft);
  for (const id of ["diff-from", "diff-to"]) $(id).onchange = queued(() => showDiff());

  $("requirements").oninput = editRequirements;
  $("settings-form").oninput = () => showRefusal("");
  $("required").oninput = checkRequired;
  $("rewrite-settings").onclick = queued(async () => {
    for (const path of ["function.yaml", "requirements.txt"]) if (fn.files.has(path) && !(await saveFile(path))) return;
    if (await saveSettings(true)) toast(t("form.saved"));
  });
  for (const event of ["input", "change", "click"]) $("work").addEventListener(event, markUnsaved); // after the handler of the control

  window.addEventListener("focus", queued(async () => (await syncWithDisk()) && tab === "versions" && (await renderVersions())));
  window.addEventListener("focus", queued(() => !$("app").hidden && !$("variables-page").hidden && openVariables($("variables-title").textContent), false));
  window.addEventListener("focus", queued(() => !$("app").hidden && !$("group-page").hidden && !openForm && openGroup($("group-title").textContent), false));
  // between the two events the browser takes the focus away if the address is also an id, as for the pages of the server
  window.addEventListener("popstate", () => window.addEventListener("hashchange", holdFocus(), { once: true }));
  window.addEventListener("hashchange", () => {
    closeFiles();
    const [dialog, follow] = [$("dialog"), queued(() => followAddress(), false)];
    if (!dialog.open) return follow();
    dialog.addEventListener("close", follow, { once: true }); // after the answer has reached who was asking
    dialog.close(); // like Cancel
  });
  window.addEventListener("beforeunload", (e) => hasUnsaved() && e.preventDefault());
  window.addEventListener(
    "keydown",
    (e) => {
      if (!(e.ctrlKey || e.metaKey) || e.altKey || e.shiftKey || $("app").hidden || $("dialog").open || $("files-dialog").open) return;
      const commands = $("work").hidden ? {} : { s: save, Enter: action(run) };
      for (const page of ["variables", "group"]) if (!$(`${page}-page`).hidden) commands.s = $(`save-${page}`).onclick;
      const command = commands[e.key];
      if (!command) return;
      e.preventDefault();
      e.stopPropagation();
      document.querySelector(".menu:popover-open")?.hidePopover(); // an item disabled meanwhile would lose the focus
      command();
    },
    true, // before the editor, which also uses Ctrl+Enter
  );
}

async function boot() {
  await loadLanguage();
  monaco = await loadMonaco();
  connectSuggestions(monaco);
  connectTheme();
  editor = monaco.editor.create($("editor"), { model: null, automaticLayout: true, minimap: { enabled: false }, scrollBeyondLastLine: false, fontSize: 13 });
  connect();
  if (!sessionStorage.getItem(TOKEN_KEY)) return showLogin(); // nothing to ask the service yet
  await readServer();
  await action(start)(); // the console is open: from here on the errors are messages
}

boot().catch((e) => {
  if ($("boot").hidden) return; // the login is on the page, because the token is not valid any more
  console.error(e);
  // a proxy answers without a message, and the texts may not have arrived: then what the page has says enough
  if (e instanceof BootError || (e instanceof ApiError && e.message !== "error.status")) $("boot-error").textContent = e.message;
  $("boot-text").hidden = true;
  $("boot-error").hidden = $("boot-retry").hidden = false;
  $("boot-retry").onclick = () => location.reload();
  $("boot-retry").focus();
});
