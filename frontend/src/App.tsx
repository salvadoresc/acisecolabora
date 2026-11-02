import { useEffect, useState, type FormEvent } from "react";
import { Link, Navigate, Outlet, Route, Routes, useLocation, useNavigate, useOutletContext, useParams } from "react-router-dom";
import { api, type AccountType, type LoginResponse, type Member, type User, type UserSuggestion, type Workspace } from "./api";
import { DocumentEditor, DocumentList } from "./Documents";

function AuthPage({ mode, onLogin }: { mode: "login" | "register"; onLogin: (token: string) => void }) {
  const navigate = useNavigate();
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [accountType, setAccountType] = useState<AccountType>("collaborator");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [showPassword, setShowPassword] = useState(false);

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
        <label className="block" htmlFor="auth-password">Password</label>
        <div className="flex gap-2">
          <input id="auth-password" className="min-w-0 flex-1 rounded border p-2" type={showPassword ? "text" : "password"} minLength={mode === "register" ? 12 : undefined} autoComplete={mode === "register" ? "new-password" : "current-password"} required value={password} onChange={(event) => setPassword(event.target.value)} />
          <button type="button" className="rounded border px-3" aria-label={showPassword ? "Hide password" : "Show password"} aria-pressed={showPassword} onClick={() => setShowPassword((shown) => !shown)}>{showPassword ? "Hide" : "Show"}</button>
        </div>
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

function WorkspacePage({ token }: { token: string }) {
  const user = useOutletContext<User>();
  const [workspaces, setWorkspaces] = useState<Workspace[]>([]);
  const [name, setName] = useState("");
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(true);
  const [creating, setCreating] = useState(false);

  useEffect(() => {
    api<Workspace[]>("/workspaces", "GET", undefined, token)
      .then((spaces) => setWorkspaces(spaces))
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
      <h1 className="text-3xl font-semibold">Workspaces</h1>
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
  const [notice, setNotice] = useState("");
  const [suggestions, setSuggestions] = useState<UserSuggestion[]>([]);
  const [searching, setSearching] = useState(false);
  const [searchError, setSearchError] = useState("");
  const [showSuggestions, setShowSuggestions] = useState(true);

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

  useEffect(() => {
    const prefix = email.trim();
    if (!showSuggestions || prefix.length < 3) {
      setSuggestions([]);
      setSearchError("");
      setSearching(false);
      return;
    }
    let active = true;
    const timer = window.setTimeout(() => {
      setSearching(true);
      api<UserSuggestion[]>(`${path}/search?email=${encodeURIComponent(prefix)}`, "GET", undefined, token)
        .then((items) => { if (active) { setSuggestions(items); setSearchError(""); } })
        .catch((cause) => { if (active) setSearchError(cause instanceof Error ? cause.message : "Could not search users"); })
        .finally(() => { if (active) setSearching(false); });
    }, 250);
    return () => { active = false; window.clearTimeout(timer); };
  }, [email, path, showSuggestions, token]);

  async function add(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setBusy(true);
    setError("");
    setNotice("");
    try {
      const member = await api<Member>(path, "POST", { email }, token);
      setMembers((items) => [...items.filter((item) => item.user_id !== member.user_id), member]);
      setEmail("");
      setShowSuggestions(false);
      setNotice(`${member.email} added to this workspace.`);
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "Could not add member");
    } finally { setBusy(false); }
  }

  async function remove(member: Member) {
    if (!window.confirm(`Remove ${member.email} from this workspace? They will lose document access immediately.`)) return;
    setBusy(true);
    setError("");
    setNotice("");
    try {
      await api<void>(`${path}/${member.user_id}`, "DELETE", undefined, token);
      setMembers((items) => items.map((item) => item.user_id === member.user_id ? { ...item, status: "inactive" } : item));
      setNotice(`${member.email} removed from this workspace.`);
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "Could not remove member");
    } finally { setBusy(false); }
  }

  return <main className="mx-auto max-w-3xl p-6 sm:pt-12">
    <h1 className="mt-6 text-3xl font-semibold">Workspace members</h1>
    <p className="mt-2 text-slate-600">Search registered collaborators by email, or enter a complete email manually.</p>
    {error && <p role="alert" className="mt-4 text-red-700">{error}</p>}
    {notice && <p role="status" className="mt-4 text-green-700">{notice}</p>}
    {loading ? <p className="mt-6">Loading members…</p> : <>
      <form className="mt-6 flex flex-wrap gap-2" onSubmit={add}>
        <label className="sr-only" htmlFor="member-email">Collaborator email</label>
        <input id="member-email" className="min-w-0 flex-1 rounded border p-2" type="email" placeholder="Collaborator email" required value={email} onChange={(event) => { setEmail(event.target.value); setShowSuggestions(true); }} />
        <button className="rounded bg-slate-900 px-4 py-2 text-white disabled:opacity-50" disabled={busy}>{busy ? "Working…" : "Add member"}</button>
      </form>
      {searching && <p role="status" className="mt-2 text-sm">Searching…</p>}
      {searchError && <p role="alert" className="mt-2 text-sm text-red-700">{searchError}</p>}
      {showSuggestions && suggestions.length > 0 && <ul className="mt-2 rounded border" aria-label="Registered collaborator suggestions">{suggestions.map((suggestion) => <li key={suggestion.id}>
        <button type="button" className="w-full px-3 py-2 text-left hover:bg-slate-100 focus:bg-slate-100" onClick={() => { setEmail(suggestion.email); setShowSuggestions(false); }}>{suggestion.email}</button>
      </li>)}</ul>}
      <ul className="mt-6 space-y-3">{members.map((member) => <li className="flex flex-wrap items-center justify-between gap-2 rounded border p-3" key={member.user_id}>
        <span>{member.email} <span className="text-sm text-slate-600">({member.status})</span></span>
        {member.status === "active" && member.account_type === "collaborator" && <button className="text-red-700 underline disabled:opacity-50" disabled={busy} onClick={() => void remove(member)}>Remove</button>}
      </li>)}</ul>
    </>}
  </main>;
}

function AuthenticatedLayout({ token, onLogout }: { token: string; onLogout: () => void }) {
  const location = useLocation();
  const [user, setUser] = useState<User | null>(null);
  const [error, setError] = useState("");
  useEffect(() => {
    let active = true;
    api<User>("/auth/me", "GET", undefined, token)
      .then((account) => { if (active) setUser(account); })
      .catch((cause) => { if (active) setError(cause instanceof Error ? cause.message : "Could not load account"); });
    return () => { active = false; };
  }, [token]);

  const parts = location.pathname.split("/").filter(Boolean);
  const workspaceId = parts[2];
  const workspacePath = `/app/workspaces/${workspaceId}/documents`;
  const crumbs: { label: string; to?: string }[] = [{ label: "Workspaces", to: workspaceId ? "/app" : undefined }];
  if (workspaceId) {
    const isDocuments = parts[3] === "documents" && !parts[4];
    crumbs.push({ label: `Workspace ${workspaceId}`, to: isDocuments ? undefined : workspacePath });
    if (parts[3] === "users") crumbs.push({ label: "Members" });
    if (parts[4]) crumbs.push({ label: `Document ${parts[4]}` });
  }

  return <>
    <header className="border-b px-6 py-3">
      <div className="mx-auto flex max-w-3xl flex-wrap items-center justify-between gap-2">
        <Link className="text-xl font-semibold" to="/app">AciseColabora</Link>
        <div className="flex flex-wrap items-center gap-3 text-sm">
          {user && <span className="break-all text-slate-600">{user.email} · {user.account_type}</span>}
          <button type="button" className="underline" onClick={onLogout}>Sign out</button>
        </div>
      </div>
    </header>
    <nav className="mx-auto max-w-3xl px-6 pt-4" aria-label="Breadcrumb">
      <ol className="flex flex-wrap gap-2 text-sm">{crumbs.map((crumb, index) => <li key={index} className="flex gap-2">
        {index > 0 && <span aria-hidden="true">/</span>}
        {crumb.to ? <Link className="underline" to={crumb.to}>{crumb.label}</Link> : <span aria-current="page">{crumb.label}</span>}
      </li>)}</ol>
    </nav>
    {error && <p role="alert" className="mx-auto max-w-3xl px-6 pt-4 text-red-700">{error}</p>}
    {user ? <Outlet context={user} /> : !error && <p className="mx-auto max-w-3xl px-6 pt-4">Loading account…</p>}
  </>;
}

export default function App() {
  const [token, setToken] = useState<string | null>(null);
  return (
    <Routes>
      <Route path="/login" element={<AuthPage mode="login" onLogin={setToken} />} />
      <Route path="/register" element={<AuthPage mode="register" onLogin={setToken} />} />
      <Route path="/app" element={token ? <AuthenticatedLayout token={token} onLogout={() => setToken(null)} /> : <Navigate to="/login" replace />}>
        <Route index element={<WorkspacePage token={token ?? ""} />} />
        <Route path="workspaces/:workspaceId/documents" element={<DocumentList token={token ?? ""} />} />
        <Route path="workspaces/:workspaceId/users" element={<WorkspaceMembers token={token ?? ""} />} />
        <Route path="workspaces/:workspaceId/documents/:documentId" element={<DocumentEditor token={token ?? ""} />} />
      </Route>
      <Route path="*" element={<Navigate to={token ? "/app" : "/login"} replace />} />
    </Routes>
  );
}
