import { useEffect, useState, type FormEvent } from "react";
import { Link, useLocation, useNavigate, useOutletContext, useParams } from "react-router-dom";
import { api, ApiError, type Document, type Workspace } from "./api";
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
      setDocument(item);
      setTitle(item.title);
      setContent(item.content);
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

  async function save(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!document) return;
    setSaving(true);
    setError("");
    setNotice("");
    try {
      const updated = await api<Document>(path, "PATCH", { title, content, expected_revision: document.revision }, token);
      setDocument(updated);
      setTitle(updated.title);
      setContent(updated.content);
      setNotice("Document saved.");
      if (workspaceId && updated.title !== document.title) void refreshDocuments(Number(workspaceId));
    } catch (cause) {
      const message = cause instanceof Error ? cause.message : "Could not save document";
      setError(message.includes("reload before saving") ? `${message}. Your unsaved text is still here.` : message);
    } finally {
      setSaving(false);
    }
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
        <form className="mt-6 space-y-4" onSubmit={save}>
          <label className="block">Title
            <input className="mt-1 w-full rounded border p-2" maxLength={120} required readOnly={!canEdit} value={title} onChange={(event) => setTitle(event.target.value)} />
          </label>
          <label className="block">Content
            <textarea className="mt-1 min-h-80 w-full rounded border p-2 font-mono" readOnly={!canEdit} value={content} onChange={(event) => setContent(event.target.value)} />
          </label>
          <p className="text-sm text-slate-600">{document.role} access · revision {document.revision}</p>
          <div className="flex flex-wrap gap-4">
            {canEdit && <button className="rounded bg-slate-900 px-4 py-2 text-white disabled:opacity-50" disabled={saving}>{saving ? "Saving…" : "Save"}</button>}
            <button className="underline" type="button" onClick={() => { if ((title !== document.title || content !== document.content) && !window.confirm("Discard unsaved changes and reload?")) return; void loadDocument(); }}>Reload</button>
            {document.role === "admin" && <button className="text-red-700 underline disabled:opacity-50" type="button" disabled={deleting} onClick={() => void remove()}>{deleting ? "Deleting…" : "Delete"}</button>}
          </div>
        </form>
        <VersionHistory path={path} token={token} document={document} onRestored={(updated) => {
          setDocument(updated);
          setTitle(updated.title);
          setContent(updated.content);
        }} />
        {document.role === "admin" && <DocumentSharing path={path} token={token} onChanged={async () => {
          try {
            const updated = await api<Document>(path, "GET", undefined, token);
            setDocument(updated);
          } catch {
            navigate(`/app/workspaces/${workspaceId}/documents`);
          }
        }} />}
      </>}
    </main>
  );
}
