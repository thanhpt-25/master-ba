// Spec 64: the run view lists the calls by role and the timeline of a run's trace.
import { test } from "node:test";
import assert from "node:assert/strict";
import { install } from "./dom-shim.js";

install();
const i18n = await import("../i18n.js");
i18n.setLang("en");
const { traceRoleRows, traceTimelineRows } = await import("../views/activity.js");

const trace = {
  summary: {
    calls: 3,
    refused: 1,
    seconds_in_calls: 7.5,
    by_role: {
      qa: { calls: 1, refused: 0, input_new: 300, input_cached: 0, output: 40, seconds: 2.5 },
      writer: { calls: 2, refused: 1, input_new: 900, input_cached: 100, output: 200, seconds: 5 },
    },
  },
  timeline: [
    { kind: "open", offset: 0 },
    { kind: "round", offset: 0, round: 1 },
    { kind: "call", offset: 0.1, round: 1, role: "writer", tool: "submit_brd", model: "m", input_new: 400, input_cached: 0, output: 100, result: "gate failed" },
    { kind: "gate", offset: 2, role: "writer", errors: 2 },
    { kind: "call", offset: 3, attempt: 2, role: "coder", step: "slices", slice: "SL-01", model: "", input_new: 1, input_cached: 2, output: 3, result: "accepted" },
    { kind: "review", offset: 4, artifact: "draft", blocking: 1 },
    { kind: "finish", offset: 5, status: "done" },
  ],
};

test("the calls by role give tokens as total and new, cached, output", () => {
  assert.deepEqual(traceRoleRows(trace), [
    ["qa", 1, 0, "340 (300 / 0 / 40)", "2.5s"],
    ["writer", 2, 1, "1200 (900 / 100 / 200)", "5.0s"],
  ]);
  assert.deepEqual(traceRoleRows({}), []);
});

test("the timeline shows calls, rounds, gates, reviews and the end, not the open line", () => {
  const rows = traceTimelineRows(trace);
  assert.equal(rows.length, 6);
  assert.deepEqual(rows[0], ["+0.0s", "", "", "Round 1 started", "", "", ""]);
  assert.deepEqual(rows[1], ["+0.1s", 1, "writer", "submit_brd", "m", "500 (400 / 0 / 100)", "gate failed"]);
  assert.equal(rows[2][3], "Gate of writer: 2 error(s)");
  assert.deepEqual(rows[3].slice(1, 5), ["#2", "coder", "slices SL-01", "-"]);
  assert.equal(rows[4][3], "QA on draft: 1 blocking");
  assert.equal(rows[5][3], "Run ended done");
});
