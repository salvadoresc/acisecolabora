import assert from "node:assert/strict";
import { test } from "node:test";
import { classifyRemoteDraft, compareDraftLines, upsertRemoteDraft } from "../src/liveDraft.ts";

const persisted = { revision: 4, title: "Shared", content: "saved\nline two" };
const remote = {
  type: "draft", document_id: 7, actor_id: 2, author_email: "editor@example.com",
  session_id: "peer-a", base_revision: 4, sequence: 1,
  title: "Shared", content: "typing\nline two",
};

test("clean observer can preview an uncommitted remote draft", () => {
  assert.equal(classifyRemoteDraft(persisted, { title: "Shared", content: "saved\nline two" }, remote), "viewing");
});

test("simultaneous local text is retained and classified separately", () => {
  assert.equal(classifyRemoteDraft(persisted, { title: "Shared", content: "my unsaved text" }, remote), "simultaneous");
});

test("draft from an older persisted base is marked stale", () => {
  assert.equal(classifyRemoteDraft(persisted, { title: "Shared", content: "saved\nline two" }, { ...remote, base_revision: 3 }), "stale");
});

test("line comparison retains line breaks and marks different rows", () => {
  const comparison = compareDraftLines("one\ntwo\nthree", "one\nremote\nthree");
  assert.deepEqual(comparison.rows.map((row) => row.different), [false, true, false]);
  assert.equal(comparison.rows[1].local, "two");
  assert.equal(comparison.rows[1].remote, "remote");
  assert.equal(comparison.truncated, false);
});

test("line comparison caps long drafts for a usable preview", () => {
  const comparison = compareDraftLines("a\nb\nc", "a\nb\nc", 2);
  assert.equal(comparison.rows.length, 2);
  assert.equal(comparison.truncated, true);
});

test("out-of-order events cannot replace a newer draft from the same session", () => {
  const newer = { ...remote, sequence: 5, content: "latest" };
  const sameSessionOlder = { ...remote, sequence: 4, content: "delayed" };
  assert.deepEqual(upsertRemoteDraft([newer], sameSessionOlder), [newer]);
  assert.deepEqual(upsertRemoteDraft([newer], { ...remote, sequence: 6, content: "next" })[0].content, "next");
});

test("concurrent authors stay separate by session identifier", () => {
  const drafts = upsertRemoteDraft([remote], { ...remote, session_id: "peer-b", actor_id: 3, content: "another" });
  assert.equal(drafts.length, 2);
  assert.equal(drafts[0].content, "typing\nline two");
  assert.equal(drafts[1].content, "another");
});
