import assert from "node:assert/strict";
import { test } from "node:test";
import { api, ApiError, SESSION_INVALID_EVENT } from "../src/api.ts";
import { readToken, writeToken } from "../src/session.ts";

const values = new Map();
globalThis.sessionStorage = {
  getItem: (key) => values.get(key) ?? null,
  setItem: (key, value) => values.set(key, value),
  removeItem: (key) => values.delete(key),
};
globalThis.window = new EventTarget();
let invalidations = 0;
window.addEventListener(SESSION_INVALID_EVENT, (event) => {
  if (event.detail === readToken()) {
    invalidations += 1;
    writeToken(null);
  }
});

function respond(status, detail = "Request failed") {
  globalThis.fetch = async () => Response.json({ detail }, { status });
}

test("a saved token survives route reloads and ordinary API errors", async () => {
  writeToken("valid-token");
  assert.equal(readToken(), "valid-token");
  for (const status of [403, 404, 409]) {
    respond(status);
    await assert.rejects(api("/workspaces/8/documents/7", "GET", undefined, readToken()),
      (error) => error instanceof ApiError && error.status === status);
    assert.equal(readToken(), "valid-token");
  }
  globalThis.fetch = async () => { throw new TypeError("Network unavailable"); };
  await assert.rejects(api("/workspaces/8/documents/7", "GET", undefined, readToken()), TypeError);
  assert.equal(readToken(), "valid-token");
  assert.equal(invalidations, 0);
});

test("only an invalid authenticated session triggers reauthentication", async () => {
  respond(401, "Invalid credentials");
  await assert.rejects(api("/auth/login", "POST", { email: "a@example.com" }),
    (error) => error instanceof ApiError && error.status === 401);
  assert.equal(readToken(), "valid-token");
  respond(401, "Invalid token");
  await assert.rejects(api("/auth/me", "GET", undefined, readToken()),
    (error) => error instanceof ApiError && error.status === 401);
  assert.equal(readToken(), null);
  assert.equal(invalidations, 1);
});

test("a late 401 for a previous token cannot end a newer session", async () => {
  writeToken("new-token");
  respond(401, "Invalid token");
  await assert.rejects(api("/auth/me", "GET", undefined, "old-token"),
    (error) => error instanceof ApiError && error.status === 401);
  assert.equal(readToken(), "new-token");
  assert.equal(invalidations, 1);
});
