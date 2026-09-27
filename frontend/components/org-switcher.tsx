"use client";

import { useEffect, useState, type ReactNode } from "react";
import * as Popover from "@radix-ui/react-popover";
import { clsx } from "clsx";
import {
  AlertCircle,
  Building2,
  Check,
  ChevronsUpDown,
  Loader2,
  User as UserIcon,
} from "lucide-react";
import { fetchMyOrgs, switchOrg, type ActiveOrgOut, type UserOut } from "@/lib/api";

type Props = {
  /**
   * Labels the header while `GET /orgs` is in flight, and is the fallback when
   * the call fails, so the user block is never blank for a signed-in user.
   */
  user: UserOut | null;
  /** Called once the server confirms a switch, so the shell can refetch its data. */
  onSwitched: () => void;
};

/** The role is the authority in that org, not an account-wide flag. */
function RoleChip({ role, className }: { role: string; className?: string }) {
  return (
    <span className={clsx("font-mono text-2xs text-subtle", className)}>{role}</span>
  );
}

function StaticLabel({ icon, label, title }: { icon: ReactNode; label: string; title?: string }) {
  return (
    <span
      title={title}
      className="hidden sm:inline-flex items-center gap-1.5 text-2xs text-muted"
    >
      {icon}
      {label}
    </span>
  );
}

export function OrgSwitcher({ user, onSwitched }: Props) {
  const [orgs, setOrgs] = useState<ActiveOrgOut[] | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [switchingId, setSwitchingId] = useState<string | null>(null);
  const [open, setOpen] = useState(false);

  useEffect(() => {
    let active = true;
    fetchMyOrgs()
      .then((o) => {
        if (active) setOrgs(o);
      })
      .catch((e: Error) => {
        if (active) setErr(e.message);
      });
    return () => {
      active = false;
    };
  }, []);

  const activeOrg = orgs?.find((o) => o.is_active) ?? null;

  async function onPick(orgId: string) {
    if (switchingId) return;
    setSwitchingId(orgId);
    setErr(null);
    try {
      const next = await switchOrg(orgId);
      // Re-read the selection from the response rather than assuming it, so the
      // header can never claim an org the server did not actually select.
      setOrgs((prev) => prev?.map((o) => ({ ...o, is_active: o.id === next.id })) ?? prev);
      setOpen(false);
      onSwitched();
    } catch (e) {
      setErr((e as Error).message);
    } finally {
      setSwitchingId(null);
    }
  }

  // Nothing to switch between: keep the original single-org header, which is
  // also what an unauthenticated visitor sees.
  if (!user) return null;

  if (err && !orgs) {
    return <StaticLabel icon={<UserIcon className="h-3 w-3" />} label={user.organization.slug} title={user.email} />;
  }

  if (orgs === null) {
    return (
      <StaticLabel
        icon={<Loader2 className="h-3 w-3 animate-spin" />}
        label={user.organization.slug}
        title={user.email}
      />
    );
  }

  const fallback = <StaticLabel icon={<Building2 className="h-3 w-3" />} label={activeOrg?.name ?? user.organization.name} title={user.email} />;

  // One membership needs no switch call: the server falls back to the home org
  // on its own, so a dropdown here would offer exactly one dead-end choice.
  if (orgs.length <= 1) return fallback;

  return (
    <Popover.Root open={open} onOpenChange={setOpen}>
      <Popover.Trigger asChild>
        <button
          title={user.email}
          aria-label={`Organization: ${activeOrg?.name ?? "none selected"}. Switch organization`}
          className="hidden sm:inline-flex items-center gap-1.5 rounded-md px-2 py-1 text-2xs text-muted transition hover:bg-white/[0.05] hover:text-zinc-100"
        >
          <Building2 className="h-3 w-3" />
          {activeOrg?.name ?? "Select organization"}
          <ChevronsUpDown className="h-3 w-3 text-subtle" />
        </button>
      </Popover.Trigger>
      <Popover.Portal>
        <Popover.Content
          sideOffset={6}
          align="end"
          className="z-50 w-64 rounded-lg border border-white/[0.06] bg-surface p-1 shadow-glow"
        >
          <div className="px-2.5 py-1.5 text-2xs uppercase tracking-[0.18em] text-subtle">
            Organizations
          </div>
          {orgs.map((o) => {
            const selected = o.is_active;
            return (
              <button
                key={o.id}
                onClick={() => void onPick(o.id)}
                disabled={switchingId !== null}
                role="menuitem"
                aria-current={selected}
                className={clsx(
                  "flex w-full items-center gap-2 rounded-md px-2.5 py-1.5 text-left text-sm transition-colors",
                  "disabled:opacity-60",
                  selected
                    ? "text-zinc-50 bg-white/[0.05]"
                    : "text-muted hover:bg-white/[0.03] hover:text-zinc-100",
                )}
              >
                {switchingId === o.id ? (
                  <Loader2 className="h-3.5 w-3.5 shrink-0 animate-spin" />
                ) : selected ? (
                  <Check className="h-3.5 w-3.5 shrink-0 text-sienna-400" />
                ) : (
                  <Building2 className="h-3.5 w-3.5 shrink-0 text-subtle" />
                )}
                <span className="min-w-0 flex-1 truncate">{o.name}</span>
                <RoleChip role={o.role} className="shrink-0" />
              </button>
            );
          })}
          {err ? (
            <div
              role="alert"
              className="mt-1 flex items-start gap-1.5 rounded-md border border-rose-500/20 bg-rose-500/[0.06] px-2.5 py-1.5 text-2xs text-rose-200"
            >
              <AlertCircle className="mt-px h-3 w-3 shrink-0" />
              <span>{err}</span>
            </div>
          ) : null}
        </Popover.Content>
      </Popover.Portal>
    </Popover.Root>
  );
}
