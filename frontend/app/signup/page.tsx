"use client";

import { useState } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { FlaskConical } from "lucide-react";
import { register } from "@/lib/api";

const MIN_PASSWORD = 8;

export default function SignupPage() {
  const router = useRouter();
  const [orgName, setOrgName] = useState("");
  const [fullName, setFullName] = useState("");
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const tooShort = password.length > 0 && password.length < MIN_PASSWORD;

  async function onSubmit(e: React.FormEvent) {
    e.preventDefault();
    setBusy(true);
    setError(null);
    try {
      await register({
        org_name: orgName,
        full_name: fullName || undefined,
        email,
        password,
      });
      router.replace("/");
      router.refresh();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Sign up failed");
      setBusy(false);
    }
  }

  return (
    <div className="min-h-screen flex items-center justify-center px-6">
      <div className="w-full max-w-sm">
        <div className="flex items-center justify-center gap-2.5 mb-8">
          <div className="relative">
            <div className="relative flex h-8 w-8 items-center justify-center rounded-sm bg-accent">
              <FlaskConical className="h-4 w-4 text-white" />
            </div>
          </div>
          <span className="font-serif text-lg font-medium tracking-tight text-ink">Poliq</span>
        </div>

        <div className="rounded-sm border border-line bg-surface p-6">
          <h1 className="text-base font-medium text-ink mb-1">Create your workspace</h1>
          <p className="text-xs text-muted mb-5">You become the admin of a new organization.</p>

          <form onSubmit={onSubmit} className="flex flex-col gap-3">
            <label className="flex flex-col gap-1.5">
              <span className="text-2xs text-muted">Organization name</span>
              <input
                type="text"
                required
                value={orgName}
                onChange={(e) => setOrgName(e.target.value)}
                placeholder="Acme Research"
                className="rounded-sm border border-line bg-bg/60 px-3 py-2 text-sm text-ink outline-none placeholder:text-subtle focus:border-accent/50"
              />
            </label>
            <label className="flex flex-col gap-1.5">
              <span className="text-2xs text-muted">Your name (optional)</span>
              <input
                type="text"
                value={fullName}
                onChange={(e) => setFullName(e.target.value)}
                autoComplete="name"
                className="rounded-sm border border-line bg-bg/60 px-3 py-2 text-sm text-ink outline-none focus:border-accent/50"
              />
            </label>
            <label className="flex flex-col gap-1.5">
              <span className="text-2xs text-muted">Email</span>
              <input
                type="email"
                required
                autoComplete="email"
                value={email}
                onChange={(e) => setEmail(e.target.value)}
                className="rounded-sm border border-line bg-bg/60 px-3 py-2 text-sm text-ink outline-none focus:border-accent/50"
              />
            </label>
            <label className="flex flex-col gap-1.5">
              <span className="text-2xs text-muted">Password</span>
              <input
                type="password"
                required
                minLength={MIN_PASSWORD}
                autoComplete="new-password"
                value={password}
                onChange={(e) => setPassword(e.target.value)}
                className="rounded-sm border border-line bg-bg/60 px-3 py-2 text-sm text-ink outline-none focus:border-accent/50"
              />
              {tooShort && (
                <span className="text-2xs text-warning">Must be at least {MIN_PASSWORD} characters.</span>
              )}
            </label>

            {error && (
              <p role="alert" className="text-2xs text-danger">
                {error}
              </p>
            )}

            <button
              type="submit"
              disabled={busy}
              className="mt-1 rounded-sm bg-accent px-3 py-2 text-sm font-medium text-white transition hover:bg-accent-hover disabled:opacity-50"
            >
              {busy ? "Creating…" : "Create account"}
            </button>
          </form>
        </div>

        <p className="mt-4 text-center text-2xs text-muted">
          Already have an account?{" "}
          <Link href="/login" className="text-accent hover:text-accent">
            Sign in
          </Link>
        </p>
      </div>
    </div>
  );
}
