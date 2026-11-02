import { useEffect, useState, type FormEvent } from "react";
import { Link, Navigate, Route, Routes, useNavigate, useParams } from "react-router-dom";
import { api, type AccountType, type LoginResponse, type Member, type User, type Workspace } from "./api";
import { DocumentEditor, DocumentList } from "./Documents";

function AuthPage({ mode, onLogin }: { mode: "login" | "register"; onLogin: (token: string) => void }) {
  const navigate = useNavigate();
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [accountType, setAccountType] = useState<AccountType>("collaborator");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setError("");
    setBusy(true);
    try {
      if (mode === "register") {
        await api<User>("/auth/register", "POST", { email, password, account_type: accountType });
      }
      const result = await api<LoginResponse>("/auth/login", "POST", { email, password });
      onLogin(result.access_token);
      navigate("/app");
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "Request failed");
    } finally {
      setBusy(false);
    }
  }

  return (
    <main className="mx-auto max-w-md p-6 sm:pt-16">
      <h1 className="text-3xl font-semibold">AciseColabora</h1>
      <h2 className="mt-8 text-xl font-medium">{mode === "register" ? "Create account" : "Sign in"}</h2>
      <form className="mt-5 space-y-4" onSubmit={submit}>
        <label className="block">Email
          <input className="mt-1 w-full rounded border p-2" type="email" autoComplete="email" required value={email} onChange={(event) => setEmail(event.target.value)} />
        </label>
        <label className="block">Password
          <input className="mt-1 w-full rounded border p-2" type="password" minLength={mode === "register" ? 12 : undefined} autoComplete={mode === "register" ? "new-password" : "current-password"} required value={password} onChange={(event) => setPassword(event.target.value)} />
        </label>
        {mode === "register" && (
          <label className="block">Account type
            <select className="mt-1 w-full rounded border p-2" value={accountType} onChange={(event) => setAccountType(event.target.value as AccountType)}>
              <option value="collaborator">Collaborator</option>
              <option value="manager">Manager</option>
            </select>
          </label>
        )}
        {error && <p role="alert" className="text-red-700">{error}</p>}
        <button className="rounded bg-slate-900 px-4 py-2 text-white disabled:opacity-50" disabled={busy}>{busy ? "Please wait…" : mode === "register" ? "Create account" : "Sign in"}</button>
      </form>
      <p className="mt-6">{mode === "register" ? <Link className="underline" to="/login">Already registered? Sign in</Link> : <Link className="underline" to="/register">Create an account</Link>}</p>
    </main>
  );
}

function WorkspacePage({ token, onLogout }: { token: string; onLogout: () => void }) {
  const [user, setUser] = useState<User | null>(null);
  const [workspaces, setWorkspaces] = useState<Workspace[]>([]);
  const [name, setName] = useState("");
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(true);
  const [creating, setCreating] = useState(false);

  useEffect(() => {
    Promise.all([api<User>("/auth/me", "GET", undefined, token), api<Workspace[]>("/workspaces", "GET", undefined, token)])
      .then(([account, spaces]) => { setUser(account); setWorkspaces(spaces); })
      .catch((cause) => setError(cause instanceof Error ? cause.message : "Could not load workspaces"))
      .finally(() => setLoading(false));
  }, [token]);

  async function createWorkspace(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setError("");
    setCreating(true);
    try {
      const workspace = await api<Workspace>("/workspaces", "POST", { name }, token);
      setWorkspaces((current) => [...current, workspace]);
      setName("");
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "Could not create workspace");
    } finally {
      setCreating(false);
    }
  }

  return (
    <main className="mx-auto max-w-3xl p-6 sm:pt-12">
      <div className="flex items-center justify-between gap-4">
        <h1 className="text-3xl font-semibold">Workspaces</h1>
        <button className="underline" onClick={onLogout}>Sign out</button>
      </div>
      {user && <p className="mt-2 text-slate-600">{user.email} · {user.account_type}</p>}
      {loading && <p className="mt-6">Loading…</p>}
      {error && <p role="alert" className="mt-6 text-red-700">{error}</p>}
      {!loading && user?.account_type === "manager" && (
        <form className="mt-8 flex gap-2" onSubmit={createWorkspace}>
          <label className="sr-only" htmlFor="workspace-name">Workspace name</label>
          <input id="workspace-name" className="min-w-0 flex-1 rounded border p-2" placeholder="Workspace name" maxLength={120} required value={name} onChange={(event) => setName(event.target.value)} />
          <button className="rounded bg-slate-900 px-4 py-2 text-white disabled:opacity-50" disabled={creating}>{creating ? "Creating…" : "Create"}</button>
        </form>
      )}
      {!loading && <ul className="mt-8 space-y-3">{workspaces.map((workspace) => <li className="rounded border p-4" key={workspace.id}><Link className="font-semibold underline" to={`/app/workspaces/${workspace.id}/documents`}>{workspace.name}</Link><span className="ml-3 text-sm text-slate-600">{workspace.role}</span>{workspace.role === "manager" && <Link className="ml-3 underline" to={`/app/workspaces/${workspace.id}/users`}>Manage members</Link>}</li>)}</ul>}
      {!loading && workspaces.length === 0 && <p className="mt-6 text-slate-600">No workspaces yet.</p>}
    </main>
  );
}

function WorkspaceMembers({ token }: { token: string }) {
  const { workspaceId } = useParams();
  const path = `/workspaces/${workspaceId}/users`;
  const [members, setMembers] = useState<Member[]>([]);
  const [email, setEmail] = useState("");
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  useEffect(() => {
    let active = true;
    setLoading(true);
    setError("");
    api<Member[]>(path, "GET", undefined, token)
      .then((items) => { if (active) setMembers(items); })
      .catch((cause) => { if (active) setError(cause instanceof Error ? cause.message : "Could not load members"); })
      .finally(() => { if (active) setLoading(false); });
    return () => { active = false; };
  }, [path, token]);

  async function add(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setBusy(true);
    setError("");
    try {
      const member = await api<Member>(path, "POST", { email }, token);
      setMembers((items) => [...items.filter((item) => item.user_id !== member.user_id), member]);
      setEmail("");
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "Could not add member");
    } finally { setBusy(false); }
  }

  async function remove(member: Member) {
    if (!window.confirm(`Remove ${member.email} from this workspace? They will lose document access immediately.`)) return;
    setBusy(true);
    setError("");
    try {
      await api<void>(`${path}/${member.user_id}`, "DELETE", undefined, token);
      setMembers((items) => items.map((item) => item.user_id === member.user_id ? { ...item, status: "inactive" } : item));
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "Could not remove member");
    } finally { setBusy(false); }
  }

  return <main className="mx-auto max-w-3xl p-6 sm:pt-12">
    <Link className="underline" to={`/app/workspaces/${workspaceId}/documents`}>← Documents</Link>
    <h1 className="mt-6 text-3xl font-semibold">Workspace members</h1>
    <p className="mt-2 text-slate-600">Collaborators register their own account first. Add them by email.</p>
    {error && <p role="alert" className="mt-4 text-red-700">{error}</p>}
    {loading ? <p className="mt-6">Loading members…</p> : <>
      <form className="mt-6 flex flex-wrap gap-2" onSubmit={add}>
        <label className="sr-only" htmlFor="member-email">Collaborator email</label>
        <input id="member-email" className="min-w-0 flex-1 rounded border p-2" type="email" placeholder="Collaborator email" required value={email} onChange={(event) => setEmail(event.target.value)} />
        <button className="rounded bg-slate-900 px-4 py-2 text-white disabled:opacity-50" disabled={busy}>{busy ? "Working…" : "Add member"}</button>
      </form>
      <ul className="mt-6 space-y-3">{members.map((member) => <li className="flex flex-wrap items-center justify-between gap-2 rounded border p-3" key={member.user_id}>
        <span>{member.email} <span className="text-sm text-slate-600">({member.status})</span></span>
        {member.status === "active" && member.account_type === "collaborator" && <button className="text-red-700 underline disabled:opacity-50" disabled={busy} onClick={() => void remove(member)}>Remove</button>}
      </li>)}</ul>
    </>}
  </main>;
}

export default function App() {
  const [token, setToken] = useState<string | null>(null);
  return (
    <Routes>
      <Route path="/login" element={<AuthPage mode="login" onLogin={setToken} />} />
      <Route path="/register" element={<AuthPage mode="register" onLogin={setToken} />} />
      <Route path="/app" element={token ? <WorkspacePage token={token} onLogout={() => setToken(null)} /> : <Navigate to="/login" replace />} />
      <Route path="/app/workspaces/:workspaceId/documents" element={token ? <DocumentList token={token} /> : <Navigate to="/login" replace />} />
      <Route path="/app/workspaces/:workspaceId/users" element={token ? <WorkspaceMembers token={token} /> : <Navigate to="/login" replace />} />
      <Route path="/app/workspaces/:workspaceId/documents/:documentId" element={token ? <DocumentEditor token={token} /> : <Navigate to="/login" replace />} />
      <Route path="*" element={<Navigate to={token ? "/app" : "/login"} replace />} />
    </Routes>
  );
}
