# Poliq

A self-hosted AI search system for internal company documents. Employees ask questions
about company documents and receive answers with citations back to the retrieved sources.

## What it does

- Employees register or accept an invite into an **organization**, then ask questions
  about that organization's documents.
- Admins upload **PDFs**. Poliq extracts the text layer, chunks it, embeds it, and
  indexes it for retrieval.
- A question runs through **hybrid retrieval** and returns a streamed answer where each
  factual claim carries a `[Sₙ]` marker that resolves to the exact source chunk.
- Each cited claim is separately scored for **grounding** (entailment against its
  sources) so a reader can see which parts of an answer are supported.
- Every exchange is stored in the organization's **inquiry history** with its sources,
  citations, grounding scores, and latency.

Poliq is deployed and operated by the customer. The customer provides their own LLM
API key and provider. Document text is stored, chunked, embedded, and retrieved
entirely inside the customer's infrastructure; the retrieved chunk text for a question
is sent to the configured LLM provider to generate the answer.

## Architecture

```
   employee
       │  sign in / accept invite
       ▼
┌───────────────────────────────┐
│ Poliq (customer infrastructure)│
│                               │
│  frontend (Next.js) ──► API   │
│                    (FastAPI)  │
│                       │       │
│                       ▼       │
│              ┌────────────────┴──┐
│              │  org + membership  │  tenant + role scoping on every query
│              └────────────────┬──┘
│                               ▼
│              ┌──────────────────────────────┐
│              │ hybrid retrieval             │
│              │  BM25 (tsvector/GIN)         │
│              │  ∪ pgvector HNSW (cosine)    │
│              │  → reciprocal rank fusion    │
│              │  → cross-encoder rerank      │
│              └────────────────────┬─────────┘
│                                   │ top-k chunks
└───────────────────────────────────┼────────────┐
                                    ▼            │
                    ┌─────────────────────────┐  │
                    │ configured LLM provider │  │  retrieved chunk text only
                    └────────────┬────────────┘  │
                                 ▼               │
              streamed answer + [Sₙ] citations    │
              per-claim grounding scores ─────────┘
                                 │
                                 ▼
                      inquiry history (org-scoped)
```

Everything above the LLM-provider arrow runs on the customer's own hosts. The only
egress is the retrieval context and the question, sent to the LLM provider the
customer configured.

## Features

**Organizations and access**

- Email/password registration creates an organization with the registering user as
  its admin. Sessions are JWTs delivered in an HttpOnly cookie.
- Admins invite teammates by email and role. Invite tokens are single-use, expire
  after 7 days, and are stored only as a SHA-256 digest. Email delivery is not
  built in: the create endpoint returns the raw link, which the admin shares out of
  band. Invite acceptance also signs the invitee in.
- Users may belong to several organizations and switch between them; the active
  organization is re-validated against membership on every request.
- Every read and retrieval is scoped to one organization and to the caller's
  membership role. Cross-organization document and inquiry ids return 404 rather
  than 403, so the API does not confirm that another tenant's record exists.
- Uploading and deleting documents and creating invitations require the admin role
  of the *active* organization.

**Documents**

- PDF upload (admin only) with a size ceiling enforced while streaming the request, so
  an oversized file is rejected before the whole body is buffered.
- Extension and content type are validated, and the pypdf parse is what actually
  proves the bytes are a PDF. Scanned PDFs with no text layer are rejected rather
  than indexed — OCR is not supported.
- Files are written to local disk under `<org_id>/<uuid><ext>`; chunk rows carry the
  owning org so tenant data is separable.
- Document status is tracked (`pending` → `processing` → `ready` / `failed`) and
  committed as it changes, so an interrupted upload leaves a truthful row.
- Admins can list and delete documents. Deleting a document removes its chunks and
  its stored file.

**Retrieval and answers**

- Hybrid retrieval: Postgres full-text (`tsvector` + GIN) unioned with pgvector HNSW
  cosine search, fused with reciprocal rank fusion (`RRF_K`, default 60).
- Org and visibility predicates are applied inside the SQL queries, before `LIMIT`,
  so a caller cannot infer rank information about documents they may not read.
- A local sentence-transformers cross-encoder reranks the fused pool. If the model
  cannot be loaded, retrieval falls back to RRF ordering rather than failing.
- The answer is streamed over SSE as `sources` → `token`\* → `citations` →
  `grounding` → `done`. A failure emits `error` and never `done`, so a stopped stream
  is not mistaken for a completed answer.
- Citations are inline markers resolved to the retrieved chunk, with the document
  title, section, and excerpt available on hover.
- Grounding is an LLM-as-judge entailment score per claim, computed *after* the answer
  is delivered and reported as evidence. It is diagnostic output, not a filter:
  ungrounded claims are shown, not discarded.
- If retrieval returns nothing, the stream returns an explicit no-sources answer
  rather than asking the model to guess.

**History and operations**

- Inquiry history is shared per organization, not per person, and is read-only.
- `/health` and `/ready` for liveness and readiness; every response carries
  `x-request-id` and `x-response-time-ms`, and logs are structured (structlog) with
  the request id bound as context.

## Quick start

Requires Docker with Compose.

```bash
git clone https://github.com/SheldonNg99/poliq.git
cd poliq
cp .env.example .env
# Edit .env: set ANTHROPIC_API_KEY and OPENAI_API_KEY to your own keys.
docker compose up -d --build
docker compose exec backend alembic upgrade head
```

Open <http://localhost:3000>, create the first account (which creates its
organization and makes you its admin), then upload a PDF under **Library**.

API documentation is at <http://localhost:8000/docs>; the OpenAPI explorer lists every
route and the tags group them by area.

To seed a demo corpus from arXiv instead of uploading your own documents:

```bash
docker compose exec backend python -m scripts.seed_corpus --max-papers 20
```

The `Makefile` wraps the common tasks: `make up`, `make migrate`, `make test`,
`make lint`, `make psql`, `make down`, `make clean`.

## Environment variables

See `.env.example` for the full annotated list. The values that need attention:

| Variable | Purpose |
| --- | --- |
| `ANTHROPIC_API_KEY` | Credential for the answer-generation provider. Required to answer questions. |
| `ANTHROPIC_MODEL` | Generation model id. Default `claude-sonnet-4-6`. |
| `OPENAI_API_KEY` | Credential for the embedding provider. Required to index or retrieve. |
| `OPENAI_EMBEDDING_MODEL` | Embedding model id. Default `text-embedding-3-small`. |
| `EMBEDDING_DIM` | Vector width. Must match the embedding model. Default `1536`. |
| `DATABASE_URL` | Async SQLAlchemy URL. Compose builds it from the `POSTGRES_*` values. |
| `POSTGRES_USER` / `POSTGRES_PASSWORD` / `POSTGRES_DB` | Database credentials for the bundled Postgres. |
| `CORS_ORIGINS` | Comma-separated allowed browser origins. Default `http://localhost:3000`. |
| `JWT_SECRET` | HMAC key for session tokens. **Must be set to a strong secret.** See Production notes. |
| `JWT_ALGORITHM` | Token signing algorithm. Default `HS256`. |
| `JWT_TTL_MINUTES` | Session lifetime in minutes. Default `1440`. |
| `AUTH_COOKIE_NAME` | Session cookie name. Default `access_token`. |
| `AUTH_COOKIE_SECURE` | Send the session cookie only over HTTPS. Default `false`. |
| `ACTIVE_ORG_COOKIE_NAME` | Active-organization cookie name. Default `active_org`. |
| `RERANKER_MODEL` | HuggingFace cross-encoder id. Empty disables reranking and keeps RRF order. |
| `RRF_K` | Reciprocal rank fusion constant. Default `60`. |
| `RETRIEVE_TOP_K_BM25` / `RETRIEVE_TOP_K_SEMANTIC` | Candidates pulled from each retriever before fusion. Default `20`. |
| `RERANK_TOP_K` | Chunks returned to the model and shown as sources. Default `5`. |
| `CHUNK_SIZE_TOKENS` / `CHUNK_OVERLAP_TOKENS` | Ingestion chunker. Default `512` / `64`. |
| `UPLOAD_STORAGE_ROOT` | Where uploaded PDFs are written. Must match the mounted volume path. |
| `UPLOAD_MAX_BYTES` | Hard upload ceiling. Default `26214400` (25 MiB). |
| `UPLOAD_ALLOWED_MIME_TYPES` / `UPLOAD_ALLOWED_EXTENSIONS` | Accepted upload types. |
| `UPLOAD_MIN_TEXT_CHARS` | Below this, a PDF is treated as a scan with no text layer. Default `200`. |
| `NEXT_PUBLIC_API_BASE` | Base URL the browser uses to reach the API. |
| `LOG_LEVEL` | Log level. Default `INFO`. |

Retrieval tuning values are process-wide and apply to every query; there is no
per-organization configuration surface.

## Production notes

- **Set a real `JWT_SECRET`.** `.env.example` ships an insecure development
  placeholder so local setup and the test suite work without extra steps. It is not
  a production value. Generate one per deployment, e.g.
  `python3 -c "import secrets; print(secrets.token_urlsafe(48))"`. Changing it
  invalidates every issued session cookie. HS256 requires at least 32 bytes.
- **Serve over HTTPS and set `AUTH_COOKIE_SECURE=true`**, otherwise the session cookie
  is transmitted in the clear.
- **Set `CORS_ORIGINS`** to the actual frontend origin(s), not `localhost`, and
  replace the default `POSTGRES_PASSWORD`.
- **Understand the data path.** Retrieved document text and the user's question are
  sent to the LLM provider configured with `ANTHROPIC_API_KEY` in order to generate an
  answer. Provider retention and training policies are that provider's. If your
  provider must not receive internal text, point Poliq at a provider and account that
  satisfies that requirement, or do not deploy it against that data.
- **Uploaded files live on a local volume** under `UPLOAD_STORAGE_ROOT`. Back it up,
  and keep it aligned with the container volume mount.
- **Back up Postgres.** The database holds documents, chunks, embeddings,
  memberships, and inquiry history.
- **Sessions are stateless JWTs** and are not revocable server-side. Logout clears the
  cookie. Deactivating or deleting a user takes effect immediately, because
  authorization re-reads the user and membership rows on every request rather than
  trusting the token.
- **Invite links are bearer credentials.** The raw token is returned by the API rather
  than emailed, so distribute it over a channel you trust. Links expire after 7 days
  and are single-use.
- **The bundled Compose file is development-oriented**: it bind-mounts the source and
  runs the API with `--reload` and the frontend with `npm run dev`. Build and run
  images for production and terminate TLS in front.
- **Upload ingestion is synchronous.** A large PDF holds a database session and an
  embedding API connection for the duration of the request. A dedicated worker is the
  intended next step.
- **No rate limiting is applied.** SlowAPI is listed as a dependency but is not wired
  into the application. Put a rate limiter in your reverse proxy if you need one.

## Development and testing

Backend (Python 3.11, FastAPI, SQLAlchemy 2, Alembic):

```bash
cd backend
pip install -e ".[dev]"
ruff check src tests scripts
ruff format --check src tests scripts
mypy src
```

The test suite needs a running Postgres with pgvector. It creates and truncates a
disposable `rag_test` database on the same server as `DATABASE_URL`; override with
`TEST_DATABASE_URL` to point elsewhere.

```bash
docker compose up -d postgres          # or point DATABASE_URL at your own server
cd backend && pytest -v
```

Tests cover the RRF combiner, chunking, citation parsing, the retrieval metrics,
authentication, organization membership and invites, uploads, inquiry history, active
organization switching, and tenant isolation.

Frontend (Next.js 14, TypeScript, Tailwind):

```bash
cd frontend
npm install
npm run typecheck
npm run lint
npm run build
```

Routes: `/` (ask), `/library` (documents), `/history` (inquiries), `/team` (members and
invites), `/login`, `/signup`, and `/invites/<token>/accept`. Everything except
`/login`, `/signup`, and `/invites/*` requires a session.

Optional developer tooling: `python -m scripts.run_eval` records a retrieval-quality
run in the `eval_runs` table, surfaced at `/eval`. RAGAS metrics are optional and
require installing `ragas` separately.
