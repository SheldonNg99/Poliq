"use client";

import { useEffect, useRef, useState } from "react";
import { usePathname, useRouter } from "next/navigation";
import Link from "next/link";
import { clsx } from "clsx";
import { FlaskConical, History, Library, LogOut, Menu, Users, X } from "lucide-react";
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

/**
 * One definition of the nav, rendered as a horizontal row on desktop and as a
 * stacked list in the drawer, so the two can never drift apart. Only the layout
 * classes differ; active-route styling is shared.
 */
function NavLinks({
  pathname,
  layout,
  linkClassName,
  label,
  onNavigate,
}: {
  pathname: string;
  layout: string;
  linkClassName: string;
  label: string;
  onNavigate?: () => void;
}) {
  return (
    <nav aria-label={label} className={layout}>
      {NAV.map((n) => {
        const Icon = n.icon;
        const active = pathname === n.href;
        return (
          <Link
            key={n.href}
            href={n.href}
            onClick={onNavigate}
            aria-current={active ? "page" : undefined}
            className={clsx(
              linkClassName,
              active
                ? "text-ink bg-surface-2"
                : "text-muted hover:text-ink hover:bg-surface-2",
            )}
          >
            <Icon className="h-3.5 w-3.5 shrink-0" />
            {n.label}
          </Link>
        );
      })}
    </nav>
  );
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
  /** Mobile drawer below `lg`; the desktop row is always visible. */
  const [menuOpen, setMenuOpen] = useState(false);
  const triggerRef = useRef<HTMLButtonElement>(null);
  const drawerRef = useRef<HTMLDivElement>(null);
  const closeRef = useRef<HTMLButtonElement>(null);
  /**
   * Lets the focus effect tell a user-driven close (return focus to the trigger)
   * from the initial mount, where focusing would steal focus on page load.
   */
  const wasOpen = useRef(false);

  useEffect(() => {
    let active = true;
    me().then((u) => {
      if (active) setUser(u);
    });
    return () => {
      active = false;
    };
  }, []);

  /**
   * Close on navigation rather than per link handler: this also covers back/forward
   * and the org-switch remount, so the drawer is never left open over a new page.
   */
  useEffect(() => {
    setMenuOpen(false);
  }, [pathname]);

  useEffect(() => {
    if (!menuOpen) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") setMenuOpen(false);
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [menuOpen]);

  // Freeze the page behind the drawer so it cannot scroll out from under it.
  useEffect(() => {
    if (!menuOpen) return;
    const prev = document.body.style.overflow;
    document.body.style.overflow = "hidden";
    return () => {
      document.body.style.overflow = prev;
    };
  }, [menuOpen]);

  useEffect(() => {
    if (menuOpen) {
      closeRef.current?.focus();
    } else if (wasOpen.current) {
      triggerRef.current?.focus();
    }
    wasOpen.current = menuOpen;
  }, [menuOpen]);

  /**
   * Minimal Tab wrap, since the drawer is a modal surface: without it, Tab would
   * walk into the page hidden behind the backdrop.
   */
  function onDrawerKeyDown(e: React.KeyboardEvent) {
    if (e.key !== "Tab") return;
    const root = drawerRef.current;
    if (!root) return;
    const items = Array.from(
      root.querySelectorAll<HTMLElement>(
        'a[href],button:not([disabled]),[tabindex]:not([tabindex="-1"])',
      ),
    ).filter((el) => el.offsetParent !== null);
    if (items.length === 0) return;
    const first = items[0];
    const last = items[items.length - 1];
    const cur = document.activeElement;
    if (e.shiftKey && (cur === first || !root.contains(cur))) {
      e.preventDefault();
      last.focus();
    } else if (!e.shiftKey && cur === last) {
      e.preventDefault();
      first.focus();
    }
  }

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
      <header className="sticky top-0 z-20 border-b border-line bg-surface">
        <div className="max-w-7xl mx-auto px-6 h-14 flex items-center gap-6">
          <Link href="/" className="flex items-center gap-2.5 mr-2 group">
            <div className="relative">
              <div className="relative flex h-7 w-7 items-center justify-center rounded-sm bg-accent">
                <FlaskConical className="h-4 w-4 text-white" />
              </div>
            </div>
            <div className="flex items-baseline gap-1.5">
              <span className="font-serif text-[15px] leading-none font-medium tracking-tight text-ink">Poliq</span>
            </div>
          </Link>

          <NavLinks
            pathname={pathname}
            label="Main"
            layout="hidden lg:flex items-center gap-1"
            linkClassName="inline-flex items-center gap-1.5 rounded-sm px-2.5 py-1.5 text-sm transition-colors"
          />

          <div className="flex-1" />

          <div className="hidden lg:flex items-center gap-3">
            <OrgSwitcher user={user} onSwitched={() => setOrgVersion((v) => v + 1)} />
            {/* Always rendered: a stale or expired cookie fails /auth/me, and this
                is the only way back to the sign-in screen. */}
            <button
              onClick={onSignOut}
              title="Sign out"
              aria-label="Sign out"
              className="inline-flex items-center gap-1 rounded-sm px-2 py-1 text-2xs text-muted transition hover:bg-surface-2 hover:text-ink"
            >
              <LogOut className="h-3 w-3" />
              Sign out
            </button>
          </div>

          <button
            ref={triggerRef}
            onClick={() => setMenuOpen((v) => !v)}
            aria-expanded={menuOpen}
            aria-controls="app-shell-mobile-nav"
            aria-label={menuOpen ? "Close menu" : "Open menu"}
            className="lg:hidden inline-flex h-9 w-9 items-center justify-center rounded-sm -mr-1.5 text-muted transition hover:bg-surface-2 hover:text-ink"
          >
            {menuOpen ? <X className="h-4 w-4" /> : <Menu className="h-4 w-4" />}
          </button>
        </div>
      </header>

      {/*
        Backdrop and drawer are siblings of the header rather than children, so the
        drawer's z-index is not trapped in the header's stacking context. Both stay
        mounted and are toggled with the Tailwind `hidden` class rather than the
        `hidden` attribute: the drawer carries `flex`, and an author-level `.flex`
        would beat the user-agent `[hidden] { display: none }`, leaving it stuck
        open. `.hidden` is emitted after `.flex` at equal specificity, so it wins.
        Staying mounted also keeps the org switcher from re-requesting /orgs on
        every open; `display:none` keeps the drawer out of the tab order too.
      */}
      <div
        onClick={() => setMenuOpen(false)}
        className={clsx(
          "lg:hidden fixed inset-0 z-30 bg-ink/20",
          !menuOpen && "hidden",
        )}
      />
      <div
        ref={drawerRef}
        id="app-shell-mobile-nav"
        role="dialog"
        aria-modal="true"
        aria-label="Menu"
        onKeyDown={onDrawerKeyDown}
        className={clsx(
          "lg:hidden fixed inset-y-0 right-0 z-40 flex w-[80vw] max-w-[280px] flex-col border-l border-line bg-surface",
          !menuOpen && "hidden",
        )}
      >
        <div className="flex h-14 shrink-0 items-center justify-end border-b border-line px-3">
          <button
            ref={closeRef}
            onClick={() => setMenuOpen(false)}
            title="Close menu"
            aria-label="Close menu"
            className="inline-flex h-9 w-9 items-center justify-center rounded-sm text-muted transition hover:bg-surface-2 hover:text-ink"
          >
            <X className="h-4 w-4" />
          </button>
        </div>

        <div className="flex-1 overflow-y-auto overscroll-contain px-3 py-3">
          <NavLinks
            pathname={pathname}
            label="Main"
            layout="flex flex-col"
            linkClassName="inline-flex items-center gap-2.5 rounded-sm px-2.5 py-2 text-sm transition-colors"
            onNavigate={() => setMenuOpen(false)}
          />
        </div>

        <div className="flex shrink-0 items-center justify-between gap-3 border-t border-line px-4 py-3">
          <OrgSwitcher user={user} onSwitched={() => setOrgVersion((v) => v + 1)} />
          {/* Same rule as desktop: the sign-out escape hatch stays reachable even
              when /auth/me fails, so a stale cookie can still be cleared. */}
          <button
            onClick={onSignOut}
            title="Sign out"
            aria-label="Sign out"
            className="inline-flex shrink-0 items-center gap-1 rounded-sm px-2 py-1 text-2xs text-muted transition hover:bg-surface-2 hover:text-ink"
          >
            <LogOut className="h-3 w-3" />
            Sign out
          </button>
        </div>
      </div>
      <main key={orgVersion} className="flex-1 min-w-0">
        {children}
      </main>
    </div>
  );
}
