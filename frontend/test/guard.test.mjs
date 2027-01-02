import { test } from "node:test";
import assert from "node:assert/strict";
import { findingsNote, injectionLines, isInjectionRefusal, parseTerms } from "../views/guard.js";

test("findingsNote counts the kinds and is null when nothing was found", () => {
  assert.equal(findingsNote([]), null);
  assert.equal(findingsNote(undefined), null);
  const note = findingsNote([{ kind: "email" }, { kind: "email" }, { kind: "phone" }]);
  assert.match(note, /3/);
  assert.match(note, /×2/);
});

test("parseTerms splits lines and commas, drops short words and repeats", () => {
  assert.deepEqual(parseTerms("ABC銀行\nabc銀行, X,  Contoso 、Fabrikam"), ["ABC銀行", "Contoso", "Fabrikam"]);
});

test("injectionLines shows where and what, at most five, and counts the rest", () => {
  assert.deepEqual(injectionLines(undefined), []);
  const found = Array.from({ length: 7 }, (_, i) => ({ where: `line ${i + 1}`, excerpt: "ignore it" }));
  const lines = injectionLines(found);
  assert.equal(lines.length, 6);
  assert.equal(lines[0], "line 1: ignore it");
  assert.match(lines[5], /2/);
});

test("isInjectionRefusal knows the refusal of spec 65 and nothing else", () => {
  assert.equal(isInjectionRefusal(new Error("the answer holds text that reads like instructions to a model: line 1")), true);
  assert.equal(isInjectionRefusal(new Error("an answer is required")), false);
  assert.equal(isInjectionRefusal(undefined), false);
});
