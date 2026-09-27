"use client";

import { useCallback, useEffect, useState } from "react";
import {
  AlertCircle,
  BookMarked,
  CheckCircle2,
  Clock,
  History as HistoryIcon,
  Loader2,
  MessageSquare,
  ShieldCheck,
  X,
} from "lucide-react";
import {
  fetchInquiries,
  fetchInquiry,
  type InquiryDetailOut,
  type InquirySummaryOut,
  type InquiryUserOut,
} from "@/lib/api";
import { AnswerText } from "@/components/answer-text";
import { SourcesList } from "@/components/sources-list";
import { GroundingMeter } from "@/components/grounding-meter";
import { Card, CardBody } from "@/components/ui/card";

/** The server caps `limit` at 200; 50 is the product default for the list. */
const PAGE_LIMIT = 50;

function formatWhen(value: string | null): string {
  if (!value) return "—";
  const d = new Date(value);
  if (Number.isNaN(d.getTime())) return "—";
  return d.toLocaleString(undefined, {
    month: "short",
    day: "numeric",
    hour: "2-digit",
    minute: "2-digit",
  });
}

/** A departed author still gets a row; this is what it says instead of a name. */
function authorName(user: InquiryUserOut): string {
  if (user.full_name) return user.full_name;
  if (user.email) return user.email;
  return "Unknown user";
}

function statusStyle(status: string) {
  return status === "complete"
    ? "text-emerald-300/90 bg-emerald-500/10"
    : "text-rose-300/90 bg-rose-500/10";
}

export default function HistoryPage() {
  const [items, setItems] = useState<InquirySummaryOut[]>([]);
  const [loading, setLoading] = useState(true);
  const [err, setErr] = useState<string | null>(null);

  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [detail, setDetail] = useState<InquiryDetailOut | null>(null);
  const [detailLoading, setDetailLoading] = useState(false);
  const [detailErr, setDetailErr] = useState<string | null>(null);

  const load = useCallback(async () => {
    try {
      setItems(await fetchInquiries(PAGE_LIMIT));
      setErr(null);
    } catch (e) {
      setErr((e as Error).message);
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  // Re-fetch the open detail whenever the list reloads, so a stream that recorded
  // an inquiry while this page was open is reflected without a manual refresh.
  useEffect(() => {
    if (!selectedId) {
      setDetail(null);
      return;
    }
    let active = true;
    setDetailLoading(true);
    fetchInquiry(selectedId)
      .then((d) => {
        if (active) {
          setDetail(d);
          setDetailErr(null);
        }
      })
      .catch((e: Error) => {
        if (active) setDetailErr(e.message);
      })
      .finally(() => {
        if (active) setDetailLoading(false);
      });
    return () => {
      active = false;
    };
  }, [selectedId, items]);

  return (
    <div className="px-6 py-8 max-w-6xl mx-auto animate-slide-up">
      <div className="mb-1">
        <div className="text-2xs uppercase tracking-[0.18em] text-subtle">Inquiry log</div>
        <h1 className="font-serif text-3xl font-medium tracking-tight mt-1 text-zinc-50">
          History
        </h1>
        <p className="text-sm text-muted mt-2 max-w-lg">
          {loading ? "Loading" : `${items.length} recent`} questions asked in this
          organization, newest first. Every member can see the whole log, including
          answers that failed.
        </p>
      </div>

      {err ? (
        <div className="mt-5 rounded-md border border-rose-500/20 bg-rose-500/[0.06] px-4 py-3 text-sm text-rose-200">
          Failed to load the inquiry log: {err}
        </div>
      ) : loading ? (
        <div className="mt-5 flex items-center gap-2 text-sm text-subtle">
          <Loader2 className="h-3.5 w-3.5 animate-spin" /> Loading inquiries…
        </div>
      ) : items.length === 0 ? (
        <div className="mt-8 rounded-lg border border-white/[0.06] bg-surface/40 px-5 py-10 text-center">
          <HistoryIcon className="h-6 w-6 text-subtle mx-auto" />
          <p className="mt-3 text-sm text-zinc-200">No inquiries yet.</p>
          <p className="mt-1 text-2xs text-subtle">
            Ask a question in the Lab and it will be recorded here.
          </p>
        </div>
      ) : (
        <div className="mt-5 grid grid-cols-1 lg:grid-cols-[minmax(0,1fr)_minmax(0,1.2fr)] gap-6">
          <div className="space-y-2.5 min-w-0">
            {items.map((it) => {
              const selected = it.id === selectedId;
              return (
                <button
                  key={it.id}
                  onClick={() => setSelectedId(it.id)}
                  aria-current={selected}
                  className={`block w-full text-left rounded-lg border px-4 py-3.5 transition-colors ${
                    selected
                      ? "border-sienna-500/40 bg-sienna-500/[0.07]"
                      : "border-white/[0.06] bg-surface/60 hover:border-white/[0.12]"
                  }`}
                >
                  <div className="flex items-start justify-between gap-3 mb-1.5">
                    <span
                      className={`shrink-0 inline-block px-1.5 py-0.5 rounded font-mono text-2xs ${statusStyle(it.status)}`}
                    >
                      {it.status}
                    </span>
                    <span className="font-mono text-2xs text-subtle shrink-0">
                      {formatWhen(it.created_at)}
                    </span>
                  </div>

                  <p className="font-serif text-sm text-zinc-100 leading-snug line-clamp-2">
                    {it.query}
                  </p>

                  <div className="mt-2 flex flex-wrap items-center gap-x-3 gap-y-1 text-2xs text-subtle">
                    <span className="inline-flex items-center gap-1 truncate max-w-[12rem]">
                      <MessageSquare className="h-2.5 w-2.5" />
                      {authorName(it.user)}
                    </span>
                    {it.latency_ms !== null ? (
                      <span className="inline-flex items-center gap-1 font-mono">
                        <Clock className="h-2.5 w-2.5" />
                        {(it.latency_ms / 1000).toFixed(2)}s
                      </span>
                    ) : null}
                    <span className="inline-flex items-center gap-1 font-mono">
                      <BookMarked className="h-2.5 w-2.5" />
                      {it.source_count} sources
                    </span>
                    {it.grounding_count > 0 ? (
                      <span className="inline-flex items-center gap-1 font-mono">
                        <ShieldCheck className="h-2.5 w-2.5" />
                        {it.grounded_count}/{it.grounding_count} grounded
                      </span>
                    ) : null}
                  </div>
                </button>
              );
            })}
          </div>

          <div className="min-w-0">
            {!selectedId ? (
              <div className="rounded-lg border border-white/[0.06] bg-surface/40 px-5 py-12 text-center lg:sticky lg:top-20">
                <MessageSquare className="h-6 w-6 text-subtle mx-auto" />
                <p className="mt-3 text-sm text-zinc-200">Select an inquiry.</p>
                <p className="mt-1 text-2xs text-subtle">
                  The full answer, its sources and its grounding breakdown appear here.
                </p>
              </div>
            ) : detailLoading && !detail ? (
              <div className="flex items-center gap-2 text-sm text-subtle">
                <Loader2 className="h-3.5 w-3.5 animate-spin" /> Loading inquiry…
              </div>
            ) : detailErr ? (
              <div className="rounded-md border border-rose-500/20 bg-rose-500/[0.06] px-4 py-3 text-sm text-rose-200">
                Failed to load this inquiry: {detailErr}
              </div>
            ) : detail ? (
              <InquiryDetail detail={detail} onClose={() => setSelectedId(null)} />
            ) : null}
          </div>
        </div>
      )}
    </div>
  );
}

function InquiryDetail({
  detail,
  onClose,
}: {
  detail: InquiryDetailOut;
  onClose: () => void;
}) {
  const failed = detail.status !== "complete";
  const groundedPct =
    detail.grounding_count === 0
      ? null
      : (detail.grounded_count / detail.grounding_count) * 100;

  return (
    <div className="space-y-4">
      <div className="border-l-2 border-sienna-500/40 pl-4 py-1">
        <div className="flex items-start justify-between gap-3 mb-1">
          <div className="text-2xs uppercase tracking-[0.15em] text-subtle">Inquiry</div>
          <button
            onClick={onClose}
            aria-label="Close inquiry"
            className="shrink-0 inline-flex items-center gap-1 rounded px-1.5 py-0.5 text-2xs text-subtle hover:text-zinc-200 hover:bg-white/[0.05]"
          >
            <X className="h-3 w-3" />
            Close
          </button>
        </div>
        <div className="font-serif text-lg text-zinc-100 leading-snug">{detail.query}</div>
      </div>

      <div className="flex flex-wrap items-center gap-x-4 gap-y-1 text-2xs text-subtle">
        <span
          className={`inline-block px-1.5 py-0.5 rounded font-mono ${statusStyle(detail.status)}`}
        >
          {detail.status}
        </span>
        <span className="inline-flex items-center gap-1">
          <MessageSquare className="h-2.5 w-2.5" />
          {authorName(detail.user)}
        </span>
        <span className="font-mono">{formatWhen(detail.created_at)}</span>
        {detail.latency_ms !== null ? (
          <span className="inline-flex items-center gap-1 font-mono">
            <Clock className="h-2.5 w-2.5" />
            {(detail.latency_ms / 1000).toFixed(2)}s
          </span>
        ) : null}
        {detail.model ? <span className="font-mono">{detail.model}</span> : null}
        <span className="font-mono">top-k {detail.top_k}</span>
      </div>

      {failed ? (
        <div className="rounded-md border border-rose-500/20 bg-rose-500/[0.06] px-3 py-2.5 text-xs text-rose-200">
          <div className="flex items-start gap-2">
            <AlertCircle className="h-3.5 w-3.5 mt-px shrink-0" />
            <div className="min-w-0">
              <p>This inquiry did not complete.</p>
              {detail.error ? (
                <p className="mt-1 font-mono text-2xs break-words text-rose-300/90">
                  {detail.error}
                </p>
              ) : null}
            </div>
          </div>
        </div>
      ) : null}

      {detail.answer ? (
        <Card>
          <CardBody className="space-y-3">
            <div className="flex items-center gap-2 text-2xs uppercase tracking-[0.15em] text-subtle">
              <CheckCircle2 className="h-3 w-3 text-sienna-400" />
              Answer
            </div>
            <div className="font-serif text-[15.5px] leading-[1.75] text-zinc-100">
              <AnswerText text={detail.answer} citations={detail.citations} />
            </div>
            <div className="flex flex-wrap items-center gap-x-4 gap-y-1 pt-3 border-t border-white/[0.06] text-2xs text-subtle">
              {groundedPct !== null ? (
                <span className="inline-flex items-center gap-1 text-emerald-300">
                  <ShieldCheck className="h-3 w-3" />
                  {detail.grounded_count}/{detail.grounding_count} claims grounded
                  <span className="text-subtle">({groundedPct.toFixed(0)}%)</span>
                </span>
              ) : null}
              <span className="inline-flex items-center gap-1">
                <BookMarked className="h-3 w-3" /> {detail.sources.length} sources
              </span>
            </div>
          </CardBody>
          {detail.grounding.length > 0 ? (
            <details className="border-t border-white/[0.06] px-5 py-3 text-2xs text-subtle">
              <summary className="cursor-pointer hover:text-zinc-200 inline-flex items-center gap-1">
                Per-claim grounding breakdown
              </summary>
              <div className="mt-3">
                <GroundingMeter scores={detail.grounding} />
              </div>
            </details>
          ) : null}
        </Card>
      ) : failed ? null : (
        <div className="rounded-lg border border-white/[0.06] bg-surface/60 px-5 py-6 text-2xs text-subtle text-center">
          No answer was recorded for this inquiry.
        </div>
      )}

      <SourcesList chunks={detail.sources} />
    </div>
  );
}
