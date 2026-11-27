import { requestJson } from "@/lib/api";

export type Account = {
  user_id: string;
  username: string;
  email: string | null;
  role: "guest" | "user" | "admin";
  is_active: boolean;
  is_authenticated: boolean;
  created_at: string;
  last_login_at: string | null;
};

export function getAccount(): Promise<Account> {
  return requestJson<Account>("/api/v1/auth/me");
}

export function login(email: string, password: string): Promise<Account> {
  return requestJson<Account>("/api/v1/auth/login", {
    method: "POST",
    body: JSON.stringify({ email, password }),
  });
}

export function register(email: string, password: string, displayName: string): Promise<Account> {
  return requestJson<Account>("/api/v1/auth/register", {
    method: "POST",
    body: JSON.stringify({ email, password, display_name: displayName }),
  });
}

export async function logout(): Promise<void> {
  await requestJson<void>("/api/v1/auth/logout", { method: "POST" });
}
