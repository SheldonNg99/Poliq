"use client";

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  BookOpen,
  ExternalLink,
  Search,
  Upload,
  FileText,
  Layers,
  Plus,
  Loader2,
  Trash2,
  AlertCircle,
  CheckCircle2,
  Clock,
} from "lucide-react";
import {
  deletePaper,
  fetchMyOrgs,
  fetchPapers,
  uploadPaper,
  type ActiveOrgOut,
  type PaperOut,
  type UploadProgress,
} from "@/lib/api";

/** Ingestion is synchronous, so cap the wait; the server owns the real work. */
const UPLOAD_TIMEOUT_MS = 180_000;

const STATUS_STYLES: Record<string, { label: string; className: string }> = {
  ready: { label: "ready", className: "text-emerald-300/90 bg-emerald-500/10" },
  pending: { label: "pending", className: "text-amber-300/90 bg-amber-500/10" },
  processing: { label: "processing", className: "text-sienna-300/90 bg-sienna-500/10" },
  failed: { label: "failed", className: "text-rose-300/90 bg-rose-500/10" },
};

function formatDate(value: string | null): string {
  if (!value) return "—";
  const d = new Date(value);
  return Number.isNaN(d.getTime()) ? "—" : d.toLocaleDateString(undefined, { month: "short", day: "numeric", year: "numeric" });
}

/** Chunks have no arXiv id, so fall back to the filename for a stable identity. */
function sourceLabel(p: PaperOut): string {
  if (p.arxiv_id) return `arXiv:${p.arxiv_id}`;
  return p.filename ?? "upload";
}

export default function LibraryPage() {
  const [papers, setPapers] = useState<PaperOut[]>([]);
  const [org, setOrg] = useState<ActiveOrgOut | null>(null);
  const [loading, setLoading] = useState(true);
  const [err, setErr] = useState<string | null>(null);
  const [query, setQuery] = useState("");

  const [dragging, setDragging] = useState(false);
  const [uploading, setUploading] = useState(false);
  const [progress, setProgress] = useState<UploadProgress | null>(null);
  const [notice, setNotice] = useState<{ kind: "ok" | "err"; text: string } | null>(null);
  const [deletingId, setDeletingId] = useState<string | null>(null);
  const fileInput = useRef<HTMLInputElement>(null);

  // The role in the *active* organization, not `users.role`. An admin who is only
  // a member of the org they switched into must not see upload or delete, which is
  // also what the API enforces, so gating on the account role would only widen the
  // UI beyond what the server permits.
  const isAdmin = org?.role === "admin";

  const load = useCallback(async () => {
    try {
      setPapers(await fetchPapers());
      setErr(null);
    } catch (e) {
      setErr((e as Error).message);
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void load();
    // A failed lookup leaves `org` null, which hides the privileged controls. That
    // is the safe direction to fail: the API would reject the write anyway.
    fetchMyOrgs()
      .then((o) => setOrg(o.find((x) => x.is_active) ?? null))
      .catch(() => setOrg(null));
  }, [load]);

  const totalChunks = useMemo(() => papers.reduce((s, p) => s + p.chunk_count, 0), [papers]);

  const visible = useMemo(() => {
    const q = query.trim().toLowerCase();
    if (!q) return papers;
    return papers.filter((p) =>
      [p.title, p.authors, p.arxiv_id, p.filename, p.primary_category]
        .filter((v): v is string => Boolean(v))
        .some((v) => v.toLowerCase().includes(q)),
    );
  }, [papers, query]);

  async function onFiles(files: FileList | null) {
    const file = files?.[0];
    if (!file) return;
    setNotice(null);
    setUploading(true);
    setProgress({ loaded: 0, total: file.size, pct: 0 });
    try {
      // The server streams in the bytes, extracts text, and embeds the chunks
      // before it responds, so 100% uploaded does not mean done.
      const created = await uploadPaper(file, setProgress);
      setNotice({ kind: "ok", text: `Indexed "${created.title}" into ${created.chunk_count} chunks.` });
      await load();
    } catch (e) {
      setNotice({ kind: "err", text: (e as Error).message });
      // A rejected upload is still a row in the library, so refresh either way.
      await load();
    } finally {
      setUploading(false);
      setProgress(null);
      if (fileInput.current) fileInput.current.value = "";
    }
  }

  async function onDelete(p: PaperOut) {
    if (!window.confirm(`Delete "${p.title}"? Its stored file and chunks are removed too.`)) return;
    setDeletingId(p.id);
    setNotice(null);
    try {
      await deletePaper(p.id);
      setNotice({ kind: "ok", text: `Deleted "${p.title}".` });
      await load();
    } catch (e) {
      setNotice({ kind: "err", text: (e as Error).message });
    } finally {
      setDeletingId(null);
    }
  }

  return (
    <div className="px-6 py-8 max-w-6xl mx-auto animate-slide-up">
      <div className="flex items-end justify-between gap-4 mb-1">
        <div>
          <div className="text-2xs uppercase tracking-[0.18em] text-subtle">Corpus</div>
          <h1 className="font-serif text-3xl font-medium tracking-tight mt-1 text-zinc-50">Library</h1>
          <p className="text-sm text-muted mt-2 max-w-lg">
            {loading ? "Loading" : `${papers.length} documents · ${totalChunks} chunks`} in{" "}
            {org?.name ?? "your organization"}. Uploaded PDFs are chunked and embedded the
            same way as the arXiv seed corpus, so they are immediately searchable.
          </p>
        </div>
        {isAdmin ? (
          <button
            onClick={() => fileInput.current?.click()}
            disabled={uploading}
            className="inline-flex items-center gap-2 rounded-md bg-sienna-500 text-white px-3 py-1.5 text-sm font-medium hover:bg-sienna-400 shadow-glow disabled:opacity-50 disabled:cursor-not-allowed"
          >
            {uploading ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <Plus className="h-3.5 w-3.5" />}
            {uploading ? "Indexing…" : "Upload PDF"}
          </button>
        ) : null}
      </div>

      {isAdmin ? (
        <div
          onDragOver={(e) => {
            e.preventDefault();
            setDragging(true);
          }}
          onDragLeave={() => setDragging(false)}
          onDrop={(e) => {
            e.preventDefault();
            setDragging(false);
            void onFiles(e.dataTransfer.files);
          }}
          onClick={() => !uploading && fileInput.current?.click()}
          className={`mt-5 rounded-lg border border-dashed px-5 py-6 transition-colors cursor-pointer ${
            dragging
              ? "border-sienna-400/60 bg-sienna-500/[0.07]"
              : "border-white/[0.08] bg-surface/40 hover:border-white/[0.16]"
          } ${uploading ? "pointer-events-none opacity-70" : ""}`}
        >
          <input
            ref={fileInput}
            type="file"
            accept="application/pdf,.pdf"
            className="hidden"
            onChange={(e) => void onFiles(e.target.files)}
          />
          <div className="flex items-center gap-3">
            <Upload className="h-4 w-4 text-sienna-400 shrink-0" />
            <div className="min-w-0 flex-1">
              <p className="text-sm text-zinc-100">
                {uploading ? "Extracting text and embedding chunks…" : "Drop a PDF here, or click to browse"}
              </p>
              <p className="text-2xs text-subtle mt-0.5">
                PDF only, up to 25 MB. Scanned documents without a text layer are rejected.
              </p>
            </div>
            {uploading && progress ? (
              <div className="w-40 shrink-0">
                <div className="h-1 rounded-full bg-white/[0.08] overflow-hidden">
                  <div
                    className="h-full bg-sienna-500 transition-[width]"
                    style={{ width: `${progress.pct ?? 100}%` }}
                  />
                </div>
                <div className="mt-1 text-right font-mono text-2xs text-subtle">
                  {progress.pct !== null && progress.pct < 100 ? `${progress.pct}% sent` : "indexing"}
                </div>
              </div>
            ) : null}
          </div>
        </div>
      ) : null}

      {notice ? (
        <div
          className={`mt-4 flex items-start gap-2 rounded-md border px-3 py-2 text-xs ${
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

      <div className="mt-5 flex items-center gap-2">
        <div className="flex items-center gap-2 flex-1 max-w-md rounded-md border border-white/[0.08] bg-surface/60 px-3 py-1.5 text-sm">
          <Search className="h-3.5 w-3.5 text-subtle" />
          <input
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            placeholder="Filter by title, author, arXiv ID, filename…"
            className="flex-1 bg-transparent outline-none placeholder:text-subtle text-zinc-100"
          />
        </div>
        <span className="text-2xs text-subtle">
          {visible.length === papers.length
            ? `${papers.length} shown`
            : `${visible.length} of ${papers.length} shown`}
        </span>
      </div>

      {err ? (
        <div className="mt-5 rounded-md border border-rose-500/20 bg-rose-500/[0.06] px-4 py-3 text-sm text-rose-200">
          Failed to load the library: {err}
        </div>
      ) : loading ? (
        <div className="mt-5 flex items-center gap-2 text-sm text-subtle">
          <Loader2 className="h-3.5 w-3.5 animate-spin" /> Loading documents…
        </div>
      ) : visible.length === 0 ? (
        <div className="mt-8 rounded-lg border border-white/[0.06] bg-surface/40 px-5 py-10 text-center">
          <BookOpen className="h-6 w-6 text-subtle mx-auto" />
          <p className="mt-3 text-sm text-zinc-200">
            {query ? "No documents match that filter." : "No documents in this library yet."}
          </p>
          <p className="mt-1 text-2xs text-subtle">
            {query
              ? "Try a different title, author, or arXiv ID."
              : isAdmin
                ? "Upload a PDF above to index it for this organization."
                : "An admin can upload PDFs for this organization."}
          </p>
        </div>
      ) : (
        <div className="mt-5 grid grid-cols-1 md:grid-cols-2 gap-3">
          {visible.map((p) => {
            const status = STATUS_STYLES[p.status] ?? { label: p.status, className: "text-subtle bg-white/[0.05]" };
            const href = p.arxiv_id ? `https://arxiv.org/abs/${p.arxiv_id}` : null;
            return (
              <article
                key={p.id}
                className="rounded-lg border border-white/[0.06] bg-surface/60 p-5 hover:border-white/[0.12] transition-colors"
              >
                <div className="flex items-start justify-between gap-3 mb-1">
                  {href ? (
                    <a
                      href={href}
                      target="_blank"
                      rel="noreferrer"
                      className="font-mono text-2xs text-sienna-300/90 hover:text-sienna-300 inline-flex items-center gap-1"
                    >
                      arXiv:{p.arxiv_id} <ExternalLink className="h-2.5 w-2.5" />
                    </a>
                  ) : (
                    <span className="font-mono text-2xs text-subtle inline-flex items-center gap-1">
                      <FileText className="h-2.5 w-2.5" />
                      {p.filename}
                    </span>
                  )}
                  <div className="flex items-center gap-1.5 shrink-0">
                    <span className={`inline-block px-1.5 py-0.5 rounded font-mono text-2xs ${status.className}`}>
                      {status.label}
                    </span>
                    <span className="font-mono text-2xs text-subtle">{formatDate(p.published_at ?? p.created_at)}</span>
                  </div>
                </div>

                <h3 className="font-serif text-base font-medium tracking-tight text-zinc-50 leading-snug mb-1.5">
                  {p.title}
                </h3>

                {p.authors || p.primary_category ? (
                  <p className="text-2xs italic text-muted mb-3">
                    {p.authors ?? "—"}
                    {p.primary_category ? (
                      <>
                        {" · "}
                        <span className="not-italic font-mono text-subtle">{p.primary_category}</span>
                      </>
                    ) : null}
                  </p>
                ) : null}

                {p.abstract ? (
                  <p className="text-xs text-zinc-300 leading-relaxed line-clamp-3">{p.abstract}</p>
                ) : (
                  <p className="text-xs text-subtle leading-relaxed">
                    {p.status === "failed"
                      ? "This document could not be indexed. It is kept so you can see the failure, but nothing was embedded."
                      : "No abstract. Text extracted from the uploaded PDF."}
                  </p>
                )}

                <div className="mt-3 pt-3 border-t border-white/[0.04] flex items-center justify-between text-2xs">
                  <div className="flex items-center gap-3 text-subtle">
                    <span className="inline-flex items-center gap-1">
                      <Layers className="h-2.5 w-2.5" /> {p.chunk_count} chunks
                    </span>
                    {p.visibility === "sensitive" ? (
                      <span className="inline-flex items-center gap-1 text-amber-300/80">
                        <Clock className="h-2.5 w-2.5" /> sensitive
                      </span>
                    ) : null}
                    <span className="font-mono truncate max-w-[14rem]">{sourceLabel(p)}</span>
                  </div>
                  {isAdmin ? (
                    <button
                      onClick={() => void onDelete(p)}
                      disabled={deletingId === p.id}
                      aria-label={`Delete ${p.title}`}
                      className="inline-flex items-center gap-1 rounded px-1.5 py-0.5 text-subtle hover:text-rose-300 hover:bg-rose-500/10 disabled:opacity-50"
                    >
                      {deletingId === p.id ? (
                        <Loader2 className="h-2.5 w-2.5 animate-spin" />
                      ) : (
                        <Trash2 className="h-2.5 w-2.5" />
                      )}
                      Delete
                    </button>
                  ) : null}
                </div>
              </article>
            );
          })}
        </div>
      )}
    </div>
  );
}
