/**
 * The part of the settings of a function about when it starts by itself, and how it tries again after an error.
 * This module and console.js import each other: use what is imported only inside functions.
 */
import { $, api, el, errorText, fieldName, formatPairs, icon, parsePairs, t } from "./console.js";

const STEPS = [1, 2, 3, 4, 5, 6, 10, 12, 15, 20, 30]; // with another number of minutes the pace would break at every hour
const WEEK = [1, 2, 3, 4, 5, 6, 0]; // as in cron, from Monday
const DAYS = ["sun", "mon", "tue", "wed", "thu", "fri", "sat"];
const EVERY = { minutes: "schedule.minutes", hour: "schedule.hour", day: "schedule.day", week: "schedule.week", month: "schedule.month" };
const NEW = { step: 15, minute: 0, time: "07:00", days: [1, 2, 3, 4, 5], day: 1 };
const MAX_WAIT = 3600; // as in the service

/* ---------- cron ---------- */

/** The simple form is one of {every: "minutes", step}, {every: "hour", minute}, {every: "day", time}, {every: "week", days, time}, {every: "month", day, time}. */
export function toCron({ every, step, minute, time = "", days, day }) {
  const [hour, minutes] = time.split(":").map(Number);
  if (every === "minutes") return `${step === 1 ? "*" : `*/${step}`} * * * *`;
  if (every === "hour") return `${minute} * * * *`;
  if (every === "day") return `${minutes} ${hour} * * *`;
  if (every === "week") return `${minutes} ${hour} * * ${days.join(",")}`;
  return `${minutes} ${hour} ${day} * *`;
}

/** The simple form of an expression, or null if there is none. */
export function fromCron(cron) {
  const parts = cron.trim().split(/\s+/);
  const [minutes, hours, day, month, weekday] = parts;
  if (parts.length !== 5 || month !== "*") return null;
  const number = (text, low, high) => (/^\d\d?$/.test(text) && text >= low && text <= high ? Number(text) : null);
  const minute = number(minutes, 0, 59);
  const hour = number(hours, 0, 23);
  if (hours === "*" && day === "*" && weekday === "*") {
    const step = minutes === "*" ? 1 : Number(/^\*\/(\d\d?)$/.exec(minutes)?.[1]);
    if (STEPS.includes(step)) return { every: "minutes", step };
    return minute === null ? null : { every: "hour", minute };
  }
  if (minute === null || hour === null) return null;
  const time = [hour, minute].map((n) => String(n).padStart(2, "0")).join(":");
  if (day === "*" && weekday === "*") return { every: "day", time };
  if (day === "*") {
    const days = readDays(weekday);
    return days && { every: "week", days, time };
  }
  const date = number(day, 1, 31);
  return date === null || weekday !== "*" ? null : { every: "month", day: date, time };
}

function readDays(text) {
  const number = (word) => (/^[0-7]$/.test(word) ? Number(word) : DAYS.indexOf(word.toLowerCase()));
  const found = new Set();
  for (const item of text.split(",")) {
    const [first, last, more] = item.split("-").map(number);
    const end = last === undefined ? first : last || 7; // Sunday also ends the week
    if (more !== undefined || first < 0 || end < first) return null;
    for (let day = first; day <= end; day++) found.add(day % 7);
  }
  return WEEK.filter((day) => found.has(day));
}

const dayName = (day) => new Date(2024, 0, 7 + day).toLocaleDateString(document.documentElement.lang, { weekday: "short" });

/** An expression in words, if the simple form can show it. */
export function cronText(cron) {
  const simple = fromCron(cron);
  if (!simple) return cron;
  const { every, step, days, ...values } = simple;
  if (every === "minutes") return step === 1 ? t("schedule.every_minute") : t("schedule.every_minutes", { step });
  if (every === "hour") return t("schedule.every_hour", values);
  if (every === "day") return t("schedule.every_day", values);
  if (every === "week") return t("schedule.every_week", { ...values, days: days.map(dayName).join(", ") });
  return t("schedule.every_month", values);
}

/** A moment, as the clocks of a time zone show it. */
export function runText(seconds, timeZone) {
  const show = (zone) =>
    new Date(seconds * 1000).toLocaleString(document.documentElement.lang, {
      timeZone: zone, weekday: "short", day: "2-digit", month: "2-digit", hour: "2-digit", minute: "2-digit",
    });
  try {
    return show(timeZone);
  } catch { // a name that the service knows and the browser does not
    return `${show("UTC")} UTC`;
  }
}

/* ---------- schedule ---------- */

/** The parameters of the lines name=value. A repeated name becomes a list, as in an HTTP call. */
function toParams(pairs) {
  const found = new Map();
  for (const [name, value] of pairs) found.set(name, found.has(name) ? [found.get(name), value].flat() : value);
  return Object.fromEntries(found);
}

const toLines = (params) => formatPairs(Object.entries(params).flatMap(([name, value]) => [value].flat().map((text) => [name, text])));

const rows = () => [...$("times").children];

export function readSchedule() {
  if (!$("launch-schedule").checked) return null;
  return { timezone: $("timezone").value, times: rows().map(({ time: { cron, params } }) => ({ cron, params })) };
}

export function showSchedule(schedule) {
  $(schedule ? "launch-schedule" : "launch-http").checked = true;
  const here = Intl.DateTimeFormat().resolvedOptions().timeZone;
  const zones = new Set([...Intl.supportedValuesOf("timeZone"), "UTC", here, schedule?.timezone ?? here]);
  $("timezone").replaceChildren(...[...zones].sort().map((name) => el("option", { value: name }, name)));
  $("timezone").value = schedule?.timezone ?? here;
  $("times").replaceChildren(...(schedule?.times ?? []).map(timeRow));
  showLaunch();
}

/** Shows only what counts for the chosen kind of start. What is hidden is also disabled: it must not stop the saving. */
function showLaunch() {
  const scheduled = $("launch-schedule").checked;
  $("schedule").hidden = $("schedule").disabled = !scheduled;
  $("methods-box").hidden = $("access-box").hidden = scheduled;
  if (scheduled && !rows().length) $("times").append(timeRow({ cron: toCron({ ...NEW, every: "day" }), params: {} }));
  countRows();
  for (const row of rows()) row.showNext();
}

/** The number of each row is the one that the log shows. The only one cannot be removed. */
function countRows() {
  rows().forEach((row, i, all) => {
    const button = row.querySelector(".remove");
    button.setAttribute("aria-label", t("schedule.remove_number", { number: i + 1 }));
    button.hidden = all.length === 1;
  });
}

const field = (label, input) => el("label", {}, label, input);

let created = 0;
/** One of the times. `row.time` is what will be saved: an expression or parameters that nobody touches stay as they were written. */
function timeRow({ cron, params }) {
  const time = { cron, params };
  let simple = { ...NEW, every: "day", ...fromCron(cron) };
  const name = `time-${created++}`;
  const form = el("div", { class: "row" });
  const next = el("p", { class: "next muted", role: "status" });
  const mode = (value) => el("input", { type: "radio", name, value, onchange: () => draw(value) });
  const [simpleMode, cronMode] = [mode("simple"), mode("cron")];

  const text = toLines(params);
  const editable = JSON.stringify(toParams(parsePairs(text))) === JSON.stringify(params);
  const lines = el("textarea", { rows: 2, spellcheck: false, disabled: !editable, oninput: () => (time.params = toParams(parsePairs(lines.value))) });
  lines.value = text;

  const row = el(
    "li",
    { class: "time" },
    el(
      "div",
      {},
      el(
        "div",
        { class: "row" },
        el("label", {}, simpleMode, t("schedule.simple")),
        el("label", {}, cronMode, "Cron"),
        el("span", { class: "spacer" }),
        el("button", { type: "button", class: "square remove", "data-tip": "schedule.remove", onclick: remove }, icon("delete")),
      ),
      form,
      next,
      el("label", { class: "params" }, ...fieldName(t("schedule.params")), lines),
      editable ? "" : el("p", { class: "muted" }, t("schedule.params_by_hand")),
    ),
  );
  row.time = time;
  row.showNext = showNext;

  function remove() {
    row.remove();
    countRows();
    $("add-time").focus();
  }

  function change(cron) {
    time.cron = cron;
    simpleMode.disabled = cronMode.checked && Boolean(cron.trim()) && !fromCron(cron); // going back would change its meaning
    simpleMode.parentElement.title = simpleMode.disabled ? t("schedule.only_cron") : "";
    showNext();
  }

  /** Draws the fields without changing the expression. */
  function draw(kind) {
    (kind === "cron" ? cronMode : simpleMode).checked = true;
    if (kind === "cron") {
      const input = el("input", { required: true, spellcheck: false, autocomplete: "off", size: 24, oninput: () => change(input.value) });
      input.value = time.cron;
      form.replaceChildren(field(t("schedule.expression"), input));
    } else {
      simple = { ...simple, ...fromCron(time.cron) };
      drawSimple();
    }
    change(kind === "cron" || fromCron(time.cron) ? time.cron : toCron(simple));
  }

  function drawSimple() {
    const set = (key, value) => {
      simple[key] = value;
      change(toCron(simple));
    };
    const number = (key, max) => el("input", { type: "number", min: key === "day" ? 1 : 0, max, step: 1, required: true, value: String(simple[key]), oninput: (e) => set(key, e.target.value) });
    const every = el(
      "select",
      {
        onchange: () => {
          simple.every = every.value;
          drawSimple();
          change(toCron(simple));
          form.querySelector("select").focus();
        },
      },
      ...Object.entries(EVERY).map(([value, key]) => el("option", { value, selected: value === simple.every }, t(key))),
    );
    const fields = [field(t("schedule.every"), every)];
    if (simple.every === "minutes") {
      const step = el("select", { onchange: () => set("step", Number(step.value)) }, ...STEPS.map((n) => el("option", { value: String(n), selected: n === simple.step }, String(n))));
      fields.push(field(t("schedule.step"), step));
    }
    if (simple.every === "hour") fields.push(field(t("schedule.minute"), number("minute", 59)));
    if (simple.every === "week") fields.push(weekDays(set));
    if (simple.every === "month") fields.push(field(t("schedule.day_number"), number("day", 31)));
    if (["day", "week", "month"].includes(simple.every)) {
      fields.push(field(t("schedule.at"), el("input", { type: "time", required: true, value: simple.time, oninput: (e) => set("time", e.target.value) })));
    }
    form.replaceChildren(...fields);
  }

  function weekDays(set) {
    const boxes = WEEK.map((day) => el("input", { type: "checkbox", value: String(day), checked: simple.days.includes(day), onchange: choose }));
    const check = () => boxes[0].setCustomValidity(boxes.some((box) => box.checked) ? "" : t("schedule.choose_day"));
    function choose() {
      check();
      set("days", boxes.filter((box) => box.checked).map((box) => Number(box.value)));
    }
    check();
    return el("div", { class: "days", role: "group", "aria-label": t("schedule.days") }, ...boxes.map((box) => el("label", {}, box, dayName(Number(box.value)))));
  }

  /** Shows the next starts, or what is wrong. The answer to an older question is dropped. */
  let question;
  function showNext() {
    clearTimeout(question);
    question = null;
    if (!$("launch-schedule").checked) return;
    const wrong = form.querySelector(":is(input, select):invalid");
    if (wrong) return showResult(wrong.validationMessage, true);
    const asked = (question = setTimeout(async () => {
      const timezone = $("timezone").value;
      let result;
      try {
        const { next } = await api("POST", "/schedule/next", { cron: time.cron, timezone });
        const day = fromCron(time.cron)?.day;
        result = [[t("schedule.next", { times: next.map((s) => runText(s, timezone)).join(" · ") }), day > 28 && t("schedule.short_months", { day })].filter(Boolean).join(". ")];
      } catch (e) {
        result = [errorText(e), true];
      }
      if (asked === question) showResult(...result);
    }, 300));
  }

  function showResult(text, isError = false) {
    next.textContent = text;
    next.className = `next ${isError ? "error" : "muted"}`;
  }

  draw(fromCron(cron) ? "simple" : "cron");
  return row;
}

/* ---------- retry ---------- */

export function readRetry() {
  if (!$("retry").checked) return null;
  return { attempts: Number($("retry-attempts").value), wait: Number($("retry-wait").value), policy: $("retry-policy").value };
}

export function showRetry(retry) {
  $("retry").checked = Boolean(retry);
  const { attempts, wait, policy } = retry ?? { attempts: 3, wait: 10, policy: "fixed" };
  $("retry-attempts").value = attempts;
  $("retry-wait").value = wait;
  $("retry-policy").value = policy;
  explainRetry();
}

function explainRetry() {
  const fields = $("retry-fields");
  fields.hidden = fields.disabled = !$("retry").checked;
  const { attempts, wait, policy } = readRetry() ?? {};
  const waits = Array.from({ length: attempts <= 10 ? attempts : 0 }, (_, i) => (policy === "doubling" ? Math.min(wait * 2 ** i, MAX_WAIT) : wait));
  $("retry-text").textContent = waits.length ? t("retry.waits", { waits: waits.join(", ") }) : "";
}

export function connectSchedule() {
  for (const id of ["launch-http", "launch-schedule"]) $(id).onchange = showLaunch;
  $("timezone").onchange = () => rows().forEach((row) => row.showNext());
  $("add-time").onclick = () => {
    const row = timeRow({ cron: toCron({ ...NEW, every: "day" }), params: {} });
    $("times").append(row);
    countRows();
    row.querySelector("select").focus();
  };
  for (const id of ["retry", "retry-attempts", "retry-wait", "retry-policy"]) $(id).oninput = explainRetry;
}
