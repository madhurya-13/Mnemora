"use client";

import { useCallback, useEffect, useState } from "react";
import { LogOut, ShieldCheck, UserRound } from "lucide-react";
import { ApiError } from "@/lib/api";
import { getAccount, login, logout, register, type Account } from "@/lib/auth";

export default function AccountPanel() {
  const [account, setAccount] = useState<Account | null>(null);
  const [open, setOpen] = useState(false);
  const [mode, setMode] = useState<"login" | "register">("login");
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [displayName, setDisplayName] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const refresh = useCallback(async () => {
    try {
      setAccount(await getAccount());
    } catch {
      setAccount(null);
    }
  }, []);

  useEffect(() => {
    const timer = window.setTimeout(() => void refresh(), 0);
    return () => window.clearTimeout(timer);
  }, [refresh]);

  async function submit(event: React.FormEvent) {
    event.preventDefault();
    setBusy(true);
    setError(null);
    try {
      const next = mode === "login" ? await login(email, password) : await register(email, password, displayName);
      setAccount(next);
      setOpen(false);
      setPassword("");
    } catch (caught) {
      setError(caught instanceof ApiError ? caught.message : "Could not sign in.");
    } finally {
      setBusy(false);
    }
  }

  async function signOut() {
    setBusy(true);
    setError(null);
    try {
      await logout();
      await refresh();
      setOpen(false);
    } catch (caught) {
      setError(caught instanceof ApiError ? caught.message : "Could not sign out.");
    } finally {
      setBusy(false);
    }
  }

  const authenticated = account?.is_authenticated ?? false;

  return (
    <div className="rounded-xl border border-white/[0.06] px-3 py-2.5">
      <div className="flex items-center gap-2">
        <span className="grid h-7 w-7 place-items-center rounded-full border border-white/10 bg-white/[0.05] text-slate-400">
          {authenticated ? <ShieldCheck size={14} className="text-emerald-200" /> : <UserRound size={14} />}
        </span>
        <div className="min-w-0 flex-1">
          <p className="truncate text-[11px] text-slate-300">{authenticated ? account?.email : "Guest session"}</p>
          <p className="text-[10px] text-slate-600">{authenticated ? "Account · data synced to this device" : "Data saved to this browser session"}</p>
        </div>
        {authenticated ? (
          <button onClick={() => void signOut()} disabled={busy} aria-label="Sign out" className="rounded-lg p-1.5 text-slate-500 hover:bg-white/[0.06] hover:text-rose-200 disabled:opacity-50">
            <LogOut size={13} />
          </button>
        ) : (
          <button onClick={() => setOpen((value) => !value)} className="rounded-lg px-2 py-1 text-[10px] text-violet-200 hover:bg-violet-300/10">
            {open ? "Close" : "Sign in"}
          </button>
        )}
      </div>

      {open && !authenticated ? (
        <form onSubmit={submit} className="mt-3 space-y-2">
          <div className="flex gap-1 rounded-lg bg-white/[0.04] p-1 text-[10px]">
            <button type="button" onClick={() => setMode("login")} className={`flex-1 rounded-md py-1 ${mode === "login" ? "bg-violet-400/15 text-violet-100" : "text-slate-500"}`}>Sign in</button>
            <button type="button" onClick={() => setMode("register")} className={`flex-1 rounded-md py-1 ${mode === "register" ? "bg-violet-400/15 text-violet-100" : "text-slate-500"}`}>Create account</button>
          </div>
          {mode === "register" ? (
            <input value={displayName} onChange={(event) => setDisplayName(event.target.value)} maxLength={80} placeholder="Display name" aria-label="Display name" className="w-full rounded-lg border border-white/[0.08] bg-[#0c0e17] px-2 py-1.5 text-[11px] text-slate-200 outline-none focus:border-violet-300/30" />
          ) : null}
          <input value={email} onChange={(event) => setEmail(event.target.value)} type="email" required placeholder="Email" aria-label="Email" className="w-full rounded-lg border border-white/[0.08] bg-[#0c0e17] px-2 py-1.5 text-[11px] text-slate-200 outline-none focus:border-violet-300/30" />
          <input value={password} onChange={(event) => setPassword(event.target.value)} type="password" required minLength={mode === "register" ? 10 : 1} placeholder={mode === "register" ? "Password (10+ chars, letter and digit)" : "Password"} aria-label="Password" className="w-full rounded-lg border border-white/[0.08] bg-[#0c0e17] px-2 py-1.5 text-[11px] text-slate-200 outline-none focus:border-violet-300/30" />
          {error ? <p className="text-[10px] text-rose-200">{error}</p> : null}
          <button type="submit" disabled={busy} className="w-full rounded-lg border border-violet-300/20 bg-violet-500/15 py-1.5 text-[11px] text-violet-100 disabled:opacity-50">
            {busy ? "Working…" : mode === "login" ? "Sign in" : "Create account"}
          </button>
          <p className="text-[9px] leading-4 text-slate-600">Passwords are stored only as salted PBKDF2-SHA256 hashes. Guests keep working without an account.</p>
        </form>
      ) : null}
    </div>
  );
}
