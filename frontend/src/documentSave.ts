import { api, ApiError, type Document } from "./api.ts";

export type SaveDraft = { title: string; content: string; expected_revision: number };
type Request = typeof api;

export type SaveResult =
  | { kind: "confirmed"; document: Document }
  | { kind: "conflict"; latest: Document | null }
  | { kind: "failed"; error: Error }
  | { kind: "uncertain"; error: Error; latest: Document | null };

export function incomingRevisionAction(
  current: Document | null,
  draft: { title: string; content: string },
  incoming: Document,
): "ignore" | "replace" | "conflict" {
  if (current && incoming.revision < current.revision) return "ignore";
  if (!current) return "replace";
  const hasDraft = draft.title !== current.title || draft.content !== current.content;
  if (hasDraft && incoming.revision === current.revision) return "ignore";
  return hasDraft && incoming.revision !== current.revision ? "conflict" : "replace";
}

export async function submitDocumentSave(
  path: string,
  token: string,
  draft: SaveDraft,
  request: Request = api,
): Promise<SaveResult> {
  try {
    const document = await request<Document>(path, "PATCH", draft, token);
    return { kind: "confirmed", document };
  } catch (cause) {
    const error = cause instanceof Error ? cause : new Error("Save failed");
    if (cause instanceof ApiError && cause.status !== 409 && cause.status < 500) {
      return { kind: "failed", error };
    }
    let latest: Document | null = null;
    try {
      latest = await request<Document>(path, "GET", undefined, token);
    } catch { /* The local draft remains authoritative until a later check. */ }
    if (cause instanceof ApiError && cause.status === 409) return { kind: "conflict", latest };
    return { kind: "uncertain", error, latest: latest?.revision !== draft.expected_revision ? latest : null };
  }
}
