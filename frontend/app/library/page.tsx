"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import {
  BookOpen,
  ExternalLink,
  Search,
  Upload,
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

/** Must match the server's default so the first page is not silently truncated. */
const PAGE_SIZE = 20;

/** Typing should not fire a query per keystroke. */
const SEARCH_DEBOUNCE_MS = 300;

/** Pages shown either side of the current one before collapsing to an ellipsis. */
const PAGE_WINDOW = 1;

const STATUS_STYLES: Record<string, { label: string; className: string }> = {
  ready: { label: "ready", className: "text-success bg-success/10" },
  pending: { label: "pending", className: "text-warning/90 bg-warning/10" },
  processing: { label: "processing", className: "text-accent bg-accent-soft" },
  failed: { label: "failed", className: "text-danger bg-danger/10" },
};

function formatDate(value: string | null): string {
  if (!value) return "—";
  const d = new Date(value);
  return Number.isNaN(d.getTime()) ? "—" : d.toLocaleDateString(undefined, { month: "short", day: "numeric", year: "numeric" });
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

export default function LibraryPage() {
  const [papers, setPapers] = useState<PaperOut[]>([]);
  const [total, setTotal] = useState(0);
  const [page, setPage] = useState(1);
  const [org, setOrg] = useState<ActiveOrgOut | null>(null);
  const [loading, setLoading] = useState(true);
  const [err, setErr] = useState<string | null>(null);
  const [query, setQuery] = useState("");
  const [search, setSearch] = useState("");

  const [dragging, setDragging] = useState(false);
  const [uploading, setUploading] = useState(false);
  const [progress, setProgress] = useState<UploadProgress | null>(null);
  const [notice, setNotice] = useState<{ kind: "ok" | "err"; text: string } | null>(null);
  const [deletingId, setDeletingId] = useState<string | null>(null);
  const [confirm, setConfirm] = useState<PaperOut | null>(null);
  const fileInput = useRef<HTMLInputElement>(null);

  // The role in the *active* organization, not `users.role`. An admin who is only
  // a member of the org they switched into must not see upload or delete, which is
  // also what the API enforces, so gating on the account role would only widen the
  // UI beyond what the server permits.
  const isAdmin = org?.role === "admin";

  const pageCount = Math.max(1, Math.ceil(total / PAGE_SIZE));

  const load = useCallback(async () => {
    setErr(null);
    try {
      const res = await fetchPapers({
        limit: PAGE_SIZE,
        offset: (page - 1) * PAGE_SIZE,
        q: search,
      });
      setPapers(res.items);
      setTotal(res.total);
    } catch (e) {
      setErr((e as Error).message);
    } finally {
      setLoading(false);
    }
  }, [page, search]);

  useEffect(() => {
    void load();
    // A failed lookup leaves `org` null, which hides the privileged controls. That
    // is the safe direction to fail: the API would reject the write anyway.
    fetchMyOrgs()
      .then((o) => setOrg(o.find((x) => x.is_active) ?? null))
      .catch(() => setOrg(null));
  }, [load]);

  // Debounce the filter, and drop back to the first page: the old offset belongs
  // to the previous result set and would otherwise land on an empty page.
  useEffect(() => {
    const t = setTimeout(() => {
      setSearch(query.trim());
      setPage(1);
    }, SEARCH_DEBOUNCE_MS);
    return () => clearTimeout(t);
  }, [query]);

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
      // A new document sorts to the top, so show the first page rather than
      // leaving the reader on a page that has shifted underneath them.
      setPage(1);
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
    setConfirm(null);
    setDeletingId(p.id);
    setNotice(null);
    // Removing the only row on this page pulls the next page into this offset, so
    // step back instead of showing the reader an empty table.
    const lastOnPage = papers.length === 1 && page > 1;
    try {
      await deletePaper(p.id);
      setNotice({ kind: "ok", text: `Deleted "${p.title}".` });
      if (lastOnPage) setPage((n) => Math.max(1, n - 1));
      else await load();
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
          <h1 className="font-serif text-3xl font-medium tracking-tight mt-1 text-ink">Library</h1>
          <p className="text-sm text-muted mt-2 max-w-lg">
            {loading ? "Loading" : `${total} document${total === 1 ? "" : "s"}`} in{" "}
            {org?.name ?? "your organization"}. Uploaded PDFs are chunked and embedded the
            same way as the arXiv seed corpus, so they are immediately searchable.
          </p>
        </div>
        {isAdmin ? (
          <button
            onClick={() => fileInput.current?.click()}
            disabled={uploading}
            className="inline-flex items-center gap-2 rounded-sm bg-accent text-white px-3 py-1.5 text-sm font-medium hover:bg-accent-hover  disabled:opacity-50 disabled:cursor-not-allowed"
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
          className={`mt-5 rounded-sm border border-dashed px-5 py-6 transition-colors cursor-pointer ${
            dragging
              ? "border-accent/60 bg-accent/[0.07]"
              : "border-line bg-surface-2 hover:border-line-strong"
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
            <Upload className="h-4 w-4 text-accent shrink-0" />
            <div className="min-w-0 flex-1">
              <p className="text-sm text-ink">
                {uploading ? "Extracting text and embedding chunks…" : "Drop a PDF here, or click to browse"}
              </p>
              <p className="text-2xs text-subtle mt-0.5">
                PDF only, up to 25 MB. Scanned documents without a text layer are rejected.
              </p>
            </div>
            {uploading && progress ? (
              <div className="w-40 shrink-0">
                <div className="h-1 rounded-full bg-surface-2 overflow-hidden">
                  <div
                    className="h-full bg-accent transition-[width]"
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

      <div className="mt-5 flex items-center gap-2">
        <div className="flex items-center gap-2 flex-1 max-w-md rounded-sm border border-line bg-surface px-3 py-1.5 text-sm">
          <Search className="h-3.5 w-3.5 text-subtle" />
          <input
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            placeholder="Filter by title, author, arXiv ID, filename…"
            className="flex-1 bg-transparent outline-none placeholder:text-subtle text-ink"
          />
        </div>
        <span className="text-2xs text-subtle">
          {total === 0
            ? "No results"
            : `${(page - 1) * PAGE_SIZE + 1}–${Math.min(page * PAGE_SIZE, total)} of ${total}`}
        </span>
      </div>

      {err ? (
        <div className="mt-5 rounded-sm border border-danger/30 bg-danger/[0.06] px-4 py-3 text-sm text-danger">
          Failed to load the library: {err}
        </div>
      ) : loading ? (
        <div className="mt-5 flex items-center gap-2 text-sm text-subtle">
          <Loader2 className="h-3.5 w-3.5 animate-spin" /> Loading documents…
        </div>
      ) : papers.length === 0 ? (
        <div className="mt-8 rounded-sm border border-line bg-surface-2 px-5 py-10 text-center">
          <BookOpen className="h-6 w-6 text-subtle mx-auto" />
          <p className="mt-3 text-sm text-ink">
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
        <>
          <div className="mt-5 overflow-x-auto border border-line rounded-sm bg-surface">
            <table className="w-full text-left border-collapse">
              <thead>
                <tr className="border-b border-line">
                  <th scope="col" className="px-4 py-2.5 text-2xs uppercase tracking-[0.15em] text-subtle font-medium">Title</th>
                  <th scope="col" className="px-4 py-2.5 text-2xs uppercase tracking-[0.15em] text-subtle font-medium hidden lg:table-cell">Authors</th>
                  <th scope="col" className="px-4 py-2.5 text-2xs uppercase tracking-[0.15em] text-subtle font-medium">Status</th>
                  <th scope="col" className="px-4 py-2.5 text-2xs uppercase tracking-[0.15em] text-subtle font-medium text-right">Chunks</th>
                  <th scope="col" className="px-4 py-2.5 text-2xs uppercase tracking-[0.15em] text-subtle font-medium hidden sm:table-cell">Date</th>
                  <th scope="col" className="px-4 py-2.5 text-2xs uppercase tracking-[0.15em] text-subtle font-medium hidden md:table-cell">Visibility</th>
                  <th scope="col" className="px-4 py-2.5 text-2xs uppercase tracking-[0.15em] text-subtle font-medium text-right">Actions</th>
                </tr>
              </thead>
              <tbody>
                {papers.map((p) => {
                  const status = STATUS_STYLES[p.status] ?? { label: p.status, className: "text-subtle bg-surface-2" };
                  const href = p.arxiv_id ? `https://arxiv.org/abs/${p.arxiv_id}` : null;
                  return (
                    <tr key={p.id} className="border-b border-line last:border-b-0 hover:bg-surface-2/60">
                      <td className="px-4 py-3 align-top">
                        <div className="font-serif text-sm font-medium text-ink leading-snug">{p.title}</div>
                        {/* The secondary columns drop out on narrow screens, so the
                            source is repeated here rather than becoming unreachable. */}
                        <div className="mt-1 font-mono text-2xs text-subtle lg:hidden">
                          {p.authors ? `${p.authors} · ` : ""}
                          {href ? `arXiv:${p.arxiv_id}` : (p.filename ?? "upload")}
                        </div>
                      </td>
                      <td className="px-4 py-3 align-top text-2xs italic text-muted max-w-[16rem] hidden lg:table-cell">
                        <div className="line-clamp-2">{p.authors ?? "—"}</div>
                      </td>
                      <td className="px-4 py-3 align-top">
                        <span className={`inline-block px-1.5 py-0.5 rounded font-mono text-2xs ${status.className}`}>
                          {status.label}
                        </span>
                      </td>
                      <td className="px-4 py-3 align-top text-right font-mono text-2xs text-muted tabular-nums">
                        {p.chunk_count}
                      </td>
                      <td className="px-4 py-3 align-top font-mono text-2xs text-subtle whitespace-nowrap hidden sm:table-cell">
                        {formatDate(p.published_at ?? p.created_at)}
                      </td>
                      <td className="px-4 py-3 align-top text-2xs hidden md:table-cell">
                        {p.visibility === "sensitive" ? (
                          <span className="inline-flex items-center gap-1 text-warning">
                            <Clock className="h-2.5 w-2.5" /> sensitive
                          </span>
                        ) : (
                          <span className="text-subtle">normal</span>
                        )}
                      </td>
                      <td className="px-4 py-3 align-top text-right">
                        <div className="flex items-center justify-end gap-1">
                          {href ? (
                            <a
                              href={href}
                              target="_blank"
                              rel="noreferrer"
                              aria-label={`Open ${p.title} on arXiv`}
                              className="inline-flex items-center rounded p-1.5 text-subtle hover:text-accent"
                            >
                              <ExternalLink className="h-3.5 w-3.5" />
                            </a>
                          ) : null}
                          {isAdmin ? (
                            <button
                              onClick={() => setConfirm(p)}
                              disabled={deletingId === p.id}
                              aria-label={`Delete ${p.title}`}
                              className="inline-flex items-center rounded p-1.5 text-subtle hover:text-danger hover:bg-danger/10 disabled:opacity-50"
                            >
                              {deletingId === p.id ? (
                                <Loader2 className="h-3.5 w-3.5 animate-spin" />
                              ) : (
                                <Trash2 className="h-3.5 w-3.5" />
                              )}
                            </button>
                          ) : null}
                        </div>
                      </td>
                    </tr>
                  );
                })}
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
          aria-labelledby="confirm-delete-title"
          onClick={() => setConfirm(null)}
        >
          <div
            onClick={(e) => e.stopPropagation()}
            className="w-full max-w-sm rounded-sm border border-line-strong bg-surface p-5 shadow-lift"
          >
            <h2 id="confirm-delete-title" className="font-serif text-base font-medium text-ink">
              Delete this document?
            </h2>
            <p className="mt-2 text-sm text-muted leading-relaxed">
              “{confirm.title}” and its {confirm.chunk_count} indexed chunks will be removed
              permanently, along with the stored file.
            </p>
            <div className="mt-5 flex items-center justify-end gap-2">
              <button
                onClick={() => setConfirm(null)}
                className="rounded-sm border border-line bg-surface px-3 py-1.5 text-sm text-muted hover:bg-surface-2 hover:text-ink"
              >
                Cancel
              </button>
              <button
                onClick={() => void onDelete(confirm)}
                className="rounded-sm bg-accent px-3 py-1.5 text-sm font-medium text-white hover:bg-accent-hover"
              >
                Delete
              </button>
            </div>
          </div>
        </div>
      ) : null}
    </div>
  );
}
