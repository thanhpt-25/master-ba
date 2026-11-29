// Questions page: the status filter keeps a long ledger short.
import { test } from "node:test";
import assert from "node:assert/strict";
import { install } from "./dom-shim.js";

install();
const i18n = await import("../i18n.js");
i18n.setLang("en");
const { filterQuestions, questionCounts } = await import("../views/questions.js");

const q = (id, status) => ({ id, status });
const ledger = [q("Q-0001", "answered"), q("Q-0002", "open"), q("Q-0003", "withdrawn"), q("Q-0004", "open")];

test("counts every status and all", () => {
  assert.deepEqual(questionCounts(ledger), { all: 4, open: 2, answered: 1, withdrawn: 1 });
});

test("one status shows only that status", () => {
  assert.deepEqual(filterQuestions(ledger, "open").map((x) => x.id), ["Q-0002", "Q-0004"]);
  assert.deepEqual(filterQuestions(ledger, "answered").map((x) => x.id), ["Q-0001"]);
});

test("all shows open questions first, then the rest in ledger order", () => {
  assert.deepEqual(filterQuestions(ledger, "all").map((x) => x.id), ["Q-0002", "Q-0004", "Q-0001", "Q-0003"]);
});
