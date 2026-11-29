// Server refusals read in the UI language, ids and all (spec 19 section 15).
import { test } from "node:test";
import assert from "node:assert/strict";
import { install } from "./dom-shim.js";

install();
const { setLang } = await import("../i18n.js");
const { serverText } = await import("../api.js");

test("a refusal with an id is translated around the id", () => {
  setLang("ja");
  assert.equal(serverText("PRJ-002 is taken; choose another project id"), "PRJ-002 は使用済みです。別のプロジェクトIDを指定してください。");
  assert.equal(serverText("DOC-SRS-0001 already exists; changing a document goes through a Decision Record"), "DOC-SRS-0001 は作成済みです。成果物の変更は変更管理票で行います。");
  assert.equal(serverText("only approved records can be propagated: DR-0001, DR-0003"), "反映できるのは承認済みの変更管理票だけです: DR-0001, DR-0003");
});

test("the more specific template wins over the generic one", () => {
  setLang("ja");
  assert.equal(serverText("user bob does not exist"), "ユーザー bob はいません。");
  assert.equal(serverText("DR-0009 does not exist"), "DR-0009 はありません。");
  assert.equal(serverText("DOC-BRD-0001 does not exist; run the brd stage first"), "DOC-BRD-0001 がありません。先に brd 工程を実行してください。");
  assert.equal(
    serverText("DOC-BRD-0001 v1 is in_review; approve the brd phase first: masterba review approve --project PRJ-001 --stage brd --by NAME"),
    "DOC-BRD-0001 v1 is in_review。先に brd フェーズを承認してください（CLI: masterba review approve --project PRJ-001 --stage brd --by NAME）。",
  );
});

test("fixed refusals still translate and unknown ones are shown as sent", () => {
  setLang("ja");
  assert.equal(serverText("sign in first"), "先にサインインしてください。");
  assert.equal(serverText("something new (x)"), "something new (x)");
  setLang("en");
  assert.equal(serverText("PRJ-002 is taken; choose another project id"), "PRJ-002 is taken; choose another project id");
});
