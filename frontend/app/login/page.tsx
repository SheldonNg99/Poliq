"use client";

import { Suspense, useState } from "react";
import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { FlaskConical } from "lucide-react";
import { login } from "@/lib/api";

function LoginForm() {
  const router = useRouter();
  const params = useSearchParams();
  const next = params.get("next") ?? "/";
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  async function onSubmit(e: React.FormEvent) {
    e.preventDefault();
    setBusy(true);
    setError(null);
    try {
      await login({ email, password });
      router.replace(next);
      router.refresh();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Sign in failed");
      setBusy(false);
    }
  }

  return (
    <div className="min-h-screen flex items-center justify-center px-6">
      <div className="w-full max-w-sm">
        <div className="flex items-center justify-center gap-2.5 mb-8">
          <div className="relative">
            <div className="absolute inset-0 rounded-lg bg-gradient-to-br from-sienna-400 to-sienna-600 blur-sm opacity-40" />
            <div className="relative flex h-8 w-8 items-center justify-center rounded-lg bg-gradient-to-br from-sienna-400 to-sienna-600">
              <FlaskConical className="h-4 w-4 text-white" />
            </div>
          </div>
          <span className="font-serif text-lg font-medium tracking-tight text-zinc-50">Poliq</span>
        </div>

        <div className="rounded-xl border border-white/[0.06] bg-surface/60 p-6">
          <h1 className="text-base font-medium text-zinc-50 mb-1">Sign in</h1>
          <p className="text-xs text-muted mb-5">Use your Poliq account to continue.</p>

          <form onSubmit={onSubmit} className="flex flex-col gap-3">
            <label className="flex flex-col gap-1.5">
              <span className="text-2xs text-muted">Email</span>
              <input
                type="email"
                required
                autoComplete="email"
                value={email}
                onChange={(e) => setEmail(e.target.value)}
                className="rounded-md border border-white/[0.06] bg-bg/60 px-3 py-2 text-sm text-zinc-100 outline-none focus:border-sienna-500/50"
              />
            </label>
            <label className="flex flex-col gap-1.5">
              <span className="text-2xs text-muted">Password</span>
              <input
                type="password"
                required
                autoComplete="current-password"
                value={password}
                onChange={(e) => setPassword(e.target.value)}
                className="rounded-md border border-white/[0.06] bg-bg/60 px-3 py-2 text-sm text-zinc-100 outline-none focus:border-sienna-500/50"
              />
            </label>

            {error && (
              <p role="alert" className="text-2xs text-red-300">
                {error}
              </p>
            )}

            <button
              type="submit"
              disabled={busy}
              className="mt-1 rounded-md bg-sienna-500/90 px-3 py-2 text-sm font-medium text-white transition hover:bg-sienna-500 disabled:opacity-50"
            >
              {busy ? "Signing in…" : "Sign in"}
            </button>
          </form>
        </div>

        <p className="mt-4 text-center text-2xs text-muted">
          No account?{" "}
          <Link href="/signup" className="text-sienna-300 hover:text-sienna-200">
            Create one
          </Link>
        </p>
      </div>
    </div>
  );
}

// useSearchParams() opts the subtree out of static prerendering, so it has to
// sit behind a Suspense boundary for `next build` to succeed.
export default function LoginPage() {
  return (
    <Suspense>
      <LoginForm />
    </Suspense>
  );
}
