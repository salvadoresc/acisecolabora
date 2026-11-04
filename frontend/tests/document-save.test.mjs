import assert from "node:assert/strict";
import { test } from "node:test";
import { api, ApiError, ApiTimeoutError } from "../src/api.ts";
import { incomingRevisionAction, submitDocumentSave } from "../src/documentSave.ts";

const original = { id: 1, title: "Document", content: "before", revision: 1 };
const saved = { ...original, content: "after", revision: 2 };
const draft = { title: "Document", content: "after", expected_revision: 1 };

test("confirmed HTTP save returns the committed revision", async () => {
  const calls = [];
  const result = await submitDocumentSave("/document/1", "token", draft, async (_path, method, body) => {
    calls.push({ method, body });
    return saved;
  });
  assert.equal(result.kind, "confirmed");
  assert.equal(result.document.revision, 2);
  assert.deepEqual(calls, [{ method: "PATCH", body: draft }]);
});

test("explicit HTTP error allows retry with the unchanged draft", async () => {
  let attempts = 0;
  const request = async () => {
    attempts += 1;
    if (attempts === 1) throw new ApiError(403, "Forbidden");
    return saved;
  };
  const failed = await submitDocumentSave("/document/1", "token", draft, request);
  assert.equal(failed.kind, "failed");
  assert.deepEqual(draft, { title: "Document", content: "after", expected_revision: 1 });
  const retried = await submitDocumentSave("/document/1", "token", draft, request);
  assert.equal(retried.kind, "confirmed");
  assert.equal(attempts, 2);
});

test("HTTP timeout aborts a pending request", async () => {
  globalThis.fetch = (_url, options) => new Promise((_resolve, reject) => {
    options.signal.addEventListener("abort", () => reject(new DOMException("Aborted", "AbortError")));
  });
  await assert.rejects(api("/document/1", "PATCH", draft, "token", 20), ApiTimeoutError);
});

test("disconnect during save is uncertain and preserves the draft", async () => {
  const request = async (_path, method) => {
    if (method === "PATCH") throw new TypeError("Network unavailable");
    return original;
  };
  const result = await submitDocumentSave("/document/1", "token", draft, request);
  assert.equal(result.kind, "uncertain");
  assert.equal(result.latest, null);
  assert.equal(draft.content, "after");
});

test("late confirmation is never reported as success and retry cannot duplicate a revision", async () => {
  let server = original;
  let writes = 0;
  const request = async (_path, method, body) => {
    if (method === "GET") return server;
    if (server.revision !== body.expected_revision) throw new ApiError(409, "Stale revision");
    server = { ...server, content: body.content, revision: 2 };
    writes += 1;
    throw new ApiTimeoutError();
  };
  const first = await submitDocumentSave("/document/1", "token", draft, request);
  assert.equal(first.kind, "uncertain");
  assert.equal(first.latest.revision, 2);
  const retry = await submitDocumentSave("/document/1", "token", draft, request);
  assert.equal(retry.kind, "conflict");
  assert.equal(retry.latest.revision, 2);
  assert.equal(writes, 1);
  assert.equal(draft.content, "after");
});

test("two concurrent saves from one base revision yield one commit and one conflict", async () => {
  let server = original;
  let writes = 0;
  const request = async (_path, method, body) => {
    if (method === "GET") return server;
    if (server.revision !== body.expected_revision) throw new ApiError(409, "Stale revision");
    server = { ...server, content: body.content, revision: 2 };
    writes += 1;
    return server;
  };
  const results = await Promise.all([
    submitDocumentSave("/document/1", "token", draft, request),
    submitDocumentSave("/document/1", "token", { ...draft, content: "other" }, request),
  ]);
  assert.deepEqual(results.map((result) => result.kind).sort(), ["confirmed", "conflict"]);
  assert.equal(writes, 1);
});

test("second browser applies a committed revision without a draft", () => {
  assert.equal(incomingRevisionAction(original, { title: original.title, content: original.content }, saved), "replace");
});

test("second browser preserves an unsaved draft and flags the new revision", () => {
  assert.equal(incomingRevisionAction(original, { title: original.title, content: "local draft" }, saved), "conflict");
});
