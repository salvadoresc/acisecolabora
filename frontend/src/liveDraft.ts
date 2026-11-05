export type DraftText = { title: string; content: string };

export type RemoteDraft = DraftText & {
  document_id: number;
  actor_id: number;
  author_email: string;
  session_id: string;
  base_revision: number;
  sequence: number;
};

export function classifyRemoteDraft(
  persisted: DraftText & { revision: number },
  local: DraftText,
  remote: DraftText & { base_revision: number },
): "viewing" | "simultaneous" | "stale" {
  if (remote.base_revision !== persisted.revision) return "stale";
  return local.title !== persisted.title || local.content !== persisted.content ? "simultaneous" : "viewing";
}

export function upsertRemoteDraft(drafts: RemoteDraft[], incoming: RemoteDraft): RemoteDraft[] {
  const existing = drafts.find((draft) => draft.session_id === incoming.session_id);
  if (existing && existing.sequence >= incoming.sequence) return drafts;
  return [...drafts.filter((draft) => draft.session_id !== incoming.session_id), incoming];
}

export function compareDraftLines(localContent: string, remoteContent: string, limit = 80) {
  const local = localContent.split("\n");
  const remote = remoteContent.split("\n");
  const length = Math.min(Math.max(local.length, remote.length), limit);
  return {
    rows: Array.from({ length }, (_, index) => ({
      number: index + 1,
      local: local[index] ?? "",
      remote: remote[index] ?? "",
      different: local[index] !== remote[index],
    })),
    truncated: Math.max(local.length, remote.length) > limit,
  };
}
