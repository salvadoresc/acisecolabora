export type AccountType = "manager" | "collaborator";

export type User = { id: number; email: string; account_type: AccountType };
export type Workspace = { id: number; name: string; owner_id: number; role: AccountType };
export type Member = { user_id: number; email: string; account_type: AccountType; status: "active" | "inactive" };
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
  created_at: string;
  source_version_id: number | null;
};
export type DocumentVersion = VersionSummary & { content: string };
export type VersionDiff = { from_version: number; to_version: number; diff: string };

export async function api<T>(path: string, method = "GET", body?: object, token?: string): Promise<T> {
  const response = await fetch(`/api${path}`, {
    method,
    headers: {
      ...(body ? { "Content-Type": "application/json" } : {}),
      ...(token ? { Authorization: `Bearer ${token}` } : {}),
    },
    body: body ? JSON.stringify(body) : undefined,
  });
  if (!response.ok) {
    const data = await response.json().catch(() => ({}));
    throw new Error(typeof data.detail === "string" ? data.detail : "Request failed");
  }
  if (response.status === 204) return undefined as T;
  return response.json() as Promise<T>;
}
