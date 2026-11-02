import { useEffect, useState, type FormEvent } from "react";
import { api, type Document, type DocumentVersion, type VersionDiff, type VersionSummary } from "./api";

export function VersionHistory({ path, token, document, onRestored }: {
  path: string;
  token: string;
  document: Document;
  onRestored: (updated: Document) => void;
}) {
  const [versions, setVersions] = useState<VersionSummary[]>([]);
  const [from, setFrom] = useState(0);
  const [to, setTo] = useState(0);
  const [preview, setPreview] = useState<DocumentVersion | null>(null);
  const [comparison, setComparison] = useState<VersionDiff | null>(null);
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState("");

  useEffect(() => {
    let active = true;
    setError("");
    setVersions([]);
    setLoading(true);
    api<VersionSummary[]>(`${path}/versions`, "GET", undefined, token)
      .then((items) => {
        if (!active) return;
        setVersions(items);
        setFrom(items[Math.max(0, items.length - 2)]?.version_number ?? 0);
        setTo(items[items.length - 1]?.version_number ?? 0);
        setComparison(null);
        setPreview(null);
      })
      .catch((cause) => { if (active) setError(cause instanceof Error ? cause.message : "Could not load history"); })
      .finally(() => { if (active) setLoading(false); });
    return () => { active = false; };
  }, [path, token, document.revision]);

  async function view(versionId: number) {
    setError("");
    setBusy(true);
    try {
      setPreview(await api<DocumentVersion>(`${path}/versions/${versionId}`, "GET", undefined, token));
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "Could not load version");
    } finally { setBusy(false); }
  }

  async function compare(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setError("");
    setBusy(true);
    try {
      setComparison(await api<VersionDiff>(`${path}/diff?from=${from}&to=${to}`, "GET", undefined, token));
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "Could not compare versions");
    } finally { setBusy(false); }
  }

  async function restore(version: VersionSummary) {
    if (!window.confirm(`Restore version ${version.version_number}? Unsaved editor changes will be discarded.`)) return;
    setError("");
    setNotice("");
    setBusy(true);
    try {
      const updated = await api<Document>(`${path}/restore/${version.id}`, "POST", { expected_revision: document.revision }, token);
      onRestored(updated);
      setNotice(`Version ${version.version_number} restored as a new version.`);
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "Could not restore version");
    } finally { setBusy(false); }
  }

  const canRestore = document.role === "edit" || document.role === "admin";
  return (
    <section className="mt-10 border-t pt-6" aria-labelledby="history-heading">
      <h2 id="history-heading" className="text-xl font-semibold">Version history</h2>
      {error && <p role="alert" className="mt-4 text-red-700">{error}</p>}
      {notice && <p role="status" className="mt-4 text-green-700">{notice}</p>}
      {loading && <p className="mt-4">Loading history…</p>}
      <ul className="mt-4 space-y-3">{versions.map((version) => (
        <li className="flex flex-wrap items-center gap-3 rounded border p-3" key={version.id}>
          <span className="font-medium">Version {version.version_number}</span>
          <span className="text-sm text-slate-600">by user {version.author_id} · {new Date(version.created_at).toLocaleString()}</span>
          {version.source_version_id && <span className="text-sm text-slate-600">restored from version {versions.find((item) => item.id === version.source_version_id)?.version_number}</span>}
          <button className="underline disabled:opacity-50" disabled={busy} type="button" onClick={() => void view(version.id)}>View</button>
          {canRestore && <button className="underline disabled:opacity-50" disabled={busy} type="button" onClick={() => void restore(version)}>Restore</button>}
        </li>
      ))}</ul>
      {preview && <div className="mt-5"><h3 className="font-medium">Version {preview.version_number} content</h3><pre className="mt-2 overflow-x-auto whitespace-pre-wrap rounded bg-slate-100 p-3">{preview.content}</pre></div>}
      {versions.length > 1 && (
        <form className="mt-6 flex flex-wrap items-end gap-3" onSubmit={compare}>
          <label>From
            <select className="ml-2 rounded border p-2" value={from} onChange={(event) => setFrom(Number(event.target.value))}>{versions.map((version) => <option key={version.id} value={version.version_number}>{version.version_number}</option>)}</select>
          </label>
          <label>To
            <select className="ml-2 rounded border p-2" value={to} onChange={(event) => setTo(Number(event.target.value))}>{versions.map((version) => <option key={version.id} value={version.version_number}>{version.version_number}</option>)}</select>
          </label>
          <button className="rounded bg-slate-900 px-4 py-2 text-white disabled:opacity-50" disabled={busy}>Compare</button>
        </form>
      )}
      {comparison && <div className="mt-5"><h3 className="font-medium">Changes: {comparison.from_version} → {comparison.to_version}</h3><p className="mt-1 text-sm text-slate-600">Lines beginning with − were removed; lines beginning with + were added. @@ marks the line range.</p><pre className="mt-2 overflow-x-auto whitespace-pre-wrap rounded bg-slate-100 p-3">{comparison.diff || "No text changes."}</pre></div>}
    </section>
  );
}
