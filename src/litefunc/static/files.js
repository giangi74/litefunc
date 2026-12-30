/**
 * The window with all the files of the draft: only the open ones have a tab. After each operation it reads the draft again
 * with syncWithDisk, so it keeps nothing about the files: only what is chosen in the list.
 * This module and console.js import each other: use what is imported only inside functions.
 */
import { $, countText, el, errorText, FIXED, fn, formatNumber, formatSize, icon, nameOf, openFile, openTabs, queued, redraw, syncWithDisk, t } from "./console.js";

let picked = new Set(); // what is ticked: never a folder together with something inside it

const parent = (path) => path.slice(0, Math.max(0, path.lastIndexOf("/")));
const files = () => [...fn.files.keys()].sort();

function folders() {
  const found = new Set();
  for (const path of files()) for (let folder = parent(path); folder; folder = parent(folder)) found.add(folder);
  return [...found].sort();
}

/** What is directly in a folder, or next to the code without one: first the folders. */
const children = (folder) => [...folders(), ...files()].filter((path) => parent(path) === folder);

/** What makes a file or a folder chosen: itself, or one of the folders that contain it. */
const covering = (path) => {
  for (let p = path; p; p = parent(p)) if (picked.has(p)) return p;
};
const chosen = () => files().filter(covering);
const isText = (path) => Boolean(fn.files.get(path).model || fn.files.get(path).is_text);

/** Counts only what is ticked: ticking every file of a folder is not ticking the folder, or it would be the one that is renamed. */
function toggle(path) {
  const by = covering(path);
  if (!by) {
    for (const other of picked) if (other.startsWith(`${path}/`)) picked.delete(other);
    return picked.add(path);
  }
  picked.delete(by); // what stays ticked are the others, at every level down to this one
  for (let p = path; p !== by; p = parent(p)) for (const other of children(parent(p))) if (other !== p) picked.add(other);
}

/* ---------- the list ---------- */

const say = (text) => ($("files-message").textContent = text);

/** Why some actions are off. */
function explain() {
  const fixed = chosen().filter((path) => FIXED.includes(path));
  if (!fixed.length) return say("");
  const why = fixed.length > 1 ? t("files.fixed_many", { names: fixed.join(", ") }) : t("file.fixed", { path: fixed[0] });
  say([why, ...(fixed.includes("handler.py") ? [t("file.needed")] : [])].map((text) => `${text}.`).join(" "));
}

/** The extension of a file, on a label with the colour of its type: which one is up to the CSS. */
function typeLabel(path) {
  const type = /[^.]\.([^.]+)$/.exec(nameOf(path))?.[1].toLowerCase() ?? "";
  return el("span", { class: "file-type", "data-type": type, "aria-hidden": "true" }, type.slice(0, 4).toUpperCase() || "–");
}

function line(path, depth, folder) {
  const guides = Array.from({ length: depth }, (_, level) => el("span", { class: "level", style: `--level: ${level}` }));
  const open = folder && !fn.folded.has(path);
  const badge = FIXED.includes(path)
    ? el("span", { class: "fixed" }, icon("pin"), t("files.fixed"))
    : openTabs().includes(path) ? el("span", { class: "opened" }, t("files.opened")) : "";
  const size = fn.files.get(path)?.size ?? 0;
  return el("li", { "data-path": path, ...(folder && { "data-folder": "" }), style: `--depth: ${depth}` },
    ...guides,
    el("input", { type: "checkbox", "aria-label": t("files.select", { path }) }),
    el("button", { type: "button", class: "name", title: path, ...(folder && { "aria-expanded": String(open) }) },
      folder ? el("span", { class: "file-type folder" }, icon("project")) : typeLabel(path), el("span", {}, nameOf(path))),
    badge,
    el("span", { class: "muted size" }, folder ? countText("files", files().filter((file) => file.startsWith(`${path}/`)).length) : size < 1024 ? `${formatNumber(size)} B` : formatSize(size)),
  );
}

/** Draws the window again, if it is open: the focus stays on the same control of the same row. */
export function drawFiles() {
  if (!$("files-dialog").open) return;
  const known = new Set([...folders(), ...files()]);
  picked = new Set([...picked].filter((path) => known.has(path)));
  const level = (folder, depth) => children(folder).flatMap((path) => {
    const inside = !fn.files.has(path);
    return [line(path, depth, inside), ...(inside && !fn.folded.has(path) ? level(path, depth + 1) : [])];
  });
  const focused = document.activeElement;
  const place = focused?.closest("#files-list li")?.dataset.path;
  redraw($("files-list"), ...level("", 0));
  const rows = [...$("files-list").children];
  for (const row of rows) {
    const { path } = row.dataset;
    const box = row.querySelector("input");
    box.checked = Boolean(covering(path));
    box.indeterminate = !box.checked && [...picked].some((other) => other.startsWith(`${path}/`));
  }
  if (place && !focused.isConnected) {
    (rows.find((row) => row.dataset.path === place) ?? rows[0])?.querySelector(focused.matches("input") ? "input" : "button").focus();
  }
  drawSelection();
}

function drawSelection() {
  const paths = chosen();
  const all = $("files-all");
  all.checked = paths.length > 0 && children("").every(covering);
  all.indeterminate = paths.length > 0 && !all.checked;
  all.nextElementSibling.textContent = paths.length ? t("files.selected", { count: formatNumber(paths.length), total: formatNumber(fn.files.size) }) : t("files.select_all");
  redraw($("files-actions"), ...(picked.size ? [
    command("go", t("files.open_selected"), openChosen, !paths.some(isText)),
  ] : []));
}

const command = (image, text, work, disabled = false) => el("button", { type: "button", disabled, onclick: inWindow(work) }, icon(image), text);

/** Work asked from the window, one piece at a time. Its errors are written in it: a message of the page would be under it. */
const inWindow = (work) => queued(async (...args) => {
  try {
    await work(...args);
  } catch (e) {
    if (e.status === 401 || !$("files-dialog").open) throw e;
    if (!e.status) console.error(e);
    say(errorText(e));
  }
});

/* ---------- open and close ---------- */

async function openFiles() {
  await syncWithDisk();
  picked.clear();
  fn.folded ??= new Set(); // as they were left, until another function is opened
  $("files-title").textContent = t("files.title", { name: fn.name });
  say("");
  $("files-dialog").showModal();
  drawFiles();
}

export const closeFiles = () => $("files-dialog").close();

async function openChosen() {
  const paths = chosen().filter(isText);
  for (const path of paths) await openFile(path);
  closeFiles();
}

async function openFromList(path) {
  await openFile(path);
  closeFiles();
}

export function connectFiles() {
  $("open-files").onclick = queued(openFiles);
  $("close-files").onclick = closeFiles;
  $("files-dialog").addEventListener("close", () => $("open-files").focus()); // not every browser gives the focus back to a button that was clicked
  $("files-all").onchange = () => {
    picked = new Set(children("").every(covering) ? [] : children(""));
    explain();
    drawFiles();
  };
  const list = $("files-list");
  list.onchange = (e) => {
    toggle(e.target.closest("li").dataset.path);
    explain();
    drawFiles();
  };
  const open = inWindow(openFromList);
  list.onclick = (e) => {
    const row = e.target.closest("button") && e.target.closest("li");
    if (!row) return;
    const { path } = row.dataset;
    if (fn.files.has(path) && isText(path)) return open(path);
    if (fn.files.has(path)) {
      toggle(path);
      say(t("files.not_text"));
    } else if (!fn.folded.delete(path)) fn.folded.add(path);
    drawFiles();
  };
  list.onkeydown = (e) => {
    const step = { ArrowDown: "nextElementSibling", ArrowUp: "previousElementSibling" }[e.key];
    if (!step) return;
    e.preventDefault();
    e.target.closest("li")[step]?.querySelector(e.target.matches("input") ? "input" : "button").focus();
  };
}
