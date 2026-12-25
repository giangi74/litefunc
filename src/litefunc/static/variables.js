/**
 * The text of a group of variables as rows, and back, with the same rules as `parse_variables` in the service.
 * The description of a variable is made of the comments just above it.
 */

const LINE_END = "\\r\\n|[\\n\\v\\f\\r\\x1c-\\x1e\\x85\\u2028\\u2029]"; // where Python ends a line
const SPACE = "[\\t-\\r\\x1c-\\x20\\x85\\xa0\\u1680\\u2000-\\u200a\\u2028\\u2029\\u202f\\u205f\\u3000]"; // what Python strips
const LINE_ENDS = new RegExp(LINE_END, "g");
const EDGES = new RegExp(`^${SPACE}+|${SPACE}+$`, "g");
const COMMENT_START = new RegExp(`^(?:#|${SPACE})+`);

const strip = (text) => text.replace(EDGES, "");
const describe = (comment) => strip(comment.replace(LINE_ENDS, " ").replace(COMMENT_START, ""));
/** A new row where nothing has been written. */
export const isBlank = ({ origin, name, value, description }) => origin === null && !name && !value && !describe(description);

export const edgeSpaces = (value) => strip(value) !== value;

function splitLines(text) {
  const parts = text.split(new RegExp(`(${LINE_END})`)); // contents and ends, in turn
  const lines = [];
  for (let i = 0; i < parts.length; i += 2) if (parts[i] || parts[i + 1]) lines.push({ content: parts[i], end: parts[i + 1] ?? "" });
  return lines;
}

/**
 * A row for each variable, with the lines it takes: from `first`, where its description starts, to `line`.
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
      const value = strip(line.slice(equals + 1));
      const description = above.filter(Boolean).join(" ");
      const first = description ? i - above.length : i;
      comments -= i - first;
      rows.push({ name, value: isQuoted(value) ? value.slice(1, -1) : value, description, first, line: i });
    }
    above = [];
  }
  return { lines, rows, comments, wrong: null };
}

const isQuoted = (value) => value.length > 1 && value[0] === value.at(-1) && "\"'".includes(value[0]);

const assignment = ({ name, value }) => `${name}=${edgeSpaces(value) || isQuoted(value) ? `"${value}"` : value}`;

/** The text with the changes made to its rows. `origin` is the position of a row in the text, or null for a new one. */
export function writeText(text, rows) {
  const { lines, rows: before } = readText(text);
  const written = lines.map(({ content, end }) => content + end);
  const end = lines[0]?.end || "\n";
  for (const row of rows) {
    if (row.origin === null) continue;
    const { first, line, ...old } = before[row.origin];
    if (row.deleted) {
      written.fill("", first, line + 1);
      continue;
    }
    if (row.name !== old.name || row.value !== old.value) written[line] = assignment(row) + lines[line].end;
    const description = describe(row.description);
    if (description === old.description) continue;
    written.fill("", first, line);
    if (description) written[line] = `# ${description}${end}${written[line]}`;
  }
  let result = written.join("");
  const added = rows.filter((row) => row.origin === null && !row.deleted && !isBlank(row));
  const last = splitLines(result).at(-1);
  if (added.length && last) {
    if (!last.end) result += end;
    if (strip(last.content).startsWith("#")) result += end; // that comment must not describe the new variable
  }
  for (const row of added) result += (describe(row.description) && `# ${describe(row.description)}${end}`) + assignment(row) + end;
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
    if (describe(description).includes("=")) errors.description = "group.description_equals";
    names.add(name);
    return errors;
  });
}
