// The Questions page status filter: counts per status, filtering, default filter.
import { test } from "node:test";
import assert from "node:assert/strict";
import { install } from "./dom-shim.js";

install();
const i18n = await import("../i18n.js");
i18n.setLang("en");
const { filterQuestions, initialStatus, questionCounts, QUESTION_STATUSES } = await import("../views/questions.js");

const q = (id, status, extra = {}) => ({
  id,
  status,
  origin: "agent",
  stage: "BRD",
  text: `Question ${id}`,
  refs: [],
  answer: status === "answered" ? `Answer to ${id}` : null,
  source: null,
  ...extra,
});
const ledger = [q("Q-0003", "answered"), q("Q-0001", "open", { refs: ["REQ-0002"] }), q("Q-0004", "withdrawn"), q("Q-0002", "open", { text: "Who approves overtime?" })];

test("counts every status and all", () => {
  assert.deepEqual(QUESTION_STATUSES, ["open", "answered", "withdrawn"]);
  assert.deepEqual(questionCounts(ledger), { all: 4, open: 2, answered: 1, withdrawn: 1 });
  assert.deepEqual(questionCounts([]), { all: 0, open: 0, answered: 0, withdrawn: 0 });
});

test("filters by status, open questions first then by id", () => {
  assert.deepEqual(filterQuestions(ledger).map((x) => x.id), ["Q-0001", "Q-0002", "Q-0003", "Q-0004"]);
  assert.deepEqual(filterQuestions(ledger, "open").map((x) => x.id), ["Q-0001", "Q-0002"]);
  assert.deepEqual(filterQuestions(ledger, "answered").map((x) => x.id), ["Q-0003"]);
  assert.deepEqual(filterQuestions(ledger, "withdrawn").map((x) => x.id), ["Q-0004"]);
});

test("the text filter reads id, text, answer and references", () => {
  assert.deepEqual(filterQuestions(ledger, "all", "overtime").map((x) => x.id), ["Q-0002"]);
  assert.deepEqual(filterQuestions(ledger, "all", "answer to").map((x) => x.id), ["Q-0003"]);
  assert.deepEqual(filterQuestions(ledger, "all", "req-0002").map((x) => x.id), ["Q-0001"]);
  assert.deepEqual(filterQuestions(ledger, "answered", "overtime"), []);
});

test("starts on the saved filter, else open while any are open, else all", () => {
  const counts = questionCounts(ledger);
  assert.equal(initialStatus("answered", counts), "answered");
  assert.equal(initialStatus("all", counts), "all");
  assert.equal(initialStatus(null, counts), "open");
  assert.equal(initialStatus("bogus", counts), "open");
  assert.equal(initialStatus(null, questionCounts([q("Q-0001", "answered")])), "all");
});
