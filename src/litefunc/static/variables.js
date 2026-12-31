/**
 * The text of some variables as rows, and back, with the same rules as `parse_variables` in the service.
 * The description of a variable is the comment after its value. With "[secret]" at its start, or after any "#", the value is sensitive.
 */

const LINE_END = "\\r\\n|[\\n\\v\\f\\r\\x1c-\\x1e\\x85\\u2028\\u2029]"; // where Python ends a line
const SPACE = "[\\t-\\r\\x1c-\\x20\\x85\\xa0\\u1680\\u2000-\\u200a\\u2028\\u2029\\u202f\\u205f\\u3000]"; // what Python strips
const LINE_ENDS = new RegExp(LINE_END, "g");
const EDGES = new RegExp(`^${SPACE}+|${SPACE}+$`, "g");
const COMMENT_START = new RegExp(`^(?:#|${SPACE})+`);
const QUOTED = new RegExp(`^(["'])(.*?)\\1(?:${SPACE}+(#.*))?$`, "s"); // up to the first quote that ends the line, or comes before a comment
const COMMENT = new RegExp(`${SPACE}(#.*)$`, "s");
const MARK = `#(?:(?:#|${SPACE})*\\[secret\\])+`;
const SECRET = new RegExp(MARK, "i");
const SECRETS = new RegExp(MARK, "gi");

const strip = (text) => text.replace(EDGES, "");
const describe = (comment) => strip(comment.replace(LINE_ENDS, " ").replace(COMMENT_START, ""));
/** A new row where nothing has been written. */
export const isBlank = ({ origin, name, value, description }) => origin === null && !name && !value && !describe(description);

export const edgeSpaces = (value) => strip(value) !== value;

/** If any comment has the mark, even that of a variable switched off, or in a text that cannot be read. */
export const hasSecrets = (text) => SECRET.test(text);

const withoutMark = (comment) => strip(comment.replace(SECRETS, ""));
/** A "#" with no space after it: more than a comment, it can be a piece of a password. */
const isCut = (comment) => /^#[^#\s]/.test(withoutMark(comment));

/** The same comment, with or without the mark. */
function setMark(comment, secret) {
  const text = isCut(comment) ? withoutMark(comment) : describe(withoutMark(comment));
  if (secret) return `# [secret] ${text}`.trimEnd();
  return isCut(comment) || !text ? text : `# ${text}`;
}

/** What follows "=". A space and "#" start a comment, except inside quotes. */
function readValue(text) {
  const [, mark, inside, after] = QUOTED.exec(strip(text)) ?? [];
  if (mark) return { value: inside, comment: after ?? "" };
  const found = COMMENT.exec(text);
  return { value: strip(found ? text.slice(0, found.index) : text), comment: found?.[1] ?? "" };
}

/** A value as it must be written before a comment, if any, to be read back the same: with quotes only if it needs them. */
function quote(value, comment = "") {
  const quotes = value || !comment ? ["", '"', "'"] : ['"']; // after an empty value Docker Compose reads the comment as the value
  return quotes.map((q) => q + value + q).find((text) => readValue(text + comment).value === value);
}

function splitLines(text) {
  const parts = text.split(new RegExp(`(${LINE_END})`)); // contents and ends, in turn
  const lines = [];
  for (let i = 0; i < parts.length; i += 2) if (parts[i] || parts[i + 1]) lines.push({ content: parts[i], end: parts[i + 1] ?? "" });
  return lines;
}

/**
 * A row for each variable. `line` is its position among the lines, `comment` what follows its value: it is the description,
 * unless it can be a variable switched off, with its value. `secret` is true if it has the mark, which is not in the description,
 * `cut` if the value may have been cut by the comment.
 * `comments` counts the comments that are not descriptions. `wrong` is the number of the first line that cannot be read, or null.
 */
export function readText(text) {
  const lines = splitLines(text);
  const rows = [];
  let comments = 0;
  for (const [i, { content }] of lines.entries()) {
    const line = strip(content);
    if (line.startsWith("#")) comments++;
    if (!line || line.startsWith("#")) continue;
    const equals = line.indexOf("=");
    const name = strip(line.slice(0, Math.max(equals, 0)));
    if (!name) return { lines, rows, comments, wrong: i + 1 };
    const { value, comment } = readValue(line.slice(equals + 1));
    const switchedOff = comment.includes("=");
    if (switchedOff) comments++;
    rows.push({ name, value, secret: hasSecrets(comment), cut: isCut(comment), description: switchedOff ? "" : describe(withoutMark(comment)), line: i, comment });
  }
  return { lines, rows, comments, wrong: null };
}

/**
 * What a group gives: its variables one after the other, and the last one wins. Each one says `from` which name
 * it comes, and in `covered` what it takes the place of. In the same order in which the service puts them together.
 */
export function combine(order, texts) {
  const found = new Map();
  for (const from of order) {
    for (const { name, value, secret } of readText(texts[from]).rows) {
      const before = found.get(name);
      const covered = !before ? [] : before.from === from ? before.covered : [...before.covered, before]; // twice in the same text: the second one
      found.set(name, { name, value, secret, from, covered });
    }
  }
  return [...found.values()];
}

const assignment = ({ name, value }, comment) => `${name}=${quote(value, comment) ?? value}${comment}`;

/** The variable with its mark and its description. */
function described(row) {
  const comment = [row.secret && "[secret]", describe(row.description)].filter(Boolean).join(" ");
  return assignment(row, comment && ` # ${comment}`);
}

/** The text with the changes made to its rows. `origin` is the position of a row in the text, or null for a new one. */
export function writeText(text, rows) {
  const { lines, rows: before } = readText(text);
  const written = lines.map(({ content, end }) => content + end);
  const end = lines[0]?.end || "\n";
  for (const row of rows) {
    if (row.origin === null) continue;
    const { line, comment, ...old } = before[row.origin];
    if (row.deleted) written[line] = "";
    else if (describe(row.description) !== old.description) {
      const kept = comment.includes("=") ? setMark(comment, row.secret) + end : ""; // on its own, above
      written[line] = kept + described(row) + lines[line].end;
    } else if (row.name !== old.name || row.value !== old.value || row.secret !== old.secret) {
      const same = row.secret === old.secret ? comment : setMark(comment, row.secret);
      written[line] = assignment(row, same && ` ${same}`) + lines[line].end;
    }
  }
  let result = written.join("");
  const added = rows.filter((row) => row.origin === null && !row.deleted && !isBlank(row));
  if (added.length && splitLines(result).at(-1)?.end === "") result += end;
  for (const row of added) result += described(row) + end;
  return result;
}

/** For each row the keys of the texts that say what is wrong, by field. */
export function rowErrors(rows) {
  const names = new Set();
  return rows.map((row) => {
    if (row.deleted || isBlank(row)) return {};
    const { name, value, description } = row;
    const errors = {};
    if (!name) errors.name = "variables.name_missing";
    else if (name.search(LINE_ENDS) >= 0) errors.name = "variables.one_line";
    else if (name.includes("=")) errors.name = "variables.name_equals";
    else if (name.startsWith("#")) errors.name = "variables.name_hash";
    else if (edgeSpaces(name)) errors.name = "variables.name_spaces";
    else if (names.has(name)) errors.name = "variables.name_repeated";
    if (value.search(LINE_ENDS) >= 0) errors.value = "variables.one_line";
    else if (quote(value) === undefined) errors.value = "variables.value_quotes";
    if (describe(description).includes("=")) errors.description = "variables.description_equals";
    names.add(name);
    return errors;
  });
}
