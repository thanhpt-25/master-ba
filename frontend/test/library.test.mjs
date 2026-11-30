// Template library helpers (spec 29): coverage labels and when a set may be applied.
import { test } from "node:test";
import assert from "node:assert/strict";
import { install } from "./dom-shim.js";

install();
(await import("../i18n.js")).setLang("en");
const { canApply, kindLabel, setLabel } = await import("../views/library.js");

test("data kinds read as words, unknown ones by their name", () => {
  assert.equal(kindLabel("list:$trace"), "Traceability");
  assert.equal(kindLabel("header:$document.author"), "Author");
  assert.equal(kindLabel("section:background"), "Background and purpose");
  assert.equal(kindLabel("section:other"), "Section other");
  assert.equal(kindLabel("field:priority"), "Column priority");
  assert.equal(kindLabel("odd"), "odd");
});

test("a set with gaps needs the tick, the set in use needs no apply", () => {
  assert.equal(canApply(null, true, "default"), false);
  assert.equal(canApply({ set: "acme", gaps: 0 }, false, "default"), true);
  assert.equal(canApply({ set: "acme", gaps: 3 }, false, "default"), false);
  assert.equal(canApply({ set: "acme", gaps: 3 }, true, "default"), true);
  assert.equal(canApply({ set: "default", gaps: 0 }, false, "default"), false);
});

test("the built-in set has a name, others show title and id", () => {
  assert.equal(setLabel({ id: "default", builtin: true }), "MasterBA standard");
  assert.equal(setLabel({ id: "acme", title: "ACME" }), "ACME (acme)");
  assert.equal(setLabel({ id: "acme", title: null }), "acme");
});

test("Markdown kinds read as words (spec 32)", () => {
  assert.equal(kindLabel("diagram:sequence"), "Sequence diagrams");
  assert.equal(kindLabel("trace_diagram"), "Trace diagram");
});

test("the coverage lists the Markdown templates under the Excel ones", async () => {
  const { coverageTable } = await import("../views/library.js");
  const type = (state, dropped) => ({ doc_type: "BRD", state, dropped, rows: [] });
  const both = coverageTable({ types: [type("fallback", [])], markdown: [type("custom", ["diagram:er"])] });
  assert.equal(both.querySelectorAll("table").length, 2);
  assert.match(both.textContent, /ER diagrams/);
  assert.equal(coverageTable({ types: [type("fallback", [])] }).querySelectorAll("table").length, 1);
});

test("a Markdown cell is the set's own only for a company set that has the file", async () => {
  const { markdownCell } = await import("../views/templates.js");
  assert.equal(markdownCell({ builtin: true, markdown: ["BRD"] }, "BRD"), "standard");
  assert.equal(markdownCell({ builtin: false, markdown: ["BRD"] }, "BRD"), "own");
  assert.equal(markdownCell({ builtin: false, markdown: [] }, "SRS"), "standard");
});
