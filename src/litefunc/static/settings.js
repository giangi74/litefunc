/**
 * The page with the options of the whole service, and its maintenance: the schedules, the libraries nobody uses.
 * This module and console.js import each other: use what is imported only inside functions.
 */
import { $, action, api, ask, canLeavePage, editForm, el, errorText, formatNumber, formatSize, holdFocus, icon, outside, queued, readServer, showPage, t, toast } from "./console.js";
import { createdOn } from "./deployments.js";

const FIELDS = { name: "name", language: "language", functions_url: "url", concurrent: "concurrent", waiting: "waiting", log_days: "log" };
const MEMORY = 512 * 1024 * 1024; // of a function that does not say how much it needs

export async function showSettings() {
  if (!(await canLeavePage())) return;
  let found, languages, failure;
  try {
    [found, languages] = await Promise.all([api("GET", "/settings"), api("GET", "/languages")]);
  } catch (e) {
    if (e.status === 401) throw e; // after the login what is open now comes back
    failure = e;
  }
  showPage("settings");
  history.replaceState(null, "", "#settings");
  $("settings-parts").hidden = Boolean(failure);
  $("server-error").textContent = $("password-error").textContent = "";
  $("password-form").reset();
  if (failure) return void ($("settings-failure").textContent = errorText(failure));
  $("server-language").replaceChildren(...Object.entries(languages).map(([code, name]) => el("option", { value: code, lang: code }, name)));
  showOptions(found);
  action(showUnused)(); // it can take a while: the rest of the page must not wait
}

let options = null; // the values in the form, as last read from the service

function showOptions(found) {
  options = found.values;
  fillOptions();
  $("server-url").placeholder = found.initial_url ?? location.origin;
  showState(found);
  editForm(null);
}

function fillOptions() {
  for (const [name, field] of Object.entries(FIELDS)) $(`server-${field}`).value = options[name];
  showMemory();
}

/** What is not in the form: it can change without losing what is being written there. */
function showState({ error, stopped, schedules }) {
  $("settings-failure").textContent = error ? `${t("options.unreadable", { reason: error })} ${t("server.repair")}` : "";
  $("schedules-state").textContent =
    stopped === null ? t("schedules.running", schedules) : stopped ? t("schedules.stopped_since", { date: createdOn(stopped) }) : t("schedules.stopped");
  const button = $("stop-schedules");
  button.disabled = Boolean(error); // first the file, which only Save writes again
  button.replaceChildren(icon(stopped === null ? "pause" : "run"), t(stopped === null ? "schedules.stop" : "schedules.start"));
  button.onclick = queued(async () => {
    await api(stopped === null ? "PUT" : "DELETE", "/settings/schedules");
    showState(await api("GET", "/settings"));
  }, false);
}

/** How much memory the functions that run together can take. */
function showMemory() {
  const together = $("server-concurrent").valueAsNumber;
  $("server-memory").textContent = together > 0 ? t("server.memory", { size: formatSize(together * MEMORY) }) : "";
}

/** False if the user stopped. */
async function saveOptions() {
  const values = Object.fromEntries(Object.entries(FIELDS).map(([name, field]) => [name, $(`server-${field}`).value]));
  for (const name of ["concurrent", "waiting", "log_days"]) values[name] = Number(values[name]);
  const { older } = await api("GET", "/settings"); // now: other calls have become old, or the page was open elsewhere
  const count = older[values.log_days];
  if (count) {
    const content = el("p", {}, t("server.shorten_text", { count: formatNumber(count) }));
    if (!(await ask(t("server.shorten_title", { days: values.log_days }), content, [["ok", t("server.shorten"), icon("delete")]]))) return false;
  }
  await api("PUT", "/settings", values);
  showOptions(await api("GET", "/settings"));
  await readServer();
  toast(t("form.saved"));
}

async function showUnused() {
  const button = $("clean-libraries");
  button.disabled = true;
  $("unused-state").textContent = t("unused.counting");
  try {
    const { bytes } = await api("GET", "/libraries/unused");
    $("unused-state").textContent = bytes ? t("unused.found", { size: formatSize(bytes) }) : t("unused.nothing");
    button.disabled = !bytes;
    button.onclick = action(() => cleanLibraries(bytes));
  } catch (e) {
    $("unused-state").textContent = errorText(e);
    if (e.status === 401) throw e;
  }
}

async function cleanLibraries(bytes) {
  const content = el("p", {}, t("unused.delete_text", { size: formatSize(bytes) }));
  if (!(await ask(t("unused.delete_title"), content, [["ok", t("action.delete"), icon("delete")]]))) return;
  $("clean-libraries").disabled = true;
  $("unused-state").textContent = t("action.busy");
  try {
    await api("DELETE", "/libraries/unused");
  } finally {
    await showUnused();
  }
}

/** Shows the errors of a form next to its button, which waits for the answer. Returns what sends it, and says if it was done. */
function connectForm(form, button, error, work) {
  const send = async () => {
    const giveBack = holdFocus();
    $(button).disabled = $(form).inert = true; // the answer writes the fields again
    $(error).textContent = "";
    try {
      return (await work()) !== false;
    } catch (e) {
      if (e.status === 401) throw e;
      $(error).textContent = errorText(e);
      return false;
    } finally {
      $(button).disabled = $(form).inert = false;
      giveBack();
    }
  };
  $(form).onsubmit = queued(send, false);
  return send;
}

export function connectSettings() {
  $("open-settings").onclick = queued(showSettings, false);
  $("server-concurrent").oninput = showMemory;
  const send = connectForm("server-form", "save-server", "server-error", saveOptions);
  const save = async () => $("server-form").reportValidity() && (await send());
  $("server-form").oninput = () => editForm({ name: t("server.title"), save, discard: fillOptions });
  $("password-form").hidden = outside; // who enters with a token does not have it
  $("password-token").hidden = !outside;
  connectForm("password-form", "change-password", "password-error", async () => {
    await api("POST", "/password/change", { current: $("current-password").value, password: $("new-password").value });
    $("password-form").reset();
    toast(t("password.changed"));
  });
}
