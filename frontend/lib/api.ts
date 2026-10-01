// Read literally (not off `process.env`) because Next.js inlines NEXT_PUBLIC_*
// references at build time; a dynamic lookup would stay unresolved in the
// browser bundle. Production sets this to "/api", which next.config.js rewrites
// to the backend, so the session cookie is first-party and SameSite=Lax holds.
// Local development still talks to the backend directly.
const raw = process.env.NEXT_PUBLIC_API_BASE;
if (!raw && process.env.NODE_ENV !== "development") {
  throw new Error("NEXT_PUBLIC_API_BASE is not set");
}
export const API_BASE = raw || "http://localhost:8000";

export type ChunkOut = {
  id: string;
  paper_id: string;
  chunk_index: number;
  content: string;
  section: string | null;
  arxiv_id: string | null;
  paper_title: string;
  bm25_score: number | null;
  semantic_score: number | null;
  rrf_score: number | null;
  rerank_score: number | null;
  final_rank: number;
};

export type CitationOut = {
  marker: string;
  chunk_id: string;
  paper_id: string;
  arxiv_id: string | null;
  paper_title: string;
  section: string | null;
  content: string;
};

/** A document in the organization's library, from either arXiv or an upload. */
export type PaperOut = {
  id: string;
  arxiv_id: string | null;
  title: string;
  authors: string | null;
  abstract: string | null;
  primary_category: string | null;
  published_at: string | null;
  pdf_url: string | null;
  filename: string | null;
  mime_type: string | null;
  storage_key: string | null;
  visibility: "normal" | "sensitive" | string;
  status: "pending" | "processing" | "ready" | "failed" | string;
  uploaded_by: string | null;
  org_id: string;
  created_at: string;
  chunk_count: number;
};

/** One page of library documents. `total` counts every visible row, not the page. */
export type PaperPage = {
  items: PaperOut[];
  total: number;
  limit: number;
  offset: number;
};

export type GroundingScore = {
  marker: string;
  entailment: number;
  grounded: boolean;
};

/**
 * The author of a stored inquiry.
 *
 * Every field is nullable because the server keeps the inquiry when its author is
 * deleted (`user_id` is ON DELETE SET NULL), so a history entry can outlive the
 * person who asked it. The page renders that as a departed author rather than
 * hiding the row.
 */
export type InquiryUserOut = {
  id: string | null;
  email: string | null;
  full_name: string | null;
};

/**
 * One row in the history list.
 *
 * Counts are derived server-side from the stored payloads rather than kept in
 * their own columns, so they cannot drift. The payloads themselves
 * (`sources`/`citations`/`grounding`) and the `answer` are only on the detail
 * endpoint -- the list stays small enough to render fifty of them at once.
 */
export type InquirySummaryOut = {
  id: string;
  query: string;
  status: "complete" | "failed" | string;
  top_k: number;
  model: string | null;
  latency_ms: number | null;
  created_at: string;
  completed_at: string | null;
  user: InquiryUserOut;
  source_count: number;
  citation_count: number;
  grounding_count: number;
  grounded_count: number;
};

/**
 * A single inquiry with the full result, decoded back into the same
 * `ChunkOut`/`CitationOut`/`GroundingScore` shapes the live stream sends, so the
 * history detail renders through the same components as the chat view.
 *
 * `error` is here rather than on the summary: the reason a chat failed is only
 * wanted once someone opens the entry, and it is the one field that can be long.
 */
export type InquiryDetailOut = InquirySummaryOut & {
  error: string | null;
  answer: string | null;
  sources: ChunkOut[];
  citations: CitationOut[];
  grounding: GroundingScore[];
};

export type EvalMetrics = {
  n: number;
  precision_at_5: number;
  recall_at_5: number;
  mrr: number;
  faithfulness: number;
  ragas_context_precision: number | null;
  ragas_context_recall: number | null;
  ragas_answer_relevancy: number | null;
  ragas_faithfulness: number | null;
};

export type EvalRunOut = {
  id: string;
  git_sha: string | null;
  metrics: EvalMetrics;
  created_at: string;
};

export type OrgOut = {
  id: string;
  name: string;
  slug: string;
};

export type UserOut = {
  id: string;
  email: string;
  full_name: string | null;
  role: string;
  is_active: boolean;
  organization: OrgOut;
};

/**
 * The session lives in an HttpOnly cookie the browser will not expose to JS, so
 * every call must opt into sending credentials. Without this the cookie is
 * dropped and the API answers 401.
 */
export async function apiFetch<T>(path: string, init: RequestInit = {}): Promise<T> {
  const res = await fetch(`${API_BASE}${path}`, {
    ...init,
    credentials: "include",
    headers: { "Content-Type": "application/json", ...(init.headers ?? {}) },
  });
  if (!res.ok) {
    // Surface the backend's `detail` so forms can show a real message.
    let detail = `${res.status}`;
    try {
      const body = (await res.json()) as { detail?: unknown };
      if (typeof body.detail === "string") detail = body.detail;
    } catch {
      /* non-JSON error body */
    }
    throw new Error(detail);
  }
  if (res.status === 204) return undefined as T;
  return (await res.json()) as T;
}

export function register(input: {
  email: string;
  password: string;
  org_name: string;
  full_name?: string;
}): Promise<UserOut> {
  return apiFetch<UserOut>("/auth/register", { method: "POST", body: JSON.stringify(input) });
}

export function login(input: { email: string; password: string }): Promise<UserOut> {
  return apiFetch<UserOut>("/auth/login", { method: "POST", body: JSON.stringify(input) });
}

export function logout(): Promise<void> {
  return apiFetch<void>("/auth/logout", { method: "POST" });
}

// --- document library ------------------------------------------------------

export function fetchPapers(params: {
  limit?: number;
  offset?: number;
  q?: string;
} = {}): Promise<PaperPage> {
  const qs = new URLSearchParams();
  if (params.limit != null) qs.set("limit", String(params.limit));
  if (params.offset != null) qs.set("offset", String(params.offset));
  const q = params.q?.trim();
  if (q) qs.set("q", q);
  const suffix = qs.toString() ? `?${qs}` : "";
  return apiFetch<PaperPage>(`/papers${suffix}`);
}

export function deletePaper(paperId: string): Promise<void> {
  return apiFetch<void>(`/papers/${paperId}`, { method: "DELETE" });
}

export type UploadProgress = { loaded: number; total: number | null; pct: number | null };

/**
 * Upload a PDF and report progress.
 *
 * `fetch` cannot report upload progress and `XMLHttpRequest` can, which matters
 * for a 25 MB file over a slow link. The multipart boundary is set explicitly
 * because the browser cannot know it ahead of time; the cookie must ride along,
 * hence `withCredentials`.
 *
 * The server processes synchronously and returns the finished document, so a
 * 100%-uploaded request can still take tens of seconds while it extracts text
 * and calls the embedding provider. `pct` therefore saturates at 100 well before
 * the promise resolves.
 */
export function uploadPaper(
  file: File,
  onProgress?: (p: UploadProgress) => void,
): Promise<PaperOut> {
  return new Promise<PaperOut>((resolve, reject) => {
    const form = new FormData();
    form.append("file", file, file.name);

    const xhr = new XMLHttpRequest();
    xhr.open("POST", `${API_BASE}/papers`, true);
    // Must be withCredentials, not a header: the session lives in an HttpOnly
    // cookie, so the browser has to attach it itself.
    xhr.withCredentials = true;

    xhr.upload.onprogress = (e) => {
      if (!onProgress) return;
      onProgress({
        loaded: e.loaded,
        total: e.lengthComputable ? e.total : null,
        pct: e.lengthComputable && e.total > 0 ? Math.round((e.loaded / e.total) * 100) : null,
      });
    };

    xhr.onload = () => {
      if (xhr.status >= 200 && xhr.status < 300) {
        try {
          resolve(JSON.parse(xhr.responseText) as PaperOut);
        } catch {
          reject(new Error("The server returned a response we could not read"));
        }
        return;
      }
      // Reuse apiFetch's detail-unwrapping so the form shows a real message
      // ("file exceeds the ... limit") rather than a bare status code.
      let detail = `${xhr.status}`;
      try {
        const body = JSON.parse(xhr.responseText) as { detail?: unknown };
        if (typeof body.detail === "string") detail = body.detail;
      } catch {
        /* non-JSON error body */
      }
      reject(new Error(detail));
    };

    xhr.onerror = () => reject(new Error("The upload failed to reach the server"));
    xhr.onabort = () => reject(new Error("The upload was cancelled"));

    xhr.send(form);
  });
}

/** Resolve the current session, or null when there is no valid cookie. */
export async function me(): Promise<UserOut | null> {
  try {
    return await apiFetch<UserOut>("/auth/me");
  } catch {
    return null;
  }
}

export async function fetchLatestEval(): Promise<EvalRunOut | null> {
  const r = await fetch(`${API_BASE}/eval/runs/latest`, { cache: "no-store", credentials: "include" });
  if (r.status === 404) return null;
  if (!r.ok) throw new Error(`eval/latest ${r.status}`);
  return (await r.json()) as EvalRunOut;
}

export async function fetchEvalHistory(limit = 20): Promise<EvalRunOut[]> {
  const r = await fetch(`${API_BASE}/eval/runs?limit=${limit}`, {
    cache: "no-store",
    credentials: "include",
  });
  if (!r.ok) throw new Error(`eval/runs ${r.status}`);
  return (await r.json()) as EvalRunOut[];
}

// --- inquiry history ---------------------------------------------------------

/**
 * The organization's most recent inquiries, newest first.
 *
 * There is no client-side cache: the list changes whenever anyone in the org asks
 * something, so a cached copy would be wrong rather than merely stale.
 */
export function fetchInquiries(limit = 50): Promise<InquirySummaryOut[]> {
  return apiFetch<InquirySummaryOut[]>(`/inquiries?limit=${limit}`);
}

/** One inquiry with its answer, sources, citations and grounding. */
export function fetchInquiry(id: string): Promise<InquiryDetailOut> {
  return apiFetch<InquiryDetailOut>(`/inquiries/${id}`);
}

// --- organizations, members, invites ---------------------------------------

/**
 * One membership, from `GET /orgs`.
 *
 * `role` is deliberately the role in *this* organization rather than the user's
 * account-wide role, so the switcher can label each org with the authority the
 * caller actually holds there. `is_active` is the caller's current selection.
 */
export type ActiveOrgOut = {
  id: string;
  name: string;
  slug: string;
  role: string;
  is_active: boolean;
};

export type MemberOut = {
  user_id: string;
  email: string;
  full_name: string | null;
  role: string;
  created_at: string;
};

/** One page of organization members. `total` counts every member, not the page. */
export type MemberPage = {
  items: MemberOut[];
  total: number;
  limit: number;
  offset: number;
};

/**
 * A pending invitation, plus the raw `token`.
 *
 * `token` is the only copy that will ever exist: the server keeps just a digest,
 * and there is no mailer and no list-invites endpoint, so the caller has to hand
 * the link to the invitee directly.
 */
export type InviteOut = {
  id: string;
  org_id: string;
  invited_email: string;
  role: string;
  expires_at: string;
  accepted_at: string | null;
  created_at: string;
  token: string;
};

export type AcceptInviteOut = {
  user: UserOut;
  organization: OrgOut;
  role: string;
};

export function fetchMyOrgs(): Promise<ActiveOrgOut[]> {
  return apiFetch<ActiveOrgOut[]>("/orgs");
}

/**
 * Move the session to `orgId`.
 *
 * The selection lives in an HttpOnly `active_org` cookie rather than in the
 * session token, so every org-scoped read after this depends on the server
 * re-validating it. Returns the switched-to org with its role.
 */
export function switchOrg(orgId: string): Promise<ActiveOrgOut> {
  return apiFetch<ActiveOrgOut>(`/orgs/${orgId}/switch`, { method: "POST" });
}

export function fetchMembers(
  orgId: string,
  params: { limit?: number; offset?: number; q?: string } = {},
): Promise<MemberPage> {
  const qs = new URLSearchParams();
  if (params.limit != null) qs.set("limit", String(params.limit));
  if (params.offset != null) qs.set("offset", String(params.offset));
  const q = params.q?.trim();
  if (q) qs.set("q", q);
  const suffix = qs.toString() ? `?${qs}` : "";
  return apiFetch<MemberPage>(`/orgs/${orgId}/members${suffix}`);
}

/** Revoke a member's access to the organization. Admin-only server side. */
export function removeMember(orgId: string, userId: string): Promise<void> {
  return apiFetch<void>(`/orgs/${orgId}/members/${userId}`, { method: "DELETE" });
}

export function createInvite(
  orgId: string,
  input: { email: string; role: string },
): Promise<InviteOut> {
  return apiFetch<InviteOut>(`/orgs/${orgId}/invites`, {
    method: "POST",
    body: JSON.stringify(input),
  });
}

/**
 * Claim an invitation. Unauthenticated by design: the token is the credential,
 * and the server issues the session cookie in the response. `password` either
 * creates the account for a new address or authenticates an existing one.
 */
export function acceptInvite(
  token: string,
  input: { password: string; full_name?: string },
): Promise<AcceptInviteOut> {
  return apiFetch<AcceptInviteOut>(`/invites/${token}/accept`, {
    method: "POST",
    body: JSON.stringify(input),
  });
}
