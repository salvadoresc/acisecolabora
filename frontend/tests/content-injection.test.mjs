import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";
import React from "react";
import { renderToStaticMarkup } from "react-dom/server";

const documents = readFileSync(new URL("../src/Documents.tsx", import.meta.url), "utf8");
const history = readFileSync(new URL("../src/VersionHistory.tsx", import.meta.url), "utf8");

test("document and version views bind untrusted content as React text", () => {
  const payload = "<script>globalThis.injected=true</script>\n<img src=x onerror=alert(1)>";
  const markup = renderToStaticMarkup(React.createElement("pre", null, payload));
  assert.ok(markup.includes("&lt;script&gt;"));
  assert.ok(markup.includes("&lt;img src=x onerror=alert(1)&gt;"));
  assert.ok(!markup.includes("<script>"));
  assert.ok(!markup.includes("<img"));

  assert.match(documents, /<pre className="conflict-notice__preview">\{serverConflict\.title\}/);
  assert.match(documents, /<pre className="live-draft__preview">\{remote\.content\}<\/pre>/);
  assert.match(documents, /<textarea[^>]+value=\{content\}/);
  assert.match(history, /<pre[^>]+>\{preview\.content\}<\/pre>/);
  for (const source of [documents, history]) {
    assert.doesNotMatch(source, /dangerouslySetInnerHTML|\.innerHTML\s*=|insertAdjacentHTML/);
  }
});
