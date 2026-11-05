import { useEffect, useRef, useState, type FormEvent } from "react";
import { Link, Navigate, Outlet, Route, Routes, useLocation, useNavigate, useOutletContext, useParams } from "react-router-dom";
import { api, SESSION_INVALID_EVENT, type AccountType, type Document, type Inbox, type InboxNotification, type LoginResponse, type Member, type User, type UserSuggestion, type Workspace, type WorkspaceInvitation } from "./api";
import { DocumentEditor, DocumentList } from "./Documents";
import { readToken, writeToken } from "./session";

export type ShellContext = {
  user: User;
  workspaces: Workspace[];
  workspacesLoading: boolean;
  workspacesError: string;
  addWorkspace: (workspace: Workspace) => void;
  refreshWorkspaces: () => Promise<void>;
  refreshNotificationCount: () => Promise<void>;
  refreshDocuments: (workspaceId: number) => Promise<void>;
};

function SiteFooter() {
  return <footer className="site-footer">
    <p>© 2026 Emigdio Salvador Corado — Senior WordPress / PHP / Python Engineer · El Salvador, UTC−6.</p>
    <nav aria-label="Footer links">
      <a href="https://salvadoresc.com/" target="_blank" rel="noopener noreferrer">Portfolio</a>
      <a href="https://www.linkedin.com/in/salvadoresc/" target="_blank" rel="noopener noreferrer">LinkedIn</a>
    </nav>
  </footer>;
}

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

  return <div className="auth-shell">
    <main className="auth-page mx-auto max-w-md p-6 sm:pt-16">
      <h1 className="text-3xl font-semibold">AciseColabora<span className="brand-dot">.</span></h1>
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
        {mode === "register" && <>
          <label className="block">Account type
            <select className="mt-1 w-full rounded border p-2" aria-describedby="account-type-help" value={accountType} onChange={(event) => setAccountType(event.target.value as AccountType)}>
              <option value="collaborator">Collaborator</option>
              <option value="manager">Manager</option>
            </select>
          </label>
          <p id="account-type-help" className="text-sm text-slate-600">This registration profile does not limit your workspaces. Any account can own a workspace and collaborate in others; access is set separately in each workspace.</p>
        </>}
        {error && <p role="alert" className="text-red-700">{error}</p>}
        <button className="rounded bg-slate-900 px-4 py-2 text-white disabled:opacity-50" disabled={busy}>{busy ? "Please wait…" : mode === "register" ? "Create account" : "Sign in"}</button>
      </form>
      <p className="mt-6">{mode === "register" ? <Link className="underline" to="/login">Already registered? Sign in</Link> : <Link className="underline" to="/register">Create an account</Link>}</p>
    </main>
    <SiteFooter />
  </div>;
}

function ChangePasswordPage({ token }: { token: string }) {
  const [currentPassword, setCurrentPassword] = useState("");
  const [newPassword, setNewPassword] = useState("");
  const [confirmation, setConfirmation] = useState("");
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [busy, setBusy] = useState(false);

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setError("");
    setNotice("");
    if (newPassword !== confirmation) {
      setError("New password and confirmation do not match.");
      return;
    }
    setBusy(true);
    try {
      await api<void>("/auth/change-password", "POST", { current_password: currentPassword, new_password: newPassword }, token);
      setCurrentPassword("");
      setNewPassword("");
      setConfirmation("");
      setNotice("Password changed. Use the new password for your next sign in.");
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "Could not change password");
    } finally { setBusy(false); }
  }

  return <main className="page-content mx-auto max-w-md p-6 sm:pt-12">
    <h1 className="text-3xl font-semibold">Change password</h1>
    {error && <p role="alert" className="mt-4 text-red-700">{error}</p>}
    {notice && <p role="status" className="mt-4 text-green-700">{notice}</p>}
    <form className="mt-6 space-y-4" onSubmit={submit}>
      <label className="block">Current password<input className="mt-1 w-full rounded border p-2" type="password" autoComplete="current-password" required value={currentPassword} onChange={(event) => setCurrentPassword(event.target.value)} /></label>
      <label className="block">New password<input className="mt-1 w-full rounded border p-2" type="password" autoComplete="new-password" minLength={12} maxLength={128} required value={newPassword} onChange={(event) => setNewPassword(event.target.value)} /></label>
      <label className="block">Confirm new password<input className="mt-1 w-full rounded border p-2" type="password" autoComplete="new-password" minLength={12} maxLength={128} required value={confirmation} onChange={(event) => setConfirmation(event.target.value)} /></label>
      <button className="rounded bg-slate-900 px-4 py-2 text-white disabled:opacity-50" disabled={busy}>{busy ? "Saving…" : "Change password"}</button>
    </form>
  </main>;
}

function WorkspacePage({ token }: { token: string }) {
  const { workspaces, workspacesLoading: loading, workspacesError, addWorkspace } = useOutletContext<ShellContext>();
  const [name, setName] = useState("");
  const [error, setError] = useState("");
  const [creating, setCreating] = useState(false);

  async function createWorkspace(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setError("");
    setCreating(true);
    try {
      const workspace = await api<Workspace>("/workspaces", "POST", { name }, token);
      addWorkspace(workspace);
      setName("");
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "Could not create workspace");
    } finally {
      setCreating(false);
    }
  }

  return (
    <main className="page-content mx-auto max-w-3xl p-6 sm:pt-12">
      <h1 className="text-3xl font-semibold">Workspaces</h1>
      <p className="page-intro">Spaces you own or collaborate in.</p>
      {loading && <p className="mt-6">Loading…</p>}
      {workspacesError && <p role="alert" className="mt-6 text-red-700">{workspacesError}</p>}
      {error && <p role="alert" className="mt-6 text-red-700">{error}</p>}
      {!loading && (
        <form className="mt-8 flex gap-2" onSubmit={createWorkspace}>
          <label className="sr-only" htmlFor="workspace-name">Workspace name</label>
          <input id="workspace-name" className="min-w-0 flex-1 rounded border p-2" placeholder="Workspace name" maxLength={120} required value={name} onChange={(event) => setName(event.target.value)} />
          <button className="rounded bg-slate-900 px-4 py-2 text-white disabled:opacity-50" disabled={creating}>{creating ? "Creating…" : "Create"}</button>
        </form>
      )}
      {!loading && <ul className="workspace-list mt-8 space-y-3">{workspaces.map((workspace) => <li className="rounded border p-4" key={workspace.id}><Link className="font-semibold underline" to={`/app/workspaces/${workspace.id}/documents`}>{workspace.name}</Link><span className="ml-3 text-sm text-slate-600">Your role: {workspace.role}</span>{workspace.role === "manager" && <Link className="ml-3 underline" to={`/app/workspaces/${workspace.id}/users`}>Manage members</Link>}</li>)}</ul>}
      {!loading && workspaces.length === 0 && <p className="mt-6 text-slate-600">No workspaces yet.</p>}
    </main>
  );
}

function WorkspaceMembers({ token }: { token: string }) {
  const { workspaceId } = useParams();
  const { workspaces, workspacesLoading } = useOutletContext<ShellContext>();
  const workspace = workspaces.find((item) => item.id === Number(workspaceId));
  const canManage = workspace?.role === "manager";
  const path = `/workspaces/${workspaceId}/users`;
  const invitationsPath = `/workspaces/${workspaceId}/invitations`;
  const [members, setMembers] = useState<Member[]>([]);
  const [invitations, setInvitations] = useState<WorkspaceInvitation[]>([]);
  const [email, setEmail] = useState("");
  const [newEmail, setNewEmail] = useState("");
  const [initialPassword, setInitialPassword] = useState("");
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
    Promise.all([
      api<Member[]>(path, "GET", undefined, token),
      api<WorkspaceInvitation[]>(invitationsPath, "GET", undefined, token),
    ])
      .then(([items, sent]) => { if (active) { setMembers(items); setInvitations(sent); } })
      .catch((cause) => { if (active) setError(cause instanceof Error ? cause.message : "Could not load members"); })
      .finally(() => { if (active) setLoading(false); });
    return () => { active = false; };
  }, [path, invitationsPath, token]);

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

  async function invite(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setBusy(true);
    setError("");
    setNotice("");
    try {
      const invitation = await api<WorkspaceInvitation>(invitationsPath, "POST", { email }, token);
      setInvitations((items) => [invitation, ...items]);
      setEmail("");
      setShowSuggestions(false);
      setNotice(`Invitation sent to ${invitation.invitee_email}. Access begins only after acceptance.`);
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "Could not send invitation");
    } finally { setBusy(false); }
  }

  async function createCollaborator(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setBusy(true);
    setError("");
    setNotice("");
    try {
      const member = await api<Member>(`${path}/create`, "POST", { email: newEmail, password: initialPassword }, token);
      setMembers((items) => [...items, member].sort((a, b) => a.email.localeCompare(b.email)));
      setNewEmail("");
      setInitialPassword("");
      setNotice(`${member.email} can now access this workspace. Share the initial password through a private channel.`);
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "Could not create member account");
    } finally { setBusy(false); }
  }

  async function cancelInvitation(invitation: WorkspaceInvitation) {
    if (!window.confirm(`Cancel the invitation for ${invitation.invitee_email}?`)) return;
    setBusy(true);
    setError("");
    setNotice("");
    try {
      const updated = await api<WorkspaceInvitation>(`${invitationsPath}/${invitation.id}/cancel`, "POST", undefined, token);
      setInvitations((items) => items.map((item) => item.id === updated.id ? updated : item));
      setNotice(`Invitation to ${invitation.invitee_email} cancelled.`);
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "Could not cancel invitation");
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

  return <main className="page-content mx-auto max-w-3xl p-6 sm:pt-12">
    <h1 className="mt-6 text-3xl font-semibold">Workspace members</h1>
    <p className="mt-2 text-slate-600">Invite any registered user by email. Membership begins only after they accept in Inbox; document access is granted separately.</p>
    {error && <p role="alert" className="mt-4 text-red-700">{error}</p>}
    {notice && <p role="status" className="mt-4 text-green-700">{notice}</p>}
    {workspacesLoading ? <p className="mt-6">Loading workspace access…</p> : !canManage ? <p className="mt-6">Only this workspace's owner can manage members and invitations.</p> : loading ? <p className="mt-6">Loading members…</p> : <>
      <form className="mt-6 flex flex-wrap items-start gap-2" onSubmit={invite}>
        <div className="w-full min-w-0 sm:w-auto sm:flex-1">
          <label className="sr-only" htmlFor="member-email">Registered user email</label>
          <input id="member-email" className="w-full rounded border p-2" type="email" placeholder="Registered user email" required value={email} onChange={(event) => { setEmail(event.target.value); setShowSuggestions(true); }} />
          {searching && <p role="status" className="mt-2 text-sm">Searching…</p>}
          {searchError && <p role="alert" className="mt-2 text-sm text-red-700">{searchError}</p>}
          {showSuggestions && suggestions.length > 0 && <ul className="mt-2 rounded border" aria-label="Registered user suggestions">{suggestions.map((suggestion) => <li key={suggestion.id}>
            <button type="button" className="w-full break-all px-3 py-2 text-left hover:bg-slate-100 focus:bg-slate-100" onClick={() => { setEmail(suggestion.email); setShowSuggestions(false); }}>{suggestion.email}</button>
          </li>)}</ul>}
        </div>
        <button className="rounded bg-slate-900 px-4 py-2 text-white disabled:opacity-50" disabled={busy}>{busy ? "Working…" : "Send invitation"}</button>
      </form>
      {canManage && <section className="mt-8" aria-labelledby="create-collaborator-heading">
        <h2 id="create-collaborator-heading" className="text-lg font-semibold">Create member account</h2>
        <p className="mt-2 text-sm text-slate-600">The new account joins this workspace immediately and can later own its own workspaces. Share the initial password through a private channel.</p>
        <form className="mt-4 space-y-3" onSubmit={createCollaborator}>
          <label className="block">New member email
            <input className="mt-1 w-full rounded border p-2" type="email" autoComplete="off" required value={newEmail} onChange={(event) => setNewEmail(event.target.value)} />
          </label>
          <label className="block">Initial password
            <input className="mt-1 w-full rounded border p-2" type="password" autoComplete="new-password" minLength={12} maxLength={128} required value={initialPassword} onChange={(event) => setInitialPassword(event.target.value)} />
          </label>
          <button className="rounded bg-slate-900 px-4 py-2 text-white disabled:opacity-50" disabled={busy}>{busy ? "Working…" : "Create member"}</button>
        </form>
      </section>}
      <ul className="mt-6 space-y-3">{members.map((member) => <li className="flex flex-wrap items-center justify-between gap-2 rounded border p-3" key={member.user_id}>
        <span>{member.email} <span className="text-sm text-slate-600">({member.user_id === workspace?.owner_id ? "owner" : member.status})</span></span>
        {canManage && member.status === "active" && member.user_id !== workspace?.owner_id && <button className="text-red-700 underline disabled:opacity-50" disabled={busy} onClick={() => void remove(member)}>Remove</button>}
      </li>)}</ul>
      <h2 className="mt-8 text-lg font-semibold">Invitations</h2>
      {invitations.length === 0 ? <p className="mt-2 text-slate-600">No invitations sent yet.</p> : <ul className="mt-3 space-y-2">{invitations.map((invitation) => <li className="flex flex-wrap items-center justify-between gap-2 rounded border p-3" key={invitation.id}>
        <span>{invitation.invitee_email} <span className="text-sm text-slate-600">({invitation.status})</span></span>
        {invitation.status === "pending" && <button type="button" className="text-red-700 underline disabled:opacity-50" disabled={busy} onClick={() => void cancelInvitation(invitation)}>Cancel</button>}
      </li>)}</ul>}
    </>}
  </main>;
}

function NavIcon({ kind }: { kind: "inbox" | "workspaces" | "document" }) {
  return <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.7" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
    {kind === "inbox" && <><path d="M4 4h16l2 11v5H2v-5L4 4Z" /><path d="M2 15h6l2 3h4l2-3h6" /></>}
    {kind === "workspaces" && <><rect x="3" y="3" width="8" height="8" rx="1.5" /><rect x="13" y="3" width="8" height="8" rx="1.5" /><rect x="3" y="13" width="8" height="8" rx="1.5" /><rect x="13" y="13" width="8" height="8" rx="1.5" /></>}
    {kind === "document" && <><path d="M6 2h9l4 4v16H6a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2Z" /><path d="M14 2v5h5M8 12h8M8 16h8" /></>}
  </svg>;
}

const notificationLabels: Record<string, string> = {
  "invitation.received": "You were invited to join",
  "invitation.accepted": "Your invitation was accepted for",
  "invitation.declined": "Your invitation was declined for",
  "invitation.cancelled": "An invitation was cancelled for",
};

function InboxPage({ token }: { token: string }) {
  const { refreshWorkspaces, refreshNotificationCount } = useOutletContext<ShellContext>();
  const [inbox, setInbox] = useState<Inbox | null>(null);
  const [loading, setLoading] = useState(true);
  const [busyId, setBusyId] = useState<number | null>(null);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");

  useEffect(() => {
    let active = true;
    api<Inbox>("/inbox", "GET", undefined, token)
      .then((data) => { if (active) setInbox(data); })
      .catch((cause) => { if (active) setError(cause instanceof Error ? cause.message : "Could not load Inbox"); })
      .finally(() => { if (active) setLoading(false); });
    return () => { active = false; };
  }, [token]);

  async function answer(invitation: WorkspaceInvitation, decision: "accept" | "decline") {
    setBusyId(invitation.id);
    setError("");
    setNotice("");
    try {
      const updated = await api<WorkspaceInvitation>(`/inbox/invitations/${invitation.id}/${decision}`, "POST", undefined, token);
      setInbox((current) => current && { ...current, invitations: current.invitations.map((item) => item.id === updated.id ? updated : item) });
      setNotice(decision === "accept" ? `You joined ${invitation.workspace_name}.` : `Invitation to ${invitation.workspace_name} declined.`);
      if (decision === "accept") void refreshWorkspaces();
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "Could not respond to invitation");
    } finally { setBusyId(null); }
  }

  async function markRead(notification: InboxNotification) {
    setBusyId(notification.id);
    setError("");
    try {
      const updated = await api<InboxNotification>(`/inbox/notifications/${notification.id}/read`, "POST", undefined, token);
      setInbox((current) => current && { ...current, notifications: current.notifications.map((item) => item.id === updated.id ? updated : item) });
      void refreshNotificationCount();
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "Could not mark notification as read");
    } finally { setBusyId(null); }
  }

  return <main className="page-content mx-auto max-w-3xl p-6 sm:pt-12">
    <h1 className="text-3xl font-semibold">Inbox</h1>
    <p className="page-intro">Workspace invitations and activity that needs your attention.</p>
    {loading && <p role="status" className="mt-6">Loading Inbox…</p>}
    {error && <p role="alert" className="mt-4 text-red-700">{error}</p>}
    {notice && <p role="status" className="mt-4 text-green-700">{notice}</p>}
    {inbox && <>
      <section className="mt-8" aria-labelledby="invitations-heading">
        <h2 id="invitations-heading" className="text-lg font-semibold">Invitations</h2>
        {inbox.invitations.length === 0 ? <p className="mt-3 text-slate-600">No invitations yet.</p> : <ul className="mt-3 space-y-2">{inbox.invitations.map((invitation) => <li className="rounded border p-4" key={invitation.id}>
          <div className="flex flex-wrap items-center justify-between gap-3"><span><strong>{invitation.workspace_name}</strong> <span className="text-sm text-slate-600">({invitation.status})</span></span>
            {invitation.status === "pending" && <div className="flex gap-2"><button type="button" className="rounded bg-slate-900 px-3 py-1 disabled:opacity-50" disabled={busyId !== null} onClick={() => void answer(invitation, "accept")}>Accept</button><button type="button" className="rounded border px-3 py-1 disabled:opacity-50" disabled={busyId !== null} onClick={() => void answer(invitation, "decline")}>Decline</button></div>}
          </div>
        </li>)}</ul>}
      </section>
      <section className="mt-8" aria-labelledby="notifications-heading">
        <h2 id="notifications-heading" className="text-lg font-semibold">Notifications</h2>
        {inbox.notifications.length === 0 ? <p className="mt-3 text-slate-600">No notifications yet.</p> : <ul className="mt-3 space-y-2">{inbox.notifications.map((notification) => <li className="flex flex-wrap items-center justify-between gap-3 rounded border p-3" key={notification.id}>
          <span>{notificationLabels[notification.kind] ?? "Invitation activity in"} <strong>{notification.workspace_name}</strong>{!notification.is_read && <span className="ml-2 text-sm text-slate-600">Unread</span>}</span>
          {!notification.is_read && <button type="button" className="underline disabled:opacity-50" disabled={busyId !== null} onClick={() => void markRead(notification)}>Mark read</button>}
        </li>)}</ul>}
      </section>
    </>}
  </main>;
}

function AuthenticatedLayout({ token, onLogout }: { token: string; onLogout: () => void }) {
  const location = useLocation();
  const [user, setUser] = useState<User | null>(null);
  const [error, setError] = useState("");
  const [workspaces, setWorkspaces] = useState<Workspace[]>([]);
  const [workspacesLoading, setWorkspacesLoading] = useState(true);
  const [workspacesError, setWorkspacesError] = useState("");
  const [notificationCount, setNotificationCount] = useState(0);
  const [notificationError, setNotificationError] = useState("");
  const [documentsByWorkspace, setDocumentsByWorkspace] = useState<Record<number, Document[]>>({});
  const [documentLoading, setDocumentLoading] = useState<Record<number, boolean>>({});
  const [documentErrors, setDocumentErrors] = useState<Record<number, string>>({});
  const [expanded, setExpanded] = useState<Record<number, boolean>>({});
  const [mobileOpen, setMobileOpen] = useState(false);
  const menuButtonRef = useRef<HTMLButtonElement>(null);
  const closeButtonRef = useRef<HTMLButtonElement>(null);

  useEffect(() => {
    let active = true;
    api<User>("/auth/me", "GET", undefined, token)
      .then((account) => { if (active) setUser(account); })
      .catch((cause) => { if (active) setError(cause instanceof Error ? cause.message : "Could not load account"); });
    api<Workspace[]>("/workspaces", "GET", undefined, token)
      .then((items) => { if (active) setWorkspaces(items); })
      .catch((cause) => { if (active) setWorkspacesError(cause instanceof Error ? cause.message : "Could not load workspaces"); })
      .finally(() => { if (active) setWorkspacesLoading(false); });
    return () => { active = false; };
  }, [token]);

  useEffect(() => { void refreshNotificationCount(); }, [location.pathname, token]);

  async function refreshWorkspaces() {
    try {
      const items = await api<Workspace[]>("/workspaces", "GET", undefined, token);
      setWorkspaces(items);
      setWorkspacesError("");
    } catch (cause) {
      setWorkspacesError(cause instanceof Error ? cause.message : "Could not load workspaces");
    }
  }

  async function refreshNotificationCount() {
    try {
      const result = await api<{ count: number }>("/inbox/unread-count", "GET", undefined, token);
      setNotificationCount(result.count);
      setNotificationError("");
    } catch (cause) {
      setNotificationError(cause instanceof Error ? cause.message : "Could not load notification count");
    }
  }

  async function refreshDocuments(id: number) {
    setDocumentLoading((current) => ({ ...current, [id]: true }));
    setDocumentErrors((current) => ({ ...current, [id]: "" }));
    try {
      const documents = await api<Document[]>(`/workspaces/${id}/documents`, "GET", undefined, token);
      setDocumentsByWorkspace((current) => ({ ...current, [id]: documents }));
    } catch (cause) {
      setDocumentErrors((current) => ({ ...current, [id]: cause instanceof Error ? cause.message : "Could not load documents" }));
    } finally {
      setDocumentLoading((current) => ({ ...current, [id]: false }));
    }
  }

  const parts = location.pathname.split("/").filter(Boolean);
  const workspaceId = parts[1] === "workspaces" ? Number(parts[2]) : null;
  const documentId = parts[3] === "documents" && parts[4] ? Number(parts[4]) : null;
  const activeWorkspace = workspaces.find((item) => item.id === workspaceId);
  const activeDocument = workspaceId && documentId ? documentsByWorkspace[workspaceId]?.find((item) => item.id === documentId) : null;
  const workspacePath = `/app/workspaces/${workspaceId}/documents`;
  const isInbox = parts[1] === "inbox";
  const crumbs: { label: string; to?: string }[] = parts[1] === "change-password"
    ? [{ label: "Workspaces", to: "/app" }, { label: "Change password" }]
    : isInbox
    ? [{ label: "Inbox" }]
    : [{ label: "Workspaces", to: workspaceId ? "/app" : undefined }];
  if (workspaceId) {
    crumbs.push({ label: activeWorkspace?.name ?? `Workspace ${workspaceId}`, to: documentId || parts[3] === "users" ? workspacePath : undefined });
    if (parts[3] === "users") crumbs.push({ label: "Members" });
    if (documentId) crumbs.push({ label: activeDocument?.title ?? `Document ${documentId}` });
  }

  useEffect(() => {
    if (workspaceId) {
      setExpanded((current) => ({ ...current, [workspaceId]: true }));
      void refreshDocuments(workspaceId);
    }
  }, [workspaceId, token]);

  useEffect(() => { setMobileOpen(false); }, [location.pathname]);
  useEffect(() => {
    if (!mobileOpen) return;
    closeButtonRef.current?.focus();
    const closeOnEscape = (event: KeyboardEvent) => { if (event.key === "Escape") { setMobileOpen(false); menuButtonRef.current?.focus(); } };
    window.addEventListener("keydown", closeOnEscape);
    return () => window.removeEventListener("keydown", closeOnEscape);
  }, [mobileOpen]);

  function toggleWorkspace(id: number) {
    const opening = !expanded[id];
    setExpanded((current) => ({ ...current, [id]: opening }));
    if (opening) void refreshDocuments(id);
  }

  return <div className="app-shell">
    {mobileOpen && <button className="sidebar-scrim" type="button" aria-label="Close navigation" onClick={() => { setMobileOpen(false); menuButtonRef.current?.focus(); }} />}
    <aside id="app-sidebar" className={`app-sidebar${mobileOpen ? " is-open" : ""}`} aria-label="Workspace navigation">
      <div className="sidebar-brand"><Link to="/app" aria-label="AciseColabora home"><span className="brand-mark">D</span><span>AciseColabora<span className="brand-dot">.</span></span></Link><button ref={closeButtonRef} className="sidebar-close" type="button" onClick={() => { setMobileOpen(false); menuButtonRef.current?.focus(); }} aria-label="Close navigation"><svg width="18" height="18" viewBox="0 0 20 20" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" aria-hidden="true"><path d="M4 4 16 16M16 4 4 16" /></svg></button></div>
      <nav aria-label="Main navigation">
        <Link className={`nav-item${isInbox ? " is-active" : ""}`} aria-current={isInbox ? "page" : undefined} to="/app/inbox"><NavIcon kind="inbox" />Inbox{notificationCount > 0 && <span className="notification-count" aria-label={`${notificationCount} unread notifications`}>{notificationCount}</span>}</Link>
        <Link className={`nav-item${location.pathname === "/app" ? " is-active" : ""}`} aria-current={location.pathname === "/app" ? "page" : undefined} to="/app"><NavIcon kind="workspaces" />Workspaces</Link>
      </nav>
      <div className="sidebar-section-title">YOUR WORKSPACES</div>
      {workspacesLoading && <p className="sidebar-hint">Loading workspaces…</p>}
      {workspacesError && <p role="alert" className="sidebar-hint text-red-700">{workspacesError}</p>}
      {notificationError && <p role="alert" className="sidebar-hint text-red-700">{notificationError}</p>}
      {!workspacesLoading && workspaces.length === 0 && <p className="sidebar-hint">No workspaces yet.</p>}
      <ul className="sidebar-workspaces">{workspaces.map((workspace) => {
        const open = !!expanded[workspace.id];
        const active = workspace.id === workspaceId;
        return <li key={workspace.id}>
          <div className={`workspace-nav-row${active ? " is-active" : ""}`}>
            <button type="button" className={`expand-button${open ? " is-open" : ""}`} aria-label={`${open ? "Collapse" : "Expand"} ${workspace.name}`} aria-expanded={open} aria-controls={`workspace-documents-${workspace.id}`} onClick={() => toggleWorkspace(workspace.id)}><svg width="14" height="14" viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth="1.8" aria-hidden="true"><path d="m5 3 5 5-5 5" /></svg></button>
            <Link className="workspace-nav-link" to={`/app/workspaces/${workspace.id}/documents`}>{workspace.name}</Link>
          </div>
          <ul id={`workspace-documents-${workspace.id}`} className="sidebar-documents" hidden={!open}>
            {documentLoading[workspace.id] && <li className="sidebar-hint">Loading documents…</li>}
            {documentErrors[workspace.id] && <li role="alert" className="sidebar-hint text-red-700">{documentErrors[workspace.id]}</li>}
            {!documentLoading[workspace.id] && !documentErrors[workspace.id] && documentsByWorkspace[workspace.id]?.length === 0 && <li className="sidebar-hint">No accessible documents</li>}
            {documentsByWorkspace[workspace.id]?.map((document) => <li key={document.id}><Link className={`document-nav-link${document.id === documentId && active ? " is-active" : ""}`} aria-current={document.id === documentId && active ? "page" : undefined} to={`/app/workspaces/${workspace.id}/documents/${document.id}`}><NavIcon kind="document" /><span>{document.title}</span></Link></li>)}
          </ul>
        </li>;
      })}</ul>
      <div className="sidebar-footer">Phase 1 · REST workspace</div>
    </aside>
    <div className="app-main">
      <header className="app-header">
        <button ref={menuButtonRef} type="button" className="mobile-menu-button" aria-label="Open navigation" aria-controls="app-sidebar" aria-expanded={mobileOpen} onClick={() => setMobileOpen(true)}><svg width="20" height="20" viewBox="0 0 20 20" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" aria-hidden="true"><path d="M3 5h14M3 10h14M3 15h14" /></svg></button>
        <nav className="breadcrumbs" aria-label="Breadcrumb"><ol>{crumbs.map((crumb, index) => <li key={`${index}-${crumb.label}`}>{index > 0 && <span className="breadcrumb-separator" aria-hidden="true">/</span>}{crumb.to ? <Link to={crumb.to}>{crumb.label}</Link> : <span aria-current="page">{crumb.label}</span>}</li>)}</ol></nav>
        <div className="header-account">{user && <span className="account-email" title={user.email}>{user.email}</span>}<Link to="/app/change-password">Change password</Link><button type="button" onClick={onLogout}>Sign out</button></div>
      </header>
      {error && <p role="alert" className="shell-error text-red-700">{error}</p>}
      {user ? <Outlet context={{ user, workspaces, workspacesLoading, workspacesError, addWorkspace: (workspace: Workspace) => setWorkspaces((current) => [...current, workspace]), refreshWorkspaces, refreshNotificationCount, refreshDocuments } satisfies ShellContext} /> : !error && <p className="shell-loading">Loading account…</p>}
      <SiteFooter />
    </div>
  </div>;
}

export default function App() {
  const [token, setToken] = useState<string | null>(readToken);

  function updateToken(value: string | null) {
    writeToken(value);
    setToken(value);
  }

  useEffect(() => {
    const invalidate = (event: Event) => {
      if ((event as CustomEvent<string>).detail === readToken()) updateToken(null);
    };
    window.addEventListener(SESSION_INVALID_EVENT, invalidate);
    return () => window.removeEventListener(SESSION_INVALID_EVENT, invalidate);
  }, []);

  return (
    <Routes>
      <Route path="/login" element={<AuthPage mode="login" onLogin={updateToken} />} />
      <Route path="/register" element={<AuthPage mode="register" onLogin={updateToken} />} />
      <Route path="/app" element={token ? <AuthenticatedLayout token={token} onLogout={() => updateToken(null)} /> : <Navigate to="/login" replace />}>
        <Route index element={<WorkspacePage token={token ?? ""} />} />
        <Route path="inbox" element={<InboxPage token={token ?? ""} />} />
        <Route path="change-password" element={<ChangePasswordPage token={token ?? ""} />} />
        <Route path="workspaces/:workspaceId/documents" element={<DocumentList token={token ?? ""} />} />
        <Route path="workspaces/:workspaceId/users" element={<WorkspaceMembers token={token ?? ""} />} />
        <Route path="workspaces/:workspaceId/documents/:documentId" element={<DocumentEditor token={token ?? ""} />} />
      </Route>
      <Route path="*" element={<Navigate to={token ? "/app" : "/login"} replace />} />
    </Routes>
  );
}
