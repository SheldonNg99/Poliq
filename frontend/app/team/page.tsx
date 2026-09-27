"use client";

import { useCallback, useEffect, useState } from "react";
import {
  AlertCircle,
  CheckCircle2,
  Copy,
  Loader2,
  Shield,
  UserPlus,
  Users,
} from "lucide-react";
import {
  createInvite,
  fetchMembers,
  fetchMyOrgs,
  type ActiveOrgOut,
  type InviteOut,
  type MemberOut,
} from "@/lib/api";
import { Card, CardBody, CardHeader } from "@/components/ui/card";

/** Mirrors the server's `ck_invitations_role` constraint. */
const ROLES = ["member", "admin"] as const;

function formatDate(value: string): string {
  const d = new Date(value);
  return Number.isNaN(d.getTime())
    ? "—"
    : d.toLocaleDateString(undefined, { month: "short", day: "numeric", year: "numeric" });
}

function RoleBadge({ role }: { role: string }) {
  const admin = role === "admin";
  return (
    <span
      className={`inline-block px-1.5 py-0.5 rounded font-mono text-2xs ${
        admin ? "text-sienna-300/90 bg-sienna-500/10" : "text-subtle bg-white/[0.05]"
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
  const [loading, setLoading] = useState(true);
  const [err, setErr] = useState<string | null>(null);

  const [email, setEmail] = useState("");
  const [role, setRole] = useState<(typeof ROLES)[number]>("member");
  const [inviting, setInviting] = useState(false);
  const [notice, setNotice] = useState<{ kind: "ok" | "err"; text: string } | null>(null);
  const [issued, setIssued] = useState<InviteOut | null>(null);
  const [copied, setCopied] = useState(false);

  const activeOrg = orgs?.find((o) => o.is_active) ?? null;
  // The membership role, not `users.role`: an admin of another org is only a
  // plain member here, and gating on the account role would grant cross-org invite.
  const isAdmin = activeOrg?.role === "admin";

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
    fetchMembers(activeOrg.id)
      .then((m) => {
        if (alive) {
          setMembers(m);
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
  }, [activeOrg]);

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
    <div className="px-6 py-8 max-w-4xl mx-auto animate-slide-up">
      <div className="mb-5">
        <div className="text-2xs uppercase tracking-[0.18em] text-subtle">Access</div>
        <h1 className="font-serif text-3xl font-medium tracking-tight mt-1 text-zinc-50">Team</h1>
        <p className="text-sm text-muted mt-2 max-w-lg">
          {activeOrg
            ? `${members.length} ${members.length === 1 ? "member" : "members"} in ${activeOrg.name}.`
            : "Members of the selected organization."}
          {" "}Roles apply to this organization only, so they change with the switcher.
        </p>
      </div>

      {notice ? (
        <div
          className={`mb-4 flex items-start gap-2 rounded-md border px-3 py-2 text-xs ${
            notice.kind === "ok"
              ? "border-emerald-500/20 bg-emerald-500/[0.06] text-emerald-200"
              : "border-rose-500/20 bg-rose-500/[0.06] text-rose-200"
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
        <Card className="mb-4">
          <CardHeader
            title="Invitation link"
            subtitle={`Expires ${formatDate(issued.expires_at)} · single use`}
          />
          <CardBody>
            <div className="flex items-center gap-2">
              <code className="flex-1 min-w-0 truncate rounded-md border border-white/[0.06] bg-bg/60 px-3 py-2 font-mono text-2xs text-zinc-100">
                {inviteLink(issued.token)}
              </code>
              <button
                onClick={() => void onCopy()}
                aria-label="Copy invitation link"
                className="inline-flex items-center gap-1 rounded-md border border-white/[0.08] px-2.5 py-2 text-2xs text-muted transition hover:bg-white/[0.05] hover:text-zinc-100"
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
          </CardBody>
        </Card>
      ) : null}

      {isAdmin ? (
        <Card className="mb-4">
          <CardHeader title="Invite" subtitle="Admin only" />
          <CardBody>
            <form onSubmit={onInvite} className="flex flex-wrap items-end gap-3">
              <label className="flex flex-1 min-w-[14rem] flex-col gap-1.5">
                <span className="text-2xs text-muted">Email</span>
                <input
                  type="email"
                  required
                  value={email}
                  onChange={(e) => setEmail(e.target.value)}
                  placeholder="teammate@company.com"
                  autoComplete="off"
                  className="rounded-md border border-white/[0.06] bg-bg/60 px-3 py-2 text-sm text-zinc-100 outline-none focus:border-sienna-500/50 placeholder:text-subtle"
                />
              </label>
              <label className="flex flex-col gap-1.5">
                <span className="text-2xs text-muted">Role</span>
                <select
                  value={role}
                  onChange={(e) => setRole(e.target.value as (typeof ROLES)[number])}
                  className="rounded-md border border-white/[0.06] bg-bg/60 px-3 py-2 text-sm text-zinc-100 outline-none focus:border-sienna-500/50"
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
                className="inline-flex items-center gap-2 rounded-md bg-sienna-500 px-3 py-2 text-sm font-medium text-white transition hover:bg-sienna-400 disabled:opacity-50 disabled:cursor-not-allowed shadow-glow"
              >
                {inviting ? (
                  <Loader2 className="h-3.5 w-3.5 animate-spin" />
                ) : (
                  <UserPlus className="h-3.5 w-3.5" />
                )}
                {inviting ? "Creating…" : "Create invitation"}
              </button>
            </form>
          </CardBody>
        </Card>
      ) : null}

      <Card>
        <CardHeader
          title="Members"
          subtitle={activeOrg ? activeOrg.name : undefined}
          action={
            isAdmin ? (
              <span
                title="You can invite"
                className="inline-flex items-center gap-1 font-mono text-2xs text-sienna-300/90"
              >
                <Shield className="h-3 w-3" /> admin
              </span>
            ) : null
          }
        />
        <CardBody>
          {orgErr ? (
            <div
              role="alert"
              className="rounded-md border border-rose-500/20 bg-rose-500/[0.06] px-4 py-3 text-sm text-rose-200"
            >
              Failed to load organizations: {orgErr}
            </div>
          ) : loading ? (
            <div className="flex items-center gap-2 text-sm text-subtle">
              <Loader2 className="h-3.5 w-3.5 animate-spin" /> Loading members…
            </div>
          ) : err ? (
            <div
              role="alert"
              className="rounded-md border border-rose-500/20 bg-rose-500/[0.06] px-4 py-3 text-sm text-rose-200"
            >
              Failed to load members: {err}
            </div>
          ) : !activeOrg ? (
            <div className="py-6 text-center">
              <Users className="h-6 w-6 text-subtle mx-auto" />
              <p className="mt-3 text-sm text-zinc-200">No organization selected.</p>
              <p className="mt-1 text-2xs text-subtle">
                Your account is not a member of any organization yet.
              </p>
            </div>
          ) : members.length === 0 ? (
            <div className="py-6 text-center">
              <Users className="h-6 w-6 text-subtle mx-auto" />
              <p className="mt-3 text-sm text-zinc-200">No members in this organization.</p>
              <p className="mt-1 text-2xs text-subtle">
                {isAdmin
                  ? "Use the invitation form above to add someone."
                  : "An admin can add members."}
              </p>
            </div>
          ) : (
            <ul className="divide-y divide-white/[0.04]">
              {members.map((m) => (
                <li key={m.user_id} className="flex items-center gap-3 py-2.5 first:pt-0 last:pb-0">
                  <div className="min-w-0 flex-1">
                    <p className="text-sm text-zinc-100 truncate">
                      {m.full_name ?? m.email}
                    </p>
                    <p className="text-2xs text-subtle truncate">{m.email}</p>
                  </div>
                  <RoleBadge role={m.role} />
                  <span className="shrink-0 font-mono text-2xs text-subtle">
                    {formatDate(m.created_at)}
                  </span>
                </li>
              ))}
            </ul>
          )}
        </CardBody>
      </Card>
    </div>
  );
}
