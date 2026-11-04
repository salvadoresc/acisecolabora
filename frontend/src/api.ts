export type AccountType = "manager" | "collaborator";

export type User = { id: number; email: string; account_type: AccountType };
export type Workspace = { id: number; name: string; owner_id: number; role: AccountType };
export type Member = { user_id: number; email: string; account_type: AccountType; status: "active" | "inactive" };
export type UserSuggestion = { id: number; email: string };
export type WorkspaceInvitation = {
  id: number;
  workspace_id: number;
  workspace_name: string;
  invitee_id: number;
  invitee_email: string;
  status: "pending" | "accepted" | "declined" | "cancelled";
  created_at: string;
  responded_at: string | null;
};
export type InboxNotification = {
  id: number;
  workspace_id: number;
  workspace_name: string;
  invitation_id: number;
  kind: string;
  is_read: boolean;
  created_at: string;
};
export type Inbox = { invitations: WorkspaceInvitation[]; notifications: InboxNotification[] };
export type DocumentPermission = { user_id: number; email: string; role: DocumentRole };
export type LoginResponse = { access_token: string; token_type: "bearer" };
export type DocumentRole = "read" | "edit" | "admin";
export type Document = {
  id: number;
  workspace_id: number;
  title: string;
  content: string;
  created_by: number;
  revision: number;
  role: DocumentRole;
  created_at: string;
  updated_at: string;
};
export type VersionSummary = {
  id: number;
  version_number: number;
  author_id: number;
  author_label: string;
  created_at: string;
  source_version_id: number | null;
};
export type DocumentVersion = VersionSummary & { content: string };
export type VersionDiff = { from_version: number; to_version: number; diff: string };

export const SESSION_INVALID_EVENT = "acisecolabora:session-invalid";

export class ApiError extends Error {
  status: number;

  constructor(status: number, message: string) {
    super(message);
    this.status = status;
  }
}

export class ApiTimeoutError extends Error {
  constructor() {
    super("Request timed out. Its result is unknown; check the latest revision before retrying.");
  }
}

export async function api<T>(path: string, method = "GET", body?: object, token?: string, timeoutMs = 12000): Promise<T> {
  const controller = new AbortController();
  const timeout = setTimeout(() => controller.abort(), timeoutMs);
  try {
    const response = await fetch(`/api${path}`, {
      method,
      headers: {
        ...(body ? { "Content-Type": "application/json" } : {}),
        ...(token ? { Authorization: `Bearer ${token}` } : {}),
      },
      body: body ? JSON.stringify(body) : undefined,
      signal: controller.signal,
    });
    if (!response.ok) {
      const data = await response.json().catch(() => ({}));
      const detail = typeof data.detail === "string" ? data.detail : "Request failed";
      const messages: Record<number, string> = {
        401: "Your session is missing or expired. Sign in again.",
        403: "You do not have permission for this action.",
        404: "This item was not found or you no longer have access.",
        409: detail,
      };
      if (token && response.status === 401 && (detail === "Invalid token" || detail === "Authentication required")) {
        window.dispatchEvent(new CustomEvent(SESSION_INVALID_EVENT, { detail: token }));
      }
      throw new ApiError(response.status, messages[response.status] ?? detail);
    }
    if (response.status === 204) return undefined as T;
    return await response.json() as T;
  } catch (cause) {
    if (controller.signal.aborted) throw new ApiTimeoutError();
    throw cause;
  } finally {
    clearTimeout(timeout);
  }
}
