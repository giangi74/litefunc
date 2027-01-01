/**
 * The window with all the files of the draft: only the open ones have a tab. After each operation it reads the draft again
 * with syncWithDisk, so it keeps nothing about the files: only what is chosen in the list.
 * This module and console.js import each other: use what is imported only inside functions.
 */
import {
  $, api, ask, askAndSend, countText, download, editor, el, encodePath, errorText, FIXED, fn, forgetFile, formatNumber, formatSize, functionPath, icon, isDirty, nameOf, openFile, openTabs,
  queued, redraw, saveFile, setContent, syncWithDisk, t, toast,
} from "./console.js";

const MAX_FILE_MB = 20; // as in drafts.py. Checked here too: when a large body is refused, the browser can lose the answer
const IGNORED = ["__pycache__", ".venv", ".git", "__MACOSX", ".DS_Store", "Thumbs.db", "desktop.ini"]; // as in packages.py

let picked = new Set(); // what is ticked: never a folder together with something inside it
let empty = new Set(); // the new folders: on the disk there are only those with a file

const parent = (path) => path.slice(0, Math.max(0, path.lastIndexOf("/")));
const within = (path, item) => path === item || path.startsWith(`${item}/`);
const join = (folder, name) => (folder ? `${folder}/${name}` : name);
const files = () => [...fn.files.keys()].sort();

function folders() {
  const found = new Set();
  for (const path of [...files(), ...[...empty].map((folder) => `${folder}/`)]) for (let folder = parent(path); folder; folder = parent(folder)) found.add(folder);
  return [...found].sort();
}

/** What is directly in a folder, or next to the code without one: first the folders. */
const children = (folder) => [...folders(), ...files()].filter((path) => parent(path) === folder);

/** What makes a file or a folder chosen: itself, or one of the folders that contain it. */
const covering = (path) => {
  for (let p = path; p; p = parent(p)) if (picked.has(p)) return p;
};
const chosen = () => files().filter(covering);
/** Where what is added goes: the chosen folder, if it is only one; otherwise next to the code. */
const destination = () => (picked.size === 1 && !fn.files.has([...picked][0]) ? [...picked][0] : "");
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

/** Writes in the window; if it was closed meanwhile, in the page. */
function say(text, look) {
  if (!$("files-dialog").open) return toast(text, look);
  if ($("files-message").textContent !== text) $("files-message").textContent = text; // while dragging it is always the same: it must be read aloud once
}

/** Why some actions are off, or what can be done. */
function explain() {
  const fixed = chosen().filter((path) => FIXED.includes(path));
  if (!fixed.length) return say(t("files.hint"));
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
  return el("li", { "data-path": path, ...(folder && { "data-folder": "" }), draggable: String(!FIXED.includes(path)), style: `--depth: ${depth}` },
    ...guides,
    el("input", { type: "checkbox", "aria-label": t("files.select", { path }) }),
    el("button", { type: "button", class: "name", title: path, ...(folder && { "aria-expanded": String(open) }) },
      folder ? el("span", { class: "file-type folder" }, icon("project")) : typeLabel(path), el("span", {}, nameOf(path))),
    badge,
    el("span", { class: "muted size" }, folder ? countText("files", files().filter((file) => within(file, path)).length) : size < 1024 ? `${formatNumber(size)} B` : formatSize(size)),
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
  const fixed = paths.some((path) => FIXED.includes(path));
  redraw($("files-actions"), ...(picked.size ? [
    command("go", t("files.open_selected"), openChosen, !paths.some(isText)),
    command("download", t("files.download"), downloadChosen, !paths.length),
    command("edit", t("files.rename"), rename, fixed || picked.size > 1),
    command("project", t("files.move"), move, fixed),
    command("delete", t("action.delete"), remove, paths.includes("handler.py")),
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

/* ---------- actions ---------- */

const names = (paths) => el("ul", { class: "names" }, ...paths.map((path) => (
  el("li", {}, path, ...(isDirty(fn.files.get(path)) ? [" ", el("span", { class: "muted" }, t("files.unsaved"))] : []))
)));

/** Actions work on what is on the disk: first the edits of those files are saved. False if the user stopped. */
async function saved(paths) {
  const edited = paths.filter((path) => isDirty(fn.files.get(path)));
  if (!edited.length) return true;
  if (!(await ask(t("unsaved.title"), [el("p", {}, t("files.save_first")), names(edited)], [["save", t("action.save"), icon("save")]]))) return false;
  for (const path of edited) if (!(await saveFile(path))) return false;
  return true;
}

/** While the files change, the page under the window cannot be used: what is written in one that is moved, deleted or replaced would be lost. */
async function alone(work) {
  $("app").inert = true;
  try {
    return await work();
  } finally {
    $("app").inert = false;
  }
}

/** Changes the disk, if the files are still those of the list. If they are not, the list is read again: another attempt starts from there. */
async function send(operation, items) {
  try {
    await api("POST", functionPath(`/${operation}`), { items });
  } catch (e) {
    if (e.status && e.status !== 401) await syncWithDisk();
    throw e;
  }
}

/** After a change on the disk: forgets those files, reads the draft again and gives the tabs of the moved ones, as [from, to], to their new names. */
async function changed(paths, moved = []) {
  const now = new Map([...paths.map((path) => [path, null]), ...moved]);
  const follow = (path) => (now.has(path) ? now.get(path) : path);
  const tabs = fn.tabs.map(follow).filter(Boolean);
  const current = follow(fn.path);
  paths.forEach(forgetFile);
  Object.assign(fn, { tabs, path: current });
  await syncWithDisk();
}

/** What is already there with this name, or with the name of one of its folders. Upper and lower case do not count: on some systems they are the same file. */
function inTheWay(path, leaving) {
  const added = path.split("/").map((_, i, parts) => parts.slice(0, i + 1).join("/")).find((step) => !folders().includes(step)) ?? path;
  return children(parent(added)).find((other) => other !== leaving && other.toLowerCase() === added.toLowerCase());
}
const refuseTaken = (path) => {
  if (path) throw new Error(t("path.taken", { path }));
};
/** Refuses a name that cannot be given to a new file or folder, or to the one that is `leaving` its own. */
const free = (path, leaving) => {
  if (path.split("/").some((part) => ["", ".", "..", ...IGNORED].includes(part.trim()))) throw new Error(t("path.forbidden", { path: `'${path}'` }));
  refuseTaken(inTheWay(path, leaving));
};
const showFolder = (path) => {
  for (let folder = path; folder; folder = parent(folder)) fn.folded.delete(folder);
};
const nameField = (value, props) => el("input", { required: true, autocomplete: "off", spellcheck: "false", value, ...props });

async function newFile() {
  const name = nameField(destination() && `${destination()}/`, { placeholder: t("files.example") });
  let path, content;
  const create = async () => {
    path = name.value.trim();
    if (fn.files.has(path) && isText(path)) return; // nothing is lost: it opens
    free(path);
    content = await api("PUT", functionPath(`/files/${encodePath(path)}`), { text: "", fingerprint: null });
  };
  if (!(await askAndSend(t("files.new"), el("label", {}, t("files.name"), name), [t("action.create"), icon("add")], name, create))) return;
  if (content) {
    fn.files.set(path, { path });
    setContent(fn.files.get(path), content);
  }
  await openFromList(path);
  if (content) editor.focus();
}

async function newFolder() {
  const name = nameField(destination() && `${destination()}/`);
  let path;
  const create = () => {
    path = name.value.trim().replace(/\/+$/, "");
    free(path);
  };
  if (!(await askAndSend(t("files.new_folder"), el("label", {}, t("files.folder_name"), name), [t("action.create"), icon("add")], name, create))) return;
  empty.add(path);
  picked = new Set([path]);
  showFolder(path);
  say(t("files.folder_hint"));
  drawFiles();
}

async function downloadChosen() {
  if (!(await saved(chosen()))) return;
  const [only, ...others] = picked;
  const file = !others.length && fn.files.has(only);
  const query = new URLSearchParams([...picked].filter((item) => files().some((path) => within(path, item))).map((path) => ["path", path]));
  await download(`${functionPath("/content")}?${query}`, file ? nameOf(only) : `${fn.name}-files.zip`);
}

/** Moves files and folders, as [from, to], with all that the folders contain. */
async function relocate(pairs) {
  const follow = (path) => {
    const [from, to] = pairs.find(([item]) => within(path, item)) ?? ["", ""];
    return to + path.slice(from.length);
  };
  const moved = files().filter((path) => pairs.some(([item]) => within(path, item))).map((path) => [path, follow(path)]);
  await alone(async () => {
    if (moved.length) await send("files-move", moved.map(([from, to]) => ({ from, to, fingerprint: fn.files.get(from).fingerprint })));
    empty = new Set([...empty].map(follow));
    const now = [...picked].map(follow);
    picked = new Set(now.filter((path) => !now.some((other) => other !== path && within(path, other))));
    for (const [, to] of pairs) showFolder(parent(to));
    await changed(moved.map(([from]) => from), moved);
  });
  if (moved.length) say(t("files.moved"));
}

async function rename() {
  if (!(await saved(chosen()))) return;
  const [path] = picked;
  if (!path) return; // while it was being saved it was deleted elsewhere
  const name = nameField(nameOf(path));
  await askAndSend(t("files.rename_title", { name: nameOf(path) }), el("label", {}, t("files.new_name"), name), [t("files.rename"), icon("edit")], name, async () => {
    const written = name.value.trim();
    if (written.includes("/")) throw new Error(t("files.no_slash"));
    const to = join(parent(path), written);
    if (to === path) return;
    free(to, path);
    await relocate([[path, to]]);
  });
}

/** Why these files and folders cannot go in a folder; nothing if they can. */
function refused(items, to) {
  const fixed = items.find((path) => FIXED.includes(path));
  if (fixed) return t("file.fixed", { path: fixed });
  const around = items.find((path) => within(to, path));
  if (around) return t("files.into_itself", { path: around });
  if (items.every((path) => parent(path) === to)) return t("files.already_there");
}

async function carry(items, to) {
  const pairs = items.filter((path) => parent(path) !== to).map((path) => [path, join(to, nameOf(path))]);
  for (const [, path] of pairs) {
    const other = inTheWay(path);
    if (other !== path) refuseTaken(other); // exactly the same name: folders are merged, files are refused by the service
  }
  await relocate(pairs);
}

async function move() {
  if (!(await saved(chosen()))) return;
  const items = [...picked];
  const places = ["", ...folders()].filter((folder) => !refused(items, folder));
  if (!places.length) return say(t("files.nowhere"));
  const place = el("select", {}, ...places.map((folder) => el("option", { value: folder }, folder || t("files.beside"))));
  const title = items.length > 1 ? t("files.move_many", { count: formatNumber(items.length) }) : t("files.move_title", { name: nameOf(items[0]) });
  await askAndSend(title, el("label", {}, t("files.move_to"), place), [t("files.move"), icon("project")], place, () => carry(items, place.value));
}

async function remove() {
  const paths = chosen();
  const count = countText("files", paths.length);
  if (paths.length && !(await ask(t("files.delete_title", { files: count }), [names(paths), el("p", {}, t("files.delete_text"))], [["ok", t("action.delete"), icon("delete")]]))) return;
  const items = paths.map((path) => ({ path, fingerprint: fn.files.get(path).fingerprint })).filter((item) => item.fingerprint !== null); // null: it is only here
  await alone(async () => {
    if (items.length) await send("files-delete", items);
    empty = new Set([...empty].filter((folder) => !covering(folder)));
    picked.clear();
    await changed(paths);
  });
  if (paths.length) say(t("files.deleted", { files: count }));
  else explain();
}

/* ---------- upload ---------- */

let sending; // the upload that is running, as { stopped }

function showSending(state) {
  sending = state;
  $("close-files").lastElementChild.textContent = t(state ? "files.stop" : "action.close");
}

function stopSending() {
  sending.stopped = true;
  say(t("files.stopping"));
}

/** Uploads files, as { path, file }, in a folder. One at a time: what fails does not stop the others, unless the draft is full. */
async function receive(list, to) {
  // a Mac can give the accents taken apart: on Linux the code would not find the file by its name
  const wanted = list.filter(({ path }) => !path.split("/").some((part) => IGNORED.includes(part))).map(({ path, file }) => ({ path: join(to, path.normalize("NFC")), file }));
  const skipped = list.length - wanted.length;
  const problems = wanted.filter(({ file }) => file.size > MAX_FILE_MB * 1024 * 1024).map(({ path }) => `${path} (${t("files.over", { max: MAX_FILE_MB })})`);
  let items = wanted.filter(({ file }) => file.size <= MAX_FILE_MB * 1024 * 1024);
  const taken = items.map(({ path }) => path).filter((path) => fn.files.has(path));
  if (taken.length) {
    const others = taken.length < items.length ? [["others", t("files.only_others"), icon("upload")]] : [];
    const answer = await ask(t("files.taken_title"), [el("p", {}, t("files.taken_text")), names(taken)], [...others, ["all", t("files.replace"), icon("upload"), "loses"]]);
    if (!answer) return explain();
    if (answer === "others") items = items.filter(({ path }) => !taken.includes(path));
  }

  const done = [];
  let left = items.length;
  let full = false;
  await alone(async () => {
    showSending({ stopped: false });
    try {
      for (const { path, file } of items) {
        if (sending.stopped || full) break;
        say(t("files.uploading", { count: formatNumber(items.length - left + 1), total: formatNumber(items.length) }));
        left -= 1;
        const fingerprint = fn.files.get(path)?.fingerprint;
        try {
          await api("PUT", `${functionPath("/content")}?${new URLSearchParams({ path, ...(fingerprint && { fingerprint }) })}`, file);
          done.push(path);
        } catch (e) {
          if (e.status === 401) throw e;
          problems.push(`${path} (${errorText(e)})`);
          full = e.status === 413;
        }
      }
    } finally {
      showSending();
    }
    showFolder(to);
    const replaced = done.filter((path) => fn.files.has(path));
    await changed(replaced, replaced.map((path) => [path, path]));
  });
  const unnamed = Math.max(0, problems.length - 5) + (full ? left : 0);
  const more = unnamed ? ` ${t("files.more", { count: formatNumber(unnamed) })}` : "";
  say([
    t("files.uploaded", { files: countText("files", done.length) }),
    ...(skipped ? [t("files.skipped", { count: formatNumber(skipped) })] : []),
    ...(problems.length ? [t("files.not_uploaded", { list: problems.slice(0, 5).join(", ") + more })] : []),
    ...(left && !full ? [t("files.stopped", { files: countText("files", left) })] : []),
  ].join(" "), problems.length ? "error" : left || skipped ? "note" : "done");
}

/** All the files of something dropped, as { path, file }. What would be skipped is not opened: it can be huge. */
async function unfold(entry) {
  const path = entry.fullPath.slice(1);
  if (IGNORED.includes(entry.name)) return [{ path }];
  if (entry.isFile) return [{ path, file: await new Promise((resolve, reject) => entry.file(resolve, reject)) }];
  const reader = entry.createReader();
  const found = [];
  for (;;) {
    const some = await new Promise((resolve, reject) => reader.readEntries(resolve, reject)); // at most 100 at a time
    if (!some.length) return found;
    for (const child of some) found.push(...(await unfold(child)));
  }
}

/* ---------- drag ---------- */

let held = null; // the rows being dragged
let refusal; // why they cannot be dropped where they are

/** The folder under the pointer, "" next to the code, nothing outside the list. */
function folderAt(e) {
  const at = e.target instanceof Element ? e.target : e.target.parentElement;
  const row = at.closest("#files-list li");
  if (row) return fn.files.has(row.dataset.path) ? parent(row.dataset.path) : row.dataset.path;
  return at.closest("#files-list") ? "" : undefined;
}

function mark(folder) {
  const list = $("files-list");
  for (const place of [list, ...list.children]) place.classList.toggle("drop", folder !== undefined && (place.dataset.path ?? "") === folder);
}

function connectDrag() {
  const dialog = $("files-dialog");
  dialog.ondragstart = (e) => {
    const { path } = e.target.closest("li").dataset;
    held = covering(path) ? [...picked] : [path];
    e.dataTransfer.effectAllowed = "move";
    e.dataTransfer.setData("text/plain", path); // some browsers do not start without it
  };
  dialog.ondragover = (e) => {
    e.preventDefault(); // everywhere: otherwise the browser opens the file in place of the console
    const to = held || e.dataTransfer.types.includes("Files") ? folderAt(e) : undefined;
    refusal = held && to !== undefined ? refused(held, to) : undefined;
    const good = to !== undefined && !refusal;
    e.dataTransfer.dropEffect = !good ? "none" : held ? "move" : "copy";
    mark(good ? to : undefined);
    if (refusal) say(refusal);
    else if (good) say(t(held ? "files.drop_move" : "files.drop_upload", { place: to ? t("files.in_folder", { path: to }) : t("files.beside") }));
  };
  const leave = () => {
    mark();
    if (!refusal) explain();
  };
  dialog.ondragleave = (e) => !dialog.contains(e.relatedTarget) && leave();
  dialog.ondragend = () => {
    if (held) leave(); // after a drop the message is already the one of the move
    held = null;
  };
  const moveRows = inWindow(async (items, to) => {
    if (await saved(files().filter((path) => items.some((item) => within(path, item))))) await carry(items, to);
  });
  const upload = inWindow(async (entries, to) => receive((await Promise.all(entries.map(unfold))).flat(), to));
  dialog.ondrop = (e) => {
    e.preventDefault();
    const [items, to] = [held, folderAt(e)];
    held = null;
    leave();
    if (to === undefined) return;
    if (items) moveRows(items, to);
    else upload([...e.dataTransfer.items].map((item) => item.webkitGetAsEntry()).filter(Boolean), to); // now: later they are gone
  };
}

/* ---------- open and close ---------- */

async function openFiles() {
  await syncWithDisk();
  picked.clear();
  empty.clear();
  fn.folded ??= new Set(); // as they were left, until another function is opened
  $("files-title").textContent = t("files.title", { name: fn.name });
  $("files-dialog").showModal();
  explain();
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
  $("close-files").onclick = () => (sending ? stopSending() : closeFiles());
  $("files-dialog").addEventListener("cancel", (e) => {
    if (!sending || e.target !== e.currentTarget) return; // also the choice of a file can be cancelled
    e.preventDefault();
    stopSending();
  });
  $("files-dialog").addEventListener("close", () => {
    if (sending) stopSending(); // by leaving the page, or by a second Esc
    if (document.activeElement === document.body) $("open-files").focus(); // not every browser gives the focus back to a button that was clicked
  });
  $("new-file").onclick = inWindow(newFile);
  $("new-folder").onclick = inWindow(newFolder);
  for (const [button, field] of [["upload-files", "files-input"], ["upload-folder", "folder-input"]]) {
    const input = $(field);
    const upload = inWindow((list) => receive(list, destination()));
    $(button).onclick = () => input.click();
    input.onchange = () => {
      upload([...input.files].map((file) => ({ path: file.webkitRelativePath || file.name, file })));
      input.value = ""; // so the same ones can be chosen again
    };
  }
  connectDrag();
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
