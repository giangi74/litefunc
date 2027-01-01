/**
 * What the editor suggests about the module litefunc: what `event` and `context` have, and the names to import.
 * The list is that of the texts, suggest.<owner>.<name>: a test compares it with the module.
 * This module and console.js import each other: use what is imported only inside functions.
 */
import { texts } from "./console.js";

/** What is written for those that need something in parentheses, with the places to fill. */
const CALLS = {
  "event.json": "json()",
  "event.param": 'param("${1:name}")',
  "event.file": 'file("${1:field}")',
  "litefunc.Response": "Response(${1:body}, status=${2:200})",
  "litefunc.InvalidData": "InvalidData(${1:message})",
  "litefunc.Failure": "Failure(${1:message}, status=${2:500})",
  "litefunc.Stop": "Stop(${1:body})",
};

const namesOf = (owner) => Object.keys(texts).filter((key) => key.startsWith(`suggest.${owner}.`)).map((key) => key.split(".")[2]);

/** The names that a file imports from litefunc: on one line, or on more in parentheses. */
function imported(text) {
  const names = /^[ \t]*from litefunc import (\([^)]*\)|.*)/m.exec(text)?.[1] ?? "";
  return namesOf("litefunc").filter((name) => names.includes("*") || new RegExp(`\\b${name}\\b`).test(names));
}

function suggest(monaco, model, position) {
  const { word, startColumn, endColumn } = model.getWordUntilPosition(position);
  const line = model.getLineContent(position.lineNumber);
  const before = line.slice(0, startColumn - 1);
  const importing = /^\s*from litefunc import\b/.test(before);
  const owner = importing ? "litefunc" : /(?<![\w.])(event|context|litefunc)\.$/.exec(before)?.[1];
  // elsewhere only what has the letters already written, or the editor would not suggest the words of the file any more
  const names = owner ? namesOf(owner) : word && !before.endsWith(".") ? imported(model.getValue()).filter((name) => name.startsWith(word)) : [];
  const plain = importing || line[endColumn - 1] === "(";
  const { CompletionItemKind: kinds, CompletionItemInsertTextRule: rules } = monaco.languages;
  return {
    suggestions: names.map((name) => {
      const id = `${owner ?? "litefunc"}.${name}`;
      return {
        label: name,
        detail: texts[`suggest.${id}`],
        kind: id.startsWith("litefunc.") ? kinds.Class : id in CALLS ? kinds.Method : kinds.Property,
        insertText: plain ? name : (CALLS[id] ?? name),
        insertTextRules: rules.InsertAsSnippet,
        range: { startLineNumber: position.lineNumber, endLineNumber: position.lineNumber, startColumn, endColumn },
      };
    }),
  };
}

export function connectSuggestions(monaco) {
  monaco.languages.registerCompletionItemProvider("python", {
    triggerCharacters: ["."],
    provideCompletionItems: (model, position) => suggest(monaco, model, position),
  });
}
