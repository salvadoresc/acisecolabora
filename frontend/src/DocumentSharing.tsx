import { useEffect, useState, type FormEvent } from "react";
import { api, type DocumentPermission, type DocumentRole } from "./api";

export function DocumentSharing({ path, token, onChanged }: { path: string; token: string; onChanged: () => Promise<void> }) {
  const [grants, setGrants] = useState<DocumentPermission[]>([]);
  const [draftRoles, setDraftRoles] = useState<Record<number, DocumentRole>>({});
  const [email, setEmail] = useState("");
  const [role, setRole] = useState<DocumentRole>("read");
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");

  useEffect(() => {
    let active = true;
    setLoading(true);
    api<DocumentPermission[]>(`${path}/permissions`, "GET", undefined, token)
      .then((items) => { if (active) { setGrants(items); setDraftRoles(Object.fromEntries(items.map((item) => [item.user_id, item.role]))); } })
      .catch((cause) => { if (active) setError(cause instanceof Error ? cause.message : "Could not load permissions"); })
      .finally(() => { if (active) setLoading(false); });
    return () => { active = false; };
  }, [path, token]);

  async function grant(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setBusy(true);
    setError("");
    setNotice("");
    try {
      const result = await api<DocumentPermission>(`${path}/permissions/by-email`, "PUT", { email, role }, token);
      setGrants((items) => [...items.filter((item) => item.user_id !== result.user_id), result]);
      setDraftRoles((roles) => ({ ...roles, [result.user_id]: result.role }));
      setEmail("");
      setNotice(`${result.role} access saved for ${result.email}.`);
      await onChanged();
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "Could not save permission");
    } finally { setBusy(false); }
  }

  async function change(grant: DocumentPermission) {
    const nextRole = draftRoles[grant.user_id];
    if (!nextRole || nextRole === grant.role) return;
    setBusy(true);
    setError("");
    setNotice("");
    try {
      const updated = await api<DocumentPermission>(`${path}/permissions/${grant.user_id}`, "PUT", { role: nextRole }, token);
      setGrants((items) => items.map((item) => item.user_id === updated.user_id ? updated : item));
      setNotice(`${updated.email} now has ${updated.role} access.`);
      await onChanged();
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "Could not change permission");
    } finally { setBusy(false); }
  }

  async function revoke(grant: DocumentPermission) {
    if (!window.confirm(`Remove ${grant.email}'s access to this document?`)) return;
    setBusy(true);
    setError("");
    setNotice("");
    try {
      await api<void>(`${path}/permissions/${grant.user_id}`, "DELETE", undefined, token);
      setGrants((items) => items.filter((item) => item.user_id !== grant.user_id));
      setNotice(`Access removed for ${grant.email}.`);
      await onChanged();
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "Could not remove permission");
    } finally { setBusy(false); }
  }

  return <section className="mt-10 border-t pt-6" aria-labelledby="sharing-heading">
    <h2 id="sharing-heading" className="text-xl font-semibold">Share document</h2>
    <p className="mt-2 text-sm text-slate-600">The collaborator must already be an active member of this workspace.</p>
    {error && <p role="alert" className="mt-4 text-red-700">{error}</p>}
    {notice && <p role="status" className="mt-4 text-green-700">{notice}</p>}
    <form className="mt-4 flex flex-wrap items-end gap-2" onSubmit={grant}>
      <label className="min-w-48 flex-1">Collaborator email
        <input className="mt-1 w-full rounded border p-2" type="email" required value={email} onChange={(event) => setEmail(event.target.value)} />
      </label>
      <label>Access
        <select className="mt-1 block rounded border p-2" value={role} onChange={(event) => setRole(event.target.value as DocumentRole)}>
          <option value="read">Read</option><option value="edit">Edit</option><option value="admin">Admin</option>
        </select>
      </label>
      <button className="rounded bg-slate-900 px-4 py-2 text-white disabled:opacity-50" disabled={busy}>{busy ? "Saving…" : "Save access"}</button>
    </form>
    {loading ? <p className="mt-4">Loading permissions…</p> : <ul className="mt-4 space-y-2">{grants.map((grant) => <li className="flex flex-wrap items-center justify-between gap-2 rounded border p-3" key={grant.user_id}>
      <span className="break-all">{grant.email} <span className="text-sm text-slate-600">(current: {grant.role})</span></span>
      <div className="flex flex-wrap items-center gap-2">
        <label className="sr-only" htmlFor={`role-${grant.user_id}`}>New access for {grant.email}</label>
        <select id={`role-${grant.user_id}`} className="rounded border p-2" value={draftRoles[grant.user_id] ?? grant.role} disabled={busy} onChange={(event) => setDraftRoles((roles) => ({ ...roles, [grant.user_id]: event.target.value as DocumentRole }))}>
          <option value="read">Read</option><option value="edit">Edit</option><option value="admin">Admin</option>
        </select>
        <button className="underline disabled:opacity-50" disabled={busy || (draftRoles[grant.user_id] ?? grant.role) === grant.role} onClick={() => void change(grant)}>Save change</button>
        <button className="text-red-700 underline disabled:opacity-50" disabled={busy} onClick={() => void revoke(grant)}>Remove access</button>
      </div>
    </li>)}</ul>}
  </section>;
}
