import { useEffect, useRef, useState, type FormEvent } from "react";
import { Link, useLocation, useNavigate, useOutletContext, useParams } from "react-router-dom";
import { api, ApiError, type Document, type Workspace } from "./api";
import { incomingRevisionAction, submitDocumentSave } from "./documentSave";
import type { ShellContext } from "./App";
import { VersionHistory } from "./VersionHistory";
import { DocumentSharing } from "./DocumentSharing";

export function DocumentList({ token }: { token: string }) {
  const { workspaceId } = useParams();
  const { refreshDocuments } = useOutletContext<ShellContext>();
  const navigate = useNavigate();
  const location = useLocation();
  const notice = (location.state as { notice?: string } | null)?.notice;
  const [workspace, setWorkspace] = useState<Workspace | null>(null);
  const [documents, setDocuments] = useState<Document[]>([]);
  const [title, setTitle] = useState("");
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(true);
  const [creating, setCreating] = useState(false);

  useEffect(() => {
    setLoading(true);
    setWorkspace(null);
    setDocuments([]);
    Promise.all([
      api<Workspace>(`/workspaces/${workspaceId}`, "GET", undefined, token),
      api<Document[]>(`/workspaces/${workspaceId}/documents`, "GET", undefined, token),
    ])
      .then(([space, items]) => { setWorkspace(space); setDocuments(items); })
      .catch((cause) => setError(cause instanceof Error ? cause.message : "Could not load documents"))
      .finally(() => setLoading(false));
  }, [token, workspaceId]);

  async function createDocument(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setError("");
    setCreating(true);
    try {
      const document = await api<Document>(`/workspaces/${workspaceId}/documents`, "POST", { title }, token);
      if (workspaceId) void refreshDocuments(Number(workspaceId));
      navigate(`/app/workspaces/${workspaceId}/documents/${document.id}`);
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "Could not create document");
    } finally {
      setCreating(false);
    }
  }

  return (
    <main className="page-content mx-auto max-w-3xl p-6 sm:pt-12">
      <h1 className="mt-6 text-3xl font-semibold">{workspace?.name ?? "Documents"}</h1>
      {notice && <p role="status" className="mt-4 text-green-700">{notice}</p>}
      {loading && <p className="mt-6">Loading…</p>}
      {error && <p role="alert" className="mt-6 text-red-700">{error}</p>}
      {!loading && workspace?.role === "manager" && (
        <form className="mt-8 flex gap-2" onSubmit={createDocument}>
          <label className="sr-only" htmlFor="new-document-title">Document title</label>
          <input id="new-document-title" className="min-w-0 flex-1 rounded border p-2" placeholder="Document title" maxLength={120} required value={title} onChange={(event) => setTitle(event.target.value)} />
          <button className="rounded bg-slate-900 px-4 py-2 text-white disabled:opacity-50" disabled={creating}>{creating ? "Creating…" : "Create"}</button>
        </form>
      )}
      {!loading && <ul className="mt-8 space-y-3">{documents.map((document) => (
        <li className="rounded border p-4" key={document.id}>
          <Link className="font-semibold underline" to={`/app/workspaces/${workspaceId}/documents/${document.id}`}>{document.title}</Link>
          <span className="ml-3 text-sm text-slate-600">{document.role}</span>
        </li>
      ))}</ul>}
      {!loading && documents.length === 0 && <p className="mt-6 text-slate-600">No documents available.</p>}
    </main>
  );
}

export function DocumentEditor({ token }: { token: string }) {
  const { workspaceId, documentId } = useParams();
  const { refreshDocuments, workspaces } = useOutletContext<ShellContext>();
  const navigate = useNavigate();
  const path = `/workspaces/${workspaceId}/documents/${documentId}`;
  const [document, setDocument] = useState<Document | null>(null);
  const [title, setTitle] = useState("");
  const [content, setContent] = useState("");
  const [error, setError] = useState("");
  const [saving, setSaving] = useState(false);
  const [deleting, setDeleting] = useState(false);
  const [notice, setNotice] = useState("");
  const [unavailable, setUnavailable] = useState(false);
  const [connection, setConnection] = useState<"connecting" | "connected" | "disconnected">("connecting");
  const [presence, setPresence] = useState<Array<{ id: number; email: string }>>([]);
  const [serverConflict, setServerConflict] = useState<Document | null>(null);
  const socket = useRef<WebSocket | null>(null);
  const currentDocument = useRef<Document | null>(null);
  const draft = useRef({ title: "", content: "" });
  const returnPath = workspaces.some((workspace) => String(workspace.id) === workspaceId)
    ? `/app/workspaces/${workspaceId}/documents`
    : workspaces[0] ? `/app/workspaces/${workspaces[0].id}/documents` : "/app";

  async function loadDocument(isCurrent: () => boolean = () => true) {
    setError("");
    setNotice("");
    setDocument(null);
    setUnavailable(false);
    try {
      const item = await api<Document>(path, "GET", undefined, token);
      if (!isCurrent()) return;
      currentDocument.current = item;
      draft.current = { title: item.title, content: item.content };
      setDocument(item);
      setTitle(item.title);
      setContent(item.content);
      setServerConflict(null);
    } catch (cause) {
      if (!isCurrent()) return;
      if (cause instanceof ApiError && (cause.status === 403 || cause.status === 404)) setUnavailable(true);
      else setError(cause instanceof Error ? cause.message : "Could not load document");
    }
  }

  useEffect(() => {
    let active = true;
    void loadDocument(() => active);
    return () => { active = false; };
  }, [path, token]);

  useEffect(() => {
    if (!document) return;
    let active = true;
    let revoked = false;
    let retry: ReturnType<typeof setTimeout> | undefined;
    let attempts = 0;
    const receiveDocument = (incoming: Document, force = false) => {
      const previous = currentDocument.current;
      const action = incomingRevisionAction(previous, draft.current, incoming);
      if (!force && action === "ignore") return;
      if (!force && action === "conflict") {
        setServerConflict(incoming);
        return;
      }
      currentDocument.current = incoming;
      draft.current = { title: incoming.title, content: incoming.content };
      setDocument(incoming);
      setTitle(incoming.title);
      setContent(incoming.content);
      setServerConflict(null);
      if (workspaceId && incoming.title !== previous?.title) void refreshDocuments(Number(workspaceId));
    };
    const connect = () => {
      if (!active) return;
      setConnection("connecting");
      const scheme = window.location.protocol === "https:" ? "wss:" : "ws:";
      const ws = new WebSocket(`${scheme}//${window.location.host}/api${path}/live`);
      socket.current = ws;
      ws.onopen = () => ws.send(JSON.stringify({ type: "auth", token }));
      ws.onmessage = (event) => {
        let message: Record<string, unknown>;
        try { message = JSON.parse(event.data) as Record<string, unknown>; } catch { return; }
        if (message.type === "snapshot" && message.document) {
          attempts = 0;
          setConnection("connected");
          receiveDocument(message.document as Document);
          setPresence(Array.isArray(message.presence) ? message.presence as Array<{ id: number; email: string }> : []);
        } else if (message.type === "presence") {
          setPresence(Array.isArray(message.users) ? message.users as Array<{ id: number; email: string }> : []);
        } else if (message.type === "changed" && message.document) {
          receiveDocument(message.document as Document);
        } else if (message.type === "access_lost") {
          revoked = true;
          setUnavailable(true);
          setDocument(null);
          setPresence([]);
          ws.close();
        } else if (message.type === "error") {
          setError(message.code === "forbidden"
            ? "Your edit access was removed. Your draft is preserved."
            : typeof message.detail === "string" ? message.detail : "Live update failed.");
          if (message.code === "forbidden") {
            void api<Document>(path, "GET", undefined, token).then((updated) => {
              currentDocument.current = updated;
              setDocument(updated);
            }).catch(() => { setUnavailable(true); setDocument(null); });
          }
        }
      };
      ws.onclose = (event) => {
        if (socket.current === ws) socket.current = null;
        setConnection("disconnected");
        setPresence([]);
        if (revoked || event.code === 1008 || event.code === 4401 || event.code === 4403 || event.code === 4404) {
          setUnavailable(true);
          setDocument(null);
        } else if (active) retry = setTimeout(connect, Math.min(1000 * 2 ** attempts++, 10000));
      };
    };
    connect();
    return () => { active = false; if (retry) clearTimeout(retry); socket.current?.close(); socket.current = null; };
  }, [path, token, document?.id]);

  async function save(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!document || serverConflict || saving) return;
    if (title === document.title && content === document.content) {
      setNotice("This revision already contains your text. Nothing new was saved.");
      setError("");
      return;
    }
    const submitted = { title, content, expected_revision: document.revision };
    setSaving(true);
    setError("");
    setNotice("");
    try {
      const result = await submitDocumentSave(path, token, submitted);
      if (result.kind === "confirmed") {
        const updated = result.document;
        const latest = currentDocument.current;
        if (latest && latest.revision > updated.revision) {
          setServerConflict(latest);
          setNotice("Your save was confirmed, but a newer revision is available. Review it before saving again.");
        } else {
          currentDocument.current = updated;
          setDocument(updated);
          if (draft.current.title === submitted.title && draft.current.content === submitted.content) {
            draft.current = { title: updated.title, content: updated.content };
            setTitle(updated.title);
            setContent(updated.content);
            setServerConflict(null);
          }
          setNotice("Document saved.");
          if (workspaceId && updated.title !== document.title) void refreshDocuments(Number(workspaceId));
        }
      } else if (result.kind === "conflict") {
        if (result.latest) setServerConflict(result.latest);
        setError(result.latest
          ? "The document changed while you were editing. Review both versions below."
          : "The document changed, but the latest revision could not be loaded. Your draft is preserved; reload before retrying.");
      } else if (result.kind === "uncertain") {
        if (result.latest) setServerConflict(result.latest);
        setError("Save confirmation was lost. Your draft is preserved. Review the latest revision before retrying.");
      } else {
        setError(`${result.error.message}. Your draft is preserved; you can retry.`);
      }
    } finally {
      setSaving(false);
    }
  }

  function resolveConflict(useDraft: boolean) {
    if (!serverConflict) return;
    const latest = serverConflict;
    const previous = currentDocument.current;
    currentDocument.current = latest;
    setDocument(latest);
    setServerConflict(null);
    setError("");
    if (!useDraft) {
      draft.current = { title: latest.title, content: latest.content };
      setTitle(latest.title);
      setContent(latest.content);
    } else {
      setNotice("Your draft is ready to save as a new revision. Review it before saving.");
    }
    if (workspaceId && latest.title !== previous?.title) void refreshDocuments(Number(workspaceId));
  }

  async function remove() {
    if (!document || !window.confirm("Delete this document?")) return;
    setError("");
    setDeleting(true);
    try {
      await api<void>(path, "DELETE", undefined, token);
      if (workspaceId) void refreshDocuments(Number(workspaceId));
      navigate(`/app/workspaces/${workspaceId}/documents`, { state: { notice: "Document deleted." } });
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "Could not delete document");
    } finally {
      setDeleting(false);
    }
  }

  const canEdit = document?.role === "edit" || document?.role === "admin";
  return (
    <main className="page-content mx-auto max-w-3xl p-6 sm:pt-12">
      {error && <p role="alert" className="mt-6 text-red-700">{error}</p>}
      {notice && <p role="status" className="mt-4 text-green-700">{notice}</p>}
      {unavailable && <section role="alert" className="mt-6 rounded border p-5">
        <h1 className="text-xl font-semibold">No tienes acceso a este documento</h1>
        <p className="mt-2">No tienes permisos para visualizar este documento o ya no está disponible para tu cuenta</p>
        <Link className="mt-4 inline-block underline" to={returnPath}>Volver a mis documentos</Link>
      </section>}
      {!document && !error && !unavailable && <p className="mt-6">Loading…</p>}
      {document && <>
        <div className="mt-4 rounded border p-3 text-sm" role="status">
          <span>Live: {connection}</span>
          <span className="ml-3">{presence.length} connected</span>
          {presence.length > 0 && <span className="ml-2">({presence.map((user) => user.email).join(", ")})</span>}
        </div>
        {serverConflict && <section className="conflict-notice mt-4" aria-label="Editing conflict">
          <h2 className="conflict-notice__title">Another revision is available</h2>
          <p className="conflict-notice__description">Your draft is preserved. Server revision {serverConflict.revision}:</p>
          <pre className="conflict-notice__preview">{serverConflict.title}{"\n\n"}{serverConflict.content}</pre>
          <div className="conflict-notice__actions">
            <button type="button" className="conflict-notice__button" onClick={() => resolveConflict(false)}>Load server version</button>
            <button type="button" className="conflict-notice__button conflict-notice__button--primary" onClick={() => resolveConflict(true)}>Keep my draft and review</button>
          </div>
        </section>}
        <form className="mt-6 space-y-4" onSubmit={save}>
          <label className="block">Title
            <input className="mt-1 w-full rounded border p-2" maxLength={120} required readOnly={!canEdit} value={title} onChange={(event) => { draft.current.title = event.target.value; setTitle(event.target.value); }} />
          </label>
          <label className="block">Content
            <textarea className="mt-1 min-h-80 w-full rounded border p-2 font-mono" maxLength={1000000} readOnly={!canEdit} value={content} onChange={(event) => { draft.current.content = event.target.value; setContent(event.target.value); }} />
          </label>
          <p className="text-sm text-slate-600">{document.role} access · revision {document.revision}</p>
          <div className="flex flex-wrap gap-4">
            {canEdit && <button className="rounded bg-slate-900 px-4 py-2 text-white disabled:opacity-50" disabled={saving || !!serverConflict}>{saving ? "Saving…" : "Save"}</button>}
            <button className="underline" type="button" onClick={() => { if ((title !== document.title || content !== document.content) && !window.confirm("Discard unsaved changes and reload?")) return; void loadDocument(); }}>Reload</button>
            {document.role === "admin" && <button className="text-red-700 underline disabled:opacity-50" type="button" disabled={deleting} onClick={() => void remove()}>{deleting ? "Deleting…" : "Delete"}</button>}
          </div>
        </form>
        <VersionHistory path={path} token={token} document={document} onRestored={(updated) => {
          currentDocument.current = updated;
          draft.current = { title: updated.title, content: updated.content };
          setServerConflict(null);
          setDocument(updated);
          setTitle(updated.title);
          setContent(updated.content);
        }} />
        {document.role === "admin" && <DocumentSharing path={path} token={token} onChanged={async () => {
          try {
            const updated = await api<Document>(path, "GET", undefined, token);
            currentDocument.current = updated;
            setDocument(updated);
          } catch {
            navigate(`/app/workspaces/${workspaceId}/documents`);
          }
        }} />}
      </>}
    </main>
  );
}
