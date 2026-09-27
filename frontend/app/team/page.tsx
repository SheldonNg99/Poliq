"use client";

import { useCallback, useEffect, useState } from "react";
import {
  AlertCircle,
  CheckCircle2,
  Copy,
  Loader2,
  Search,
  Trash2,
  UserPlus,
  Users,
} from "lucide-react";
import {
  createInvite,
  fetchMembers,
  fetchMyOrgs,
  removeMember,
  type ActiveOrgOut,
  type InviteOut,
  type MemberOut,
} from "@/lib/api";

/** Mirrors the server's `ck_invitations_role` constraint. */
const ROLES = ["member", "admin"] as const;

/** Must match the server's default so the first page is not silently truncated. */
const PAGE_SIZE = 20;

/** Typing should not fire a query per keystroke. */
const SEARCH_DEBOUNCE_MS = 300;

/** Pages shown either side of the current one before collapsing to an ellipsis. */
const PAGE_WINDOW = 1;

function formatDate(value: string): string {
  const d = new Date(value);
  return Number.isNaN(d.getTime())
    ? "—"
    : d.toLocaleDateString(undefined, { month: "short", day: "numeric", year: "numeric" });
}

/**
 * Page numbers to render, with `null` marking an ellipsis. Windowing keeps a long
 * result set from turning the control into a wall of buttons.
 */
function pageWindow(current: number, pageCount: number): (number | null)[] {
  if (pageCount <= 7) return Array.from({ length: pageCount }, (_, i) => i + 1);
  const pages = new Set<number>([1, pageCount, current]);
  for (let d = 1; d <= PAGE_WINDOW; d += 1) {
    if (current - d > 1) pages.add(current - d);
    if (current + d < pageCount) pages.add(current + d);
  }
  const sorted = [...pages].sort((a, b) => a - b);
  const out: (number | null)[] = [];
  let prev = 0;
  for (const p of sorted) {
    if (prev && p - prev > 1) out.push(null);
    out.push(p);
    prev = p;
  }
  return out;
}

function RoleBadge({ role }: { role: string }) {
  const admin = role === "admin";
  return (
    <span
      className={`inline-block px-1.5 py-0.5 rounded font-mono text-2xs ${
        admin ? "text-accent bg-accent-soft" : "text-subtle bg-surface-2"
      }`}
    >
      {role}
    </span>
  );
}

/**
 * The invitation link, built only after the server mints a token.
 *
 * `window` is read here rather than at module scope because this component is
 * still server-rendered, and because the link must point at the origin the admin
 * is actually using, not at `NEXT_PUBLIC_API_BASE`.
 */
function inviteLink(token: string): string {
  return `${window.location.origin}/invites/${token}/accept`;
}

export default function TeamPage() {
  const [orgs, setOrgs] = useState<ActiveOrgOut[] | null>(null);
  const [orgErr, setOrgErr] = useState<string | null>(null);
  const [members, setMembers] = useState<MemberOut[]>([]);
  const [total, setTotal] = useState(0);
  const [page, setPage] = useState(1);
  const [query, setQuery] = useState("");
  const [search, setSearch] = useState("");
  const [loading, setLoading] = useState(true);
  const [err, setErr] = useState<string | null>(null);

  const [email, setEmail] = useState("");
  const [role, setRole] = useState<(typeof ROLES)[number]>("member");
  const [inviting, setInviting] = useState(false);
  const [notice, setNotice] = useState<{ kind: "ok" | "err"; text: string } | null>(null);
  const [issued, setIssued] = useState<InviteOut | null>(null);
  const [copied, setCopied] = useState(false);
  const [confirm, setConfirm] = useState<MemberOut | null>(null);
  const [removingId, setRemovingId] = useState<string | null>(null);

  const activeOrg = orgs?.find((o) => o.is_active) ?? null;
  // The membership role, not `users.role`: an admin of another org is only a
  // plain member here, and gating on the account role would grant cross-org invite.
  const isAdmin = activeOrg?.role === "admin";

  const pageCount = Math.max(1, Math.ceil(total / PAGE_SIZE));

  const load = useCallback(async () => {
    try {
      setOrgs(await fetchMyOrgs());
      setOrgErr(null);
    } catch (e) {
      setOrgErr((e as Error).message);
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  // Members belong to one org, so they are refetched whenever the selection moves.
  // The shell remounts this page on switch, so this effect re-runs for free.
  useEffect(() => {
    if (!activeOrg) return;
    let alive = true;
    setLoading(true);
    fetchMembers(activeOrg.id, {
      limit: PAGE_SIZE,
      offset: (page - 1) * PAGE_SIZE,
      q: search,
    })
      .then((m) => {
        if (alive) {
          setMembers(m.items);
          setTotal(m.total);
          setErr(null);
        }
      })
      .catch((e: Error) => {
        if (alive) setErr(e.message);
      })
      .finally(() => {
        if (alive) setLoading(false);
      });
    return () => {
      alive = false;
    };
  }, [activeOrg, page, search]);

  // Debounce the filter, and drop back to the first page: the old offset belongs
  // to the previous result set and would otherwise land on an empty page.
  useEffect(() => {
    const t = setTimeout(() => {
      setSearch(query.trim());
      setPage(1);
    }, SEARCH_DEBOUNCE_MS);
    return () => clearTimeout(t);
  }, [query]);

  /** Re-read the current page; a member removed from elsewhere shifts every row. */
  const reloadMembers = useCallback(async () => {
    if (!activeOrg) return;
    try {
      const m = await fetchMembers(activeOrg.id, {
        limit: PAGE_SIZE,
        offset: (page - 1) * PAGE_SIZE,
        q: search,
      });
      setMembers(m.items);
      setTotal(m.total);
      setErr(null);
    } catch (e) {
      setErr((e as Error).message);
    }
  }, [activeOrg, page, search]);

  async function onRemove(m: MemberOut) {
    if (!activeOrg) return;
    setConfirm(null);
    setRemovingId(m.user_id);
    setNotice(null);
    // Removing the only row on this page pulls the next page into this offset, so
    // step back instead of showing the reader an empty table.
    const lastOnPage = members.length === 1 && page > 1;
    try {
      await removeMember(activeOrg.id, m.user_id);
      setNotice({ kind: "ok", text: `Removed ${m.full_name ?? m.email} from ${activeOrg.name}.` });
      if (lastOnPage) setPage((n) => Math.max(1, n - 1));
      else await reloadMembers();
    } catch (e) {
      setNotice({ kind: "err", text: (e as Error).message });
    } finally {
      setRemovingId(null);
    }
  }

  async function onInvite(e: React.FormEvent) {
    e.preventDefault();
    if (!activeOrg || inviting) return;
    setNotice(null);
    setIssued(null);
    setCopied(false);
    setInviting(true);
    try {
      const invite = await createInvite(activeOrg.id, { email: email.trim(), role });
      setIssued(invite);
      setNotice({ kind: "ok", text: `Invitation created for ${invite.invited_email}.` });
      setEmail("");
      setRole("member");
      await load();
    } catch (e2) {
      setNotice({ kind: "err", text: (e2 as Error).message });
    } finally {
      setInviting(false);
    }
  }

  async function onCopy() {
    if (!issued) return;
    try {
      await navigator.clipboard.writeText(inviteLink(issued.token));
      setCopied(true);
    } catch {
      // Clipboard needs a secure context; the link is on screen either way.
      setNotice({ kind: "err", text: "Copy failed. Select the link and copy it manually." });
    }
  }

  return (
    <div className="px-6 py-8 max-w-6xl mx-auto animate-slide-up">
      <div className="flex items-end justify-between gap-4 mb-1">
        <div>
          <div className="text-2xs uppercase tracking-[0.18em] text-subtle">Access</div>
          <h1 className="font-serif text-3xl font-medium tracking-tight mt-1 text-ink">Team</h1>
          <p className="text-sm text-muted mt-2 max-w-lg">
            {activeOrg
              ? `${total} ${total === 1 ? "member" : "members"} in ${activeOrg.name}.`
              : "Members of the selected organization."}
            {" "}Roles apply to this organization only, so they change with the switcher.
          </p>
        </div>
      </div>

      {notice ? (
        <div
          className={`mt-4 flex items-start gap-2 rounded-sm border px-3 py-2 text-xs ${
            notice.kind === "ok"
              ? "border-success/20 bg-success/[0.06] text-success"
              : "border-danger/30 bg-danger/[0.06] text-danger"
          }`}
        >
          {notice.kind === "ok" ? (
            <CheckCircle2 className="h-3.5 w-3.5 mt-px shrink-0" />
          ) : (
            <AlertCircle className="h-3.5 w-3.5 mt-px shrink-0" />
          )}
          <span>{notice.text}</span>
        </div>
      ) : null}

      {/*
        The token is shown because there is no mailer: only a digest is stored, so
        this is the single delivery of the credential and it cannot be re-read.
      */}
      {issued ? (
        <section className="mt-5 border border-line rounded-sm bg-surface p-5">
          <div className="flex items-baseline justify-between gap-3">
            <h2 className="font-serif text-base font-medium text-ink">Invitation link</h2>
            <span className="text-2xs text-subtle">
              Expires {formatDate(issued.expires_at)} · single use
            </span>
          </div>
          <div className="mt-3 flex items-center gap-2">
            <code className="flex-1 min-w-0 truncate rounded-sm border border-line bg-bg/60 px-3 py-2 font-mono text-2xs text-ink">
              {inviteLink(issued.token)}
            </code>
            <button
              onClick={() => void onCopy()}
              aria-label="Copy invitation link"
              className="inline-flex items-center gap-1 rounded-sm border border-line px-2.5 py-2 text-2xs text-muted transition hover:bg-surface-2 hover:text-ink"
            >
              {copied ? (
                <CheckCircle2 className="h-3.5 w-3.5" />
              ) : (
                <Copy className="h-3.5 w-3.5" />
              )}
              {copied ? "Copied" : "Copy"}
            </button>
          </div>
          <p className="mt-2 text-2xs text-subtle">
            Send this to {issued.invited_email}. It cannot be retrieved again.
          </p>
        </section>
      ) : null}

      {isAdmin ? (
        <section className="mt-5 border border-line rounded-sm bg-surface p-5">
          <div className="flex items-baseline justify-between gap-3">
            <h2 className="font-serif text-base font-medium text-ink">Invite</h2>
            <span className="text-2xs text-subtle">Admin only</span>
          </div>
          <form onSubmit={onInvite} className="mt-3 flex flex-wrap items-end gap-3">
            <label className="flex flex-1 min-w-[14rem] flex-col gap-1.5">
              <span className="text-2xs text-muted">Email</span>
              <input
                type="email"
                required
                value={email}
                onChange={(e) => setEmail(e.target.value)}
                placeholder="teammate@company.com"
                autoComplete="off"
                className="rounded-sm border border-line bg-bg/60 px-3 py-2 text-sm text-ink outline-none focus:border-accent/50 placeholder:text-subtle"
              />
            </label>
            <label className="flex flex-col gap-1.5">
              <span className="text-2xs text-muted">Role</span>
              <select
                value={role}
                onChange={(e) => setRole(e.target.value as (typeof ROLES)[number])}
                className="rounded-sm border border-line bg-bg/60 px-3 py-2 text-sm text-ink outline-none focus:border-accent/50"
              >
                {ROLES.map((r) => (
                  <option key={r} value={r} className="bg-surface">
                    {r}
                  </option>
                ))}
              </select>
            </label>
            <button
              type="submit"
              disabled={inviting}
              className="inline-flex items-center gap-2 rounded-sm bg-accent px-3 py-2 text-sm font-medium text-white transition hover:bg-accent-hover disabled:opacity-50 disabled:cursor-not-allowed "
            >
              {inviting ? (
                <Loader2 className="h-3.5 w-3.5 animate-spin" />
              ) : (
                <UserPlus className="h-3.5 w-3.5" />
              )}
              {inviting ? "Creating…" : "Create invitation"}
            </button>
          </form>
        </section>
      ) : null}

      <div className="mt-5 flex items-center gap-2">
        <div className="flex items-center gap-2 flex-1 max-w-md rounded-sm border border-line bg-surface px-3 py-1.5 text-sm">
          <Search className="h-3.5 w-3.5 text-subtle" />
          <input
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            placeholder="Filter by name or email…"
            className="flex-1 bg-transparent outline-none placeholder:text-subtle text-ink"
          />
        </div>
        <span className="text-2xs text-subtle">
          {total === 0
            ? "No results"
            : `${(page - 1) * PAGE_SIZE + 1}–${Math.min(page * PAGE_SIZE, total)} of ${total}`}
        </span>
      </div>

      {orgErr ? (
        <div
          role="alert"
          className="mt-5 rounded-sm border border-danger/30 bg-danger/[0.06] px-4 py-3 text-sm text-danger"
        >
          Failed to load organizations: {orgErr}
        </div>
      ) : loading ? (
        <div className="mt-5 flex items-center gap-2 text-sm text-subtle">
          <Loader2 className="h-3.5 w-3.5 animate-spin" /> Loading members…
        </div>
      ) : err ? (
        <div
          role="alert"
          className="mt-5 rounded-sm border border-danger/30 bg-danger/[0.06] px-4 py-3 text-sm text-danger"
        >
          Failed to load members: {err}
        </div>
      ) : !activeOrg ? (
        <div className="mt-8 rounded-sm border border-line bg-surface-2 px-5 py-10 text-center">
          <Users className="h-6 w-6 text-subtle mx-auto" />
          <p className="mt-3 text-sm text-ink">No organization selected.</p>
          <p className="mt-1 text-2xs text-subtle">
            Your account is not a member of any organization yet.
          </p>
        </div>
      ) : members.length === 0 ? (
        <div className="mt-8 rounded-sm border border-line bg-surface-2 px-5 py-10 text-center">
          <Users className="h-6 w-6 text-subtle mx-auto" />
          <p className="mt-3 text-sm text-ink">
            {query ? "No members match that filter." : "No members in this organization."}
          </p>
          <p className="mt-1 text-2xs text-subtle">
            {query
              ? "Try a different name or email."
              : isAdmin
                ? "Use the invitation form above to add someone."
                : "An admin can add members."}
          </p>
        </div>
      ) : (
        <>
          <div className="mt-5 overflow-x-auto border border-line rounded-sm bg-surface">
                <table className="w-full text-left border-collapse">
                  <thead>
                    <tr className="border-b border-line">
                      <th scope="col" className="px-4 py-2.5 text-2xs uppercase tracking-[0.15em] text-subtle font-medium">Member</th>
                      <th scope="col" className="px-4 py-2.5 text-2xs uppercase tracking-[0.15em] text-subtle font-medium">Role</th>
                      <th scope="col" className="px-4 py-2.5 text-2xs uppercase tracking-[0.15em] text-subtle font-medium hidden sm:table-cell">Joined</th>
                      <th scope="col" className="px-4 py-2.5 text-2xs uppercase tracking-[0.15em] text-subtle font-medium text-right">Actions</th>
                    </tr>
                  </thead>
                  <tbody>
                    {members.map((m) => (
                      <tr key={m.user_id} className="border-b border-line last:border-b-0 hover:bg-surface-2/60">
                        <td className="px-4 py-3">
                          <div className="text-sm text-ink truncate">{m.full_name ?? m.email}</div>
                          {/* The email column would duplicate the name for members
                              who have one, so it carries the second line instead. */}
                          {m.full_name ? (
                            <div className="text-2xs text-subtle truncate">{m.email}</div>
                          ) : null}
                          <div className="text-2xs text-subtle sm:hidden">{formatDate(m.created_at)}</div>
                        </td>
                        <td className="px-4 py-3">
                          <RoleBadge role={m.role} />
                        </td>
                        <td className="px-4 py-3 font-mono text-2xs text-subtle whitespace-nowrap hidden sm:table-cell">
                          {formatDate(m.created_at)}
                        </td>
                        <td className="px-4 py-3 text-right">
                          {isAdmin ? (
                            <button
                              onClick={() => setConfirm(m)}
                              disabled={removingId === m.user_id}
                              aria-label={`Remove ${m.full_name ?? m.email}`}
                              className="inline-flex items-center rounded p-1.5 text-subtle hover:text-danger hover:bg-danger/10 disabled:opacity-50"
                            >
                              {removingId === m.user_id ? (
                                <Loader2 className="h-3.5 w-3.5 animate-spin" />
                              ) : (
                                <Trash2 className="h-3.5 w-3.5" />
                              )}
                            </button>
                          ) : null}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>

              {pageCount > 1 ? (
                <nav className="mt-4 flex items-center justify-between gap-4" aria-label="Pagination">
                  <span className="text-2xs text-subtle">
                    Page {page} of {pageCount}
                  </span>
                  <div className="flex items-center gap-1">
                    <button
                      onClick={() => setPage((n) => Math.max(1, n - 1))}
                      disabled={page <= 1}
                      className="rounded-sm border border-line bg-surface px-2.5 py-1 text-2xs text-muted hover:bg-surface-2 hover:text-ink disabled:opacity-40 disabled:cursor-not-allowed"
                    >
                      Previous
                    </button>
                    {pageWindow(page, pageCount).map((p, i) =>
                      p === null ? (
                        <span key={`gap-${i}`} className="px-1 text-2xs text-subtle">
                          …
                        </span>
                      ) : (
                        <button
                          key={p}
                          onClick={() => setPage(p)}
                          aria-current={p === page ? "page" : undefined}
                          className={`min-w-[1.75rem] rounded-sm border px-2 py-1 text-2xs ${
                            p === page
                              ? "border-accent bg-accent text-white"
                              : "border-line bg-surface text-muted hover:bg-surface-2 hover:text-ink"
                          }`}
                        >
                          {p}
                        </button>
                      ),
                    )}
                    <button
                      onClick={() => setPage((n) => Math.min(pageCount, n + 1))}
                      disabled={page >= pageCount}
                      className="rounded-sm border border-line bg-surface px-2.5 py-1 text-2xs text-muted hover:bg-surface-2 hover:text-ink disabled:opacity-40 disabled:cursor-not-allowed"
                    >
                      Next
                    </button>
                  </div>
                </nav>
              ) : null}
        </>
      )}

      {confirm ? (
        <div
          className="fixed inset-0 z-50 flex items-center justify-center bg-ink/20 px-4"
          role="dialog"
          aria-modal="true"
          aria-labelledby="confirm-remove-title"
          onClick={() => setConfirm(null)}
        >
          <div
            onClick={(e) => e.stopPropagation()}
            className="w-full max-w-sm rounded-sm border border-line-strong bg-surface p-5 shadow-lift"
          >
            <h2 id="confirm-remove-title" className="font-serif text-base font-medium text-ink">
              Remove access?
            </h2>
            <p className="mt-2 text-sm text-muted leading-relaxed">
              {confirm.full_name ?? confirm.email} will lose access to{" "}
              {activeOrg?.name ?? "this organization"}. Their account and any documents they
              uploaded are kept, and access can be restored with a new invitation.
            </p>
            <div className="mt-5 flex items-center justify-end gap-2">
              <button
                onClick={() => setConfirm(null)}
                className="rounded-sm border border-line bg-surface px-3 py-1.5 text-sm text-muted hover:bg-surface-2 hover:text-ink"
              >
                Cancel
              </button>
              <button
                onClick={() => void onRemove(confirm)}
                className="rounded-sm bg-accent px-3 py-1.5 text-sm font-medium text-white hover:bg-accent-hover"
              >
                Remove
              </button>
            </div>
          </div>
        </div>
      ) : null}
    </div>
  );
}
