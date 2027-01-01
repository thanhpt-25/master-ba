// The Implementation tab's pure helpers (spec 44 section 8.1).
import { test } from "node:test";
import assert from "node:assert/strict";
import { install } from "./dom-shim.js";

install();
const i18n = await import("../i18n.js");
i18n.setLang("en");
const { chosenStack, coverageRows, formatSize, groupByFolder, isActive, levelRows, optionsOf, resumableRun } = await import("../views/code.js");

test("files are grouped by folder, sorted, with their file name", () => {
  const groups = groupByFolder([
    { path: "backend/src/access/b.ts", size: 1 },
    { path: "package.json", size: 2 },
    { path: "backend/src/access/a.ts", size: 3 },
    { path: "backend/src/abc/x.ts", size: 4 },
  ]);
  assert.deepEqual(groups.map((g) => g.folder), [".", "backend/src/abc", "backend/src/access"]);
  assert.deepEqual(groups[2].files.map((f) => f.name), ["a.ts", "b.ts"]);
  assert.equal(groups[0].files[0].name, "package.json");
});

test("sizes read in bytes, kilobytes and megabytes", () => {
  assert.equal(formatSize(12), "12 B");
  assert.equal(formatSize(2048), "2.0 KB");
  assert.equal(formatSize(3 * 1024 * 1024), "3.0 MB");
});

test("a row per level that ran, in result order", () => {
  const totals = { IT: { passed: 5 }, UT: { passed: 4, failed: 1, error: 0, skipped: 2, manual: 1, not_run: 3 } };
  assert.deepEqual(levelRows(totals), [["UT", 4, 1, 0, 2, 1, 3], ["IT", 5, 0, 0, 0, 0, 0]]);
  assert.deepEqual(levelRows({}), []);
});

test("coverage rows are checked against the minimum", () => {
  const rows = coverageRows({ coverage_min: 80, coverage_layers: { domain: 95, application: 70 }, coverage_contexts: { access: 80 } });
  assert.deepEqual(rows.map((r) => [r.kind, r.name, r.ok]), [["layer", "application", false], ["layer", "domain", true], ["context", "access", true]]);
});

test("only an escalated run with a checkpoint is offered for resume", () => {
  assert.equal(resumableRun([{ run_id: "RUN-0003", resumable: false }, { run_id: "RUN-0002", resumable: true }]).run_id, "RUN-0002");
  assert.equal(resumableRun([]), null);
});

test("a job that is queued or running keeps the page polling", () => {
  assert.equal(isActive({ status: "running" }), true);
  assert.equal(isActive({ status: "queued" }), true);
  assert.equal(isActive({ status: "done" }), false);
  assert.equal(isActive(null), false);
});

test("the pick wins over the saved stack; without either there is none", () => {
  const saved = { profile: "fastapi-react", options: { frontend: "react" } };
  assert.deepEqual(chosenStack({ choice: saved }, { profile: null, options: {} }), saved);
  assert.deepEqual(chosenStack({ choice: saved }, { profile: "nestjs-react", options: { frontend: "none" } }), { profile: "nestjs-react", options: { frontend: "none" } });
  assert.equal(chosenStack({ choice: null }, { profile: null, options: {} }), null);
});

test("options start at the saved value, else the first value", () => {
  const profile = { options: { frontend: { label: "Frontend", values: ["react", "none"] } } };
  assert.equal(optionsOf(profile, null)[0].value, "react");
  assert.equal(optionsOf(profile, { options: { frontend: "none" } })[0].value, "none");
});

test("a change line names the slices and the items no slice covers", async () => {
  const { changeLine } = await import("../views/code.js");
  assert.equal(changeLine({ affected: ["SL-02"], uncovered: [] }), "SL-02");
  assert.equal(changeLine({ affected: [], uncovered: ["DOC-X#item.1"] }), "- (DOC-X#item.1)");
});

test("a stopped run shows its reason and what a person can do (spec 45 section 4, spec 55)", async () => {
  const { stopLine, STOP_REASONS } = await import("../views/code.js");
  assert.equal(stopLine({ status: "done" }), null);
  assert.equal(stopLine(null), null);
  const line = stopLine({ stop_reason: "budget", advice: "raise impl_token_budget" });
  assert.equal(line.advice, "raise impl_token_budget");
  assert.ok(line.reason.length > 0);
  assert.deepEqual(Object.keys(STOP_REASONS).sort(), ["budget", "credential", "no_progress", "requested", "safety_limit", "unreachable"]);
});
