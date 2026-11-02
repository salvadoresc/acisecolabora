export type AccountType = "manager" | "collaborator";

export type User = { id: number; email: string; account_type: AccountType };
export type Workspace = { id: number; name: string; owner_id: number; role: AccountType };
export type LoginResponse = { access_token: string; token_type: "bearer" };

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
  return response.json() as Promise<T>;
}
