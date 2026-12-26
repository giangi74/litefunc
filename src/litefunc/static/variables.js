/**
 * The text of a group of variables as rows, and back, with the same rules as `parse_variables` in the service.
 * The description of a variable is made of the comments just above it, and of the one after its value.
 */

const LINE_END = "\\r\\n|[\\n\\v\\f\\r\\x1c-\\x1e\\x85\\u2028\\u2029]"; // where Python ends a line
const SPACE = "[\\t-\\r\\x1c-\\x20\\x85\\xa0\\u1680\\u2000-\\u200a\\u2028\\u2029\\u202f\\u205f\\u3000]"; // what Python strips
const LINE_ENDS = new RegExp(LINE_END, "g");
const EDGES = new RegExp(`^${SPACE}+|${SPACE}+$`, "g");
const COMMENT_START = new RegExp(`^(?:#|${SPACE})+`);
const QUOTED = new RegExp(`^(["'])(.*?)\\1(?:${SPACE}+(#.*))?$`, "s"); // up to the first quote that ends the line, or comes before a comment
const COMMENT = new RegExp(`${SPACE}(#.*)$`, "s");

const strip = (text) => text.replace(EDGES, "");
const describe = (comment) => strip(comment.replace(LINE_ENDS, " ").replace(COMMENT_START, ""));
/** A new row where nothing has been written. */
export const isBlank = ({ origin, name, value, description }) => origin === null && !name && !value && !describe(description);

export const edgeSpaces = (value) => strip(value) !== value;

/** What follows "=". A space and "#" start a comment, except inside quotes. */
function readValue(text) {
  const [, mark, inside, after] = QUOTED.exec(strip(text)) ?? [];
  if (mark) return { value: inside, comment: after ?? "" };
  const found = COMMENT.exec(text);
  return { value: strip(found ? text.slice(0, found.index) : text), comment: found?.[1] ?? "" };
}

/** A value as it must be written before a comment, if any, to be read back the same: with quotes only if it needs them. */
const quote = (value, comment = "") => ["", '"', "'"].map((q) => q + value + q).find((text) => readValue(text + comment).value === value);

function splitLines(text) {
  const parts = text.split(new RegExp(`(${LINE_END})`)); // contents and ends, in turn
  const lines = [];
  for (let i = 0; i < parts.length; i += 2) if (parts[i] || parts[i + 1]) lines.push({ content: parts[i], end: parts[i + 1] ?? "" });
  return lines;
}

/**
 * A row for each variable, with the lines it takes: from `first`, where its description starts, to `line`.
 * `inline` is the comment after its value: it is part of the description, unless it is `apart`, as one that can be a variable switched off.
 * `comments` counts the comments that describe nothing. `wrong` is the number of the first line that cannot be read, or null.
 */
export function readText(text) {
  const lines = splitLines(text);
  const rows = [];
  let comments = 0;
  let above = []; // the comments that would describe a variable in the next line
  for (const [i, { content }] of lines.entries()) {
    const line = strip(content);
    if (line.startsWith("#")) {
      comments++;
      if (line.includes("=")) above = []; // it can be a variable switched off, with its value
      else above.push(describe(line));
      continue;
    }
    if (line) {
      const equals = line.indexOf("=");
      const name = strip(line.slice(0, Math.max(equals, 0)));
      if (!name) return { lines, rows, comments, wrong: i + 1 };
      const { value, comment: inline } = readValue(line.slice(equals + 1));
      const apart = inline !== "" && (inline.includes("=") || !describe(inline));
      const first = above.some(Boolean) ? i - above.length : i;
      comments += apart - (i - first);
      const description = [...above, apart ? "" : describe(inline)].filter(Boolean).join(" ");
      rows.push({ name, value, description, first, line: i, inline, apart });
    }
    above = [];
  }
  return { lines, rows, comments, wrong: null };
}

const assignment = ({ name, value }, comment = "") => `${name}=${quote(value, comment) ?? value}${comment}`;

/**
 * The text with the changes made to its rows. `origin` is the position of a row in the text, or null for a new one.
 * A description is written above its variable and after an empty line: next to another variable it would seem to be about that one.
 */
export function writeText(text, rows) {
  const { lines, rows: before } = readText(text);
  const written = lines.map(({ content, end }) => content + end);
  const end = lines[0]?.end || "\n";
  const described = new Set(); // the lines that now start with a new description
  for (const row of rows) {
    if (row.origin === null) continue;
    const { first, line, inline, apart, ...old } = before[row.origin];
    if (row.deleted) {
      written.fill("", first, line + 1);
      continue;
    }
    const description = describe(row.description);
    const edited = row.name !== old.name || row.value !== old.value;
    if (!edited && description === old.description) continue;
    const moved = inline && !apart; // from after the value to above
    if (edited || moved) written[line] = assignment(row, apart ? ` ${inline}` : "") + lines[line].end;
    if (description === old.description && !moved) continue;
    written.fill("", first, line);
    if (!description) continue;
    written[line] = `# ${description}${end}${written[line]}`;
    described.add(line);
  }
  let result = "";
  const last = () => splitLines(result).at(-1);
  const append = (text, spaced) => {
    if (spaced && strip(last()?.content ?? "")) result += end;
    result += text;
  };
  written.forEach((text, i) => append(text, described.has(i)));
  const added = rows.filter((row) => row.origin === null && !row.deleted && !isBlank(row));
  if (added.length && last()?.end === "") result += end;
  for (const row of added) {
    const description = describe(row.description);
    // a comment at the end must not describe the new variable
    append((description && `# ${description}${end}`) + assignment(row) + end, description || strip(last()?.content ?? "").startsWith("#"));
  }
  return result;
}

/** For each row the keys of the texts that say what is wrong, by field. */
export function rowErrors(rows) {
  const names = new Set();
  return rows.map((row) => {
    if (row.deleted || isBlank(row)) return {};
    const { name, value, description } = row;
    const errors = {};
    if (!name) errors.name = "group.name_missing";
    else if (name.search(LINE_ENDS) >= 0) errors.name = "group.one_line";
    else if (name.includes("=")) errors.name = "group.name_equals";
    else if (name.startsWith("#")) errors.name = "group.name_hash";
    else if (edgeSpaces(name)) errors.name = "group.name_spaces";
    else if (names.has(name)) errors.name = "group.name_repeated";
    if (value.search(LINE_ENDS) >= 0) errors.value = "group.one_line";
    else if (quote(value) === undefined) errors.value = "group.value_quotes";
    if (describe(description).includes("=")) errors.description = "group.description_equals";
    names.add(name);
    return errors;
  });
}
