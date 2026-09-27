"use client";

import { useEffect, useState } from "react";
import { usePathname, useRouter } from "next/navigation";
import Link from "next/link";
import { clsx } from "clsx";
import { FlaskConical, History, Library, LogOut, Users } from "lucide-react";
import { logout, me, type UserOut } from "@/lib/api";
import { OrgSwitcher } from "@/components/org-switcher";

const NAV: { href: string; label: string; icon: typeof FlaskConical }[] = [
  { href: "/", label: "Lab", icon: FlaskConical },
  { href: "/library", label: "Library", icon: Library },
  { href: "/history", label: "History", icon: History },
  { href: "/team", label: "Team", icon: Users },
];

/** Auth pages render their own centered card, without the app chrome. */
const BARE_PATHS = ["/login", "/signup"];

/**
 * Claiming an invite renders without chrome even for a signed-in visitor: it is a
 * one-purpose credential flow ending in a redirect, not a destination to navigate
 * around, and the surrounding nav would only invite a stray click mid-claim. The
 * page is reached both signed out and signed in, so this is about presentation
 * rather than about which session the visitor has.
 */
const BARE_PREFIXES = ["/invites/"];

function isBare(pathname: string): boolean {
  return BARE_PATHS.includes(pathname) || BARE_PREFIXES.some((p) => pathname.startsWith(p));
}

export function AppShell({ children }: { children: React.ReactNode }) {
  const pathname = usePathname();
  const router = useRouter();
  const [user, setUser] = useState<UserOut | null>(null);
  /**
   * Bumped after a successful org switch. The selection lives in an HttpOnly
   * cookie rather than in client state, so pages cannot observe it through a
   * prop; changing this key remounts the subtree, which re-runs every page's
   * effects and so refetches the now-scoped data. Cheaper and less fragile than
   * threading a tenant value through every page.
   */
  const [orgVersion, setOrgVersion] = useState(0);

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

  if (isBare(pathname)) {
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
            {NAV.map((n) => {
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
            <OrgSwitcher user={user} onSwitched={() => setOrgVersion((v) => v + 1)} />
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
      <main key={orgVersion} className="flex-1 min-w-0">
        {children}
      </main>
    </div>
  );
}
