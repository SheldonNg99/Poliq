"use client";

import { useEffect, useState } from "react";
import { usePathname, useRouter } from "next/navigation";
import Link from "next/link";
import { clsx } from "clsx";
import { FlaskConical, Library, LogOut, User as UserIcon } from "lucide-react";
import { logout, me, type UserOut } from "@/lib/api";

/** `adminOnly` routes answer 403 from the API for members, so they are hidden. */
const NAV: { href: string; label: string; icon: typeof FlaskConical; adminOnly?: boolean }[] = [
  { href: "/", label: "Lab", icon: FlaskConical },
  { href: "/library", label: "Library", icon: Library },
];

/** Auth pages render their own centered card, without the app chrome. */
const BARE_PATHS = ["/login", "/signup"];

export function AppShell({ children }: { children: React.ReactNode }) {
  const pathname = usePathname();
  const router = useRouter();
  const [user, setUser] = useState<UserOut | null>(null);

  useEffect(() => {
    let active = true;
    me().then((u) => {
      if (active) setUser(u);
    });
    return () => {
      active = false;
    };
  }, []);

  async function onSignOut() {
    await logout().catch(() => {
      /* clearing the cookie locally is enough to end the session */
    });
    setUser(null);
    router.replace("/login");
    router.refresh();
  }

  if (BARE_PATHS.includes(pathname)) {
    return <main className="flex-1 min-w-0">{children}</main>;
  }

  return (
    <div className="min-h-screen flex flex-col">
      <header className="sticky top-0 z-20 border-b border-white/[0.06] bg-bg/85 backdrop-blur-xl">
        <div className="max-w-7xl mx-auto px-6 h-14 flex items-center gap-6">
          <Link href="/" className="flex items-center gap-2.5 mr-2 group">
            <div className="relative">
              <div className="absolute inset-0 rounded-lg bg-gradient-to-br from-sienna-400 to-sienna-600 blur-sm opacity-40 group-hover:opacity-60 transition" />
              <div className="relative flex h-7 w-7 items-center justify-center rounded-lg bg-gradient-to-br from-sienna-400 to-sienna-600">
                <FlaskConical className="h-4 w-4 text-white" />
              </div>
            </div>
            <div className="flex items-baseline gap-1.5">
              <span className="font-serif text-[15px] leading-none font-medium tracking-tight text-zinc-50">Poliq</span>
            </div>
          </Link>

          <nav className="flex items-center gap-1">
            {NAV.filter((n) => !n.adminOnly || user?.role === "admin").map((n) => {
              const Icon = n.icon;
              const active = pathname === n.href;
              return (
                <Link
                  key={n.href}
                  href={n.href}
                  className={clsx(
                    "inline-flex items-center gap-1.5 rounded-md px-2.5 py-1.5 text-sm transition-colors",
                    active
                      ? "text-zinc-50 bg-white/[0.05]"
                      : "text-muted hover:text-zinc-100 hover:bg-white/[0.03]",
                  )}
                >
                  <Icon className="h-3.5 w-3.5" />
                  {n.label}
                </Link>
              );
            })}
          </nav>

          <div className="flex-1" />

          <div className="flex items-center gap-3">
            {user && (
              <span
                title={user.email}
                className="hidden sm:inline-flex items-center gap-1.5 text-2xs text-muted"
              >
                <UserIcon className="h-3 w-3" />
                {user.organization.slug}
              </span>
            )}
            {/* Always rendered: a stale or expired cookie fails /auth/me, and this
                is the only way back to the sign-in screen. */}
            <button
              onClick={onSignOut}
              title="Sign out"
              aria-label="Sign out"
              className="inline-flex items-center gap-1 rounded-md px-2 py-1 text-2xs text-muted transition hover:bg-white/[0.05] hover:text-zinc-100"
            >
              <LogOut className="h-3 w-3" />
              Sign out
            </button>
          </div>
        </div>
      </header>
      <main className="flex-1 min-w-0">{children}</main>
    </div>
  );
}
