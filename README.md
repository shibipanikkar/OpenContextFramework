# Open Context Framework (OCF) Agentic Platform

A generic, data-driven platform for building **Open Context Format (OCF)**
agents on top of your existing APIs, GraphQL services, MCP servers, and A2A
agents — with a Control Plane UI for authoring everything (no code), a Chat
UI for end users, and an Orchestrator that routes a user's question to the
right domain(s).

---

## 1. What is OCF (Open Context Format)?

**OCF is a standard, repeatable way to represent "how to gather grounded
context for a domain" — independent of whatever APIs, GraphQL services, MCP
servers, or parameterized SQL sit underneath.** The goal is for OCF to be a
structure any team can adopt for any domain (billing, HR, logistics,
engineering docs, …) without reinventing how context-gathering is modeled
each time — a shape that could, in principle, grow into an industry-standard
pattern for "expose your data/APIs to an LLM agent, safely and consistently."

### The key idea: OCF builds context, it does not answer

An OCF is **not an agent that answers the end user or takes an action**.
Its only job is: given a query, decide which of its registered capabilities
(ContextTaps) are relevant, call them, and hand back a grounded, structured
context object (what was found, from where, with what caveats). A calling
**Agent** (the Orchestrator → Sub Agent pipeline in this repo, or any other
agent you build) is the one that reads that context and decides how to
respond to the user or what action to take. This separation matters because:

- The same OCF can be reused by multiple different "front doors" (a chat
  agent, a batch job, another team's automation) without re-implementing
  context-gathering for each one.
- OCF's own reasoning loop can stay narrowly scoped ("what's relevant, how do
  I call it, did I get enough") instead of also carrying the burden of
  "how should I phrase the final answer" or "is this safe to act on."
- Governance (who can see what, which fields mean what, how ContextTaps
  relate to each other) lives in one place, independent of how many
  different agents eventually consume that domain's OCF.

### OCF has 5 sections

Every domain's OCF is assembled from exactly these 5 sections (see
`ocf/base.py::OCFDefinition`):

1. **Context Taps** — the actual callable capabilities for this domain: a
   REST API call, a GraphQL query, an MCP server's discovered tool, or an
   A2A (Agent2Agent protocol) call to an external agent. Each tap has a
   stable `tap_id`, a type, an LLM-facing description, and (for
   Control-Plane-authored ones) a config describing exactly how to call it
   (method, URL, query mapping, auth, etc. — see `ocf/dynamic_taps.py`).
2. **Ontology** — the entity/relationship model for the domain in plain
   business language (e.g. "a `Location` has weather via `weather_lookup_tap`").
   This gives the LLM a conceptual bridge between how a user phrases a
   question and which concrete tap(s) resolve it — pure grounding text, no
   programmatic link to any tap.
3. **Semantic** — a field-level glossary per ContextTap: what each input
   argument expects and what each output field actually means (e.g.
   clarifying that a `status` code of `3` means "pending approval"). This is
   the "what goes in, what comes out" documentation layer.
4. **Tap Relationships** — advisory (not enforced) hints describing how one
   ContextTap's result commonly feeds another's argument — e.g. "call the
   search tool first, then pass its `contentUrl` field *verbatim* into the
   fetch tool's `url` argument." The ReAct loop still decides at runtme
   whether/how to use a tap; this section exists because some tap pairs
   (especially MCP-discovered search→fetch patterns) need the model to copy
   a value exactly rather than paraphrase it, and documenting that
   explicitly measurably improves reliability. See `ocf/base.py::TapRelationship`.
5. **Access Control** — an `allowed_roles` list per ContextTap. Empty means
   unrestricted. The calling agent is always told a tap *exists* (so it can
   reason about it), but execution is denied at call time if the caller's
   role isn't on the allow-list — the denial and its reason are returned in
   the context, not hidden.

### One OCF per domain

Each **domain** (a business area: "Public Information Services", "Developer
Utilities", "Billing", …) has exactly one OCF. `ocf/domains.yaml`
is the central registry of every domain (key, display name, description,
status) — a domain needs **no Python package at all** by default; it's
pure data, authored through the Control Plane. A domain only gets a real
`ocf/<domain_key>/` Python package if it needs genuinely code-defined
ContextTaps (control flow a single HTTP/GraphQL/MCP/A2A call can't express)
or a business-authored OWL/Turtle ontology instead of the plain YAML one.

---

## 2. Platform overview & data flow

```
User
  │
  ▼
Orchestrator (LangGraph: decompose -> dispatch -> combine)
  │  reads every domain's description (the ONLY signal used for routing)
  │  and decomposes a (possibly cross-domain) query into one sub-query per domain
  ▼
Sub Agent (LangGraph, one per domain, fully generic — no per-domain code)
  │  calls its domain's OCF
  ▼
OCF context-building agent (LangGraph: reasoning -> execute_taps -> summarize)
  │  ReAct loop: the LLM sees the domain's Ontology + Tap Relationships +
  │  full tap catalog (with Semantic glossary), decides which tap(s) to call,
  │  with what arguments, across possibly multiple passes
  ▼
ContextTaps — API / GraphQL / MCP (discovered) / A2A (Agent2Agent) / parametrized SQL / other
```

- **Domain routing is description-driven.** `orchestrator/nodes.py::decompose`
  builds a catalog of every registered domain's `description` and asks the
  LLM to decide which domain(s) a query belongs to and how to split it. A
  vague description means bad routing — write descriptions as an explicit
  list of the kinds of questions/trigger phrases the domain answers (see the
  two example domains below for the pattern to copy).
- **ContextTap types and where they're authored:**
  - `api` / `graphql` / `a2a` — authored entirely as data via the Control
    Plane's "+ Add ContextTap" dialog (`ocf/dynamic_taps.py`,
    `ocf/<domain>/config/dynamic_taps.yaml`). No code. A tap's
    `base_url_setting` (or `agent_url_setting` for A2A) must reference a
    name from `common/config.py`'s allow-list, never a literal URL — this
    is a deliberate SSRF guardrail: anyone with Control Plane access could
    otherwise make the backend call arbitrary internal hosts. Adding a new
    upstream means one small `common/config.py` change (new `Settings`
    field + allow-list entry), then the Control Plane UI can author
    unlimited taps against it.
  - `mcp` — registered as a *server connection* (not authored tap-by-tap):
    the Control Plane's "MCP Servers" tab lets you point at any MCP
    endpoint (`ocf/<domain>/config/mcp_servers.yaml`, managed by
    `ocf/mcp_manager.py`), and every tool it exposes is **discovered**
    automatically and merged into the domain's OCF as
    `mcp_<server>_<tool>` taps.
  - A2A (Agent2Agent protocol) — unlike MCP, there's no reliable Agent Card
    discovery for most real-world agents, so an A2A tap is authored like an
    `api`/`graphql` tap: one tap per external agent, with a single
    free-text `utterance` argument the LLM fills in and forwards verbatim
    via a `message/send` JSON-RPC call (`common/a2a_client.py`).
- **Secrets are never typed as literal values.** Every auth type (`none`,
  `bearer_static`, `oauth2_client_credentials`) references a secret only by
  the *name* of an environment variable — `API_*`-prefixed for dynamic
  taps, `MCP_*`-prefixed for MCP servers (`common/external_auth.py`) — so a
  Control-Plane-authored tap can never exfiltrate an unrelated secret
  already configured for something else in the process.
- **LLM model selection** goes through one choke point,
  `common/llm_auth.py::build_chat_model()`, in this priority order:
  1. `LLM_STUB_MODE=true` — a deterministic stub (`common/llm_stub.py`)
     that exercises the full pipeline (routing, tool-calling, state
     transitions) with zero real model calls — useful while waiting on
     real LLM credentials. It calls every tap of every active domain once
     with placeholder arguments, so it validates plumbing, not reasoning
     quality.
  2. An **active-model override** (`common/active_model.json`, managed via
     the Control Plane's "Test LLM Connectivity" module — see §5) — lets
     you test several models (Claude Sonnet/Opus, Gemini, GPT-OSS, direct
     OpenAI/Anthropic, or any other family registered in
     `common/model_registry.py`) with one simple question each, then
     promote whichever one actually works to be what every real
     Orchestrator/OCF call uses, without touching `.env` or restarting.
  3. `LLM_MODEL` from `.env` — the normal production default.
- **Direct OCF access** (`ocf/http_router.py`, `/ocf/*`) lets another system
  call a domain's OCF straight, bypassing the Orchestrator's routing — see
  §8.

### Repo layout

```
common/                Shared config, pluggable LLM gateway/vendor auth, LLM stub/active-model override, SSL/auth helpers
  config.py              Settings + the SSRF allow-lists for dynamic-tap base URLs/API keys
  llm_auth.py            build_chat_model() — the one choke point for every real LLM call; enterprise-gateway auth (OAuth2 + Basic)
  llm_providers.py       Direct vendor API builders (OpenAI, Anthropic) — no gateway involved
  llm_stub.py            Deterministic stub model (LLM_STUB_MODE)
  active_model.py        Persisted "active model" override (Test LLM Connectivity -> promote to live)
  model_registry.py      Shared registry of selectable models/families (vertex_gateway / openai_gateway_basic_auth / openai_direct / anthropic_direct)
  llm_connectivity.py    Standalone model sanity-check tester used by the Control Plane
  dynamic_api_client.py  Generic REST executor for "api"-type dynamic ContextTaps
  graphql_client.py      Generic GraphQL executor for "graphql"-type dynamic ContextTaps
  a2a_client.py          Generic A2A (Agent2Agent) executor for "a2a"-type dynamic ContextTaps
  external_auth.py       Shared none/bearer_static/oauth2_client_credentials header resolution
  ssl_utils.py           Corporate-proxy-aware TLS verification shared by every outbound client
ocf/                   Open Context Format layer
  domains.yaml            Central domain registry — identity/status/description per domain (no code required)
  base.py                 ContextTap / TapRelationship / OCFDefinition data model + YAML load/save
  registry.py             Reads domains.yaml, merges in a domain's optional ocf/<domain>/ package
  dynamic_taps.py         Turns a Control-Plane-authored tap definition (api/graphql/a2a) into a real LangChain tool
  mcp_manager.py          Connects to a domain's registered MCP servers, discovers + caches tools
  agent_common.py         Generic LangGraph OCF agent (shared by every domain)
  http_router.py          Direct OCF access API router (/ocf/*)
  md_generator.py         Renders/writes ocf/generated/<Domain>_OCF.md
  generated/              Generated <Domain>_OCF.md files (control-plane + LLM facing)
sub_agents/            Generic LangGraph Sub Agent — no per-domain package needed
orchestrator/          Orchestrating Agent (LangGraph) + API router (/orchestrator/*)
control_plane/         OCF Control Plane API router (/control-plane/*) — no UI in this package
main.py                Single consolidated backend app — mounts all 3 routers
web/
  chat/                  "OCF Chat" UI — zero-build static app (Chart.js + Tabulator.js + marked.js via CDN)
  control-plane/         "OCF Control Plane" UI — zero-build static app
```

---

## 3. Get the project and set up locally

```bash
git clone <this repo's URL> open-context-framework
cd open-context-framework

python -m venv .venv
.venv\Scripts\activate            # Windows (or source .venv/bin/activate on Linux/Mac)
pip install -r requirements.txt
cp .env.example .env              # fill in real values — see §4
```

> **Always run through `.venv`, not a bare `python`.** On Windows in
> particular, an un-activated shell's `python`/`pip` commonly resolves to a
> different, global/user-level Python install that does NOT have this
> project's pinned packages — you'll get `ModuleNotFoundError` deep inside a
> LangGraph node for packages that are clearly in `requirements.txt`. Either
> activate the venv first or invoke `.venv\Scripts\python` directly, as
> shown throughout this README.

> **Don't casually bump `langchain-mcp-adapters`, `mcp`, `langchain-core`,
> `pydantic`, or `starlette` individually** — these are pinned together
> because they're the specific versions confirmed compatible with each
> other and with `langgraph`/`langchain-openai`. Upgrading
> `langchain-google-vertexai` past `2.0.23`, for example, pulls in
> `langchain-core>=1.0` and breaks everything downstream. If you ever need
> to bump one, re-verify the whole stack still resolves and starts cleanly,
> and reinstall exactly what's pinned (`pip install -r requirements.txt`)
> if you hit import errors after an unrelated `pip install`.

---

## 4. How to run it

### 4.1 Configure your own LLM credentials

This platform is LLM-vendor-agnostic — see `common/llm_auth.py` (enterprise
gateway auth) and `common/llm_providers.py` (direct vendor APIs). Copy
`.env.example` to `.env` and fill in **one** of the shapes below; this
project ships no working credentials of its own.

**Option 1 — direct OpenAI or Anthropic API (simplest, no gateway):**
```bash
LLM_PROVIDER=openai                  # or "anthropic"
OPENAI_API_KEY=<your api key>
LLM_MODEL=gpt-4o-mini                # any OpenAI (or OpenAI-compatible, via OPENAI_BASE_URL) model name
# ANTHROPIC_API_KEY=<your api key>   # if LLM_PROVIDER=anthropic (requires `pip install langchain-anthropic`)
```

**Option 2 — Claude/Gemini behind an enterprise gateway (OAuth2 client_credentials, RFC 6749):**
```bash
CLIENT_ID=<your client id>
CLIENT_SECRET=<your client secret>
LLM_AUTH_BACKEND=generic             # standards-only OAuth2 POST — no vendor SDK required
LLM_AUTH_TOKEN_URL=<your gateway's OAuth2 token endpoint>
LLM_BASE_URL=<your gateway's genai/vertex route>
LLM_MODEL=claude-sonnet-5            # or claude-opus-4-6, gemini-3.7-flash
CLAUDE_REGION=<your region>          # e.g. us-east5 — takes priority over LLM_GCP_LOCATION
LLM_GCP_PROJECT=<your gcp project>
```

**Option 3 — a gateway that uses HTTP Basic auth instead of OAuth2** (a
different, non-standard auth shape some enterprise gateways use for
OpenAI-compatible routes):
```bash
LLM_CLIENT_ID=<your client id>
LLM_CLIENT_SECRET=<your client secret>
LLM_API_KEY=<fallback api key>        # only used if LLM_CLIENT_ID/SECRET are unset
LLM_OPENAI_DEV_BASE_URL=<your gateway's OpenAI-compatible route>
LLM_GATEWAY_CLIENT_ID_HEADER=x-client-id        # change if your gateway expects a vendor-prefixed name
LLM_GATEWAY_CLIENT_SECRET_HEADER=x-client-secret
# promote a model with family "openai_gateway_basic_auth" (common/model_registry.py)
# to active via the Control Plane's Test LLM Connectivity module to use this shape.
```

While waiting on real credentials, set `LLM_STUB_MODE=true` to exercise the
full pipeline with a deterministic stub instead (see §2).

If you're using an enterprise gateway, ask whoever administers it which
scopes your `CLIENT_ID` actually has and make sure `LLM_BASE_URL`'s route
matches — a token with only a `-dev` scope will get `401 Unauthorized` on
the production route and vice versa. Once credentials are confirmed
working, use the Control Plane's **"🔌 Test LLM Connectivity"** module (§5)
to verify each model before relying on it for real traffic. Need another
vendor/gateway auth shape entirely? Set `LLM_AUTH_BACKEND` to a custom
`module.path:function_name` (see `common/llm_auth.py::_fetch_gateway_token`)
or add a new builder in `common/llm_providers.py` plus a
`common/model_registry.py` entry — `build_chat_model()` doesn't need to
change.

### 4.2 Update the Control Plane's heading and title

Each BU/deployment should brand the Control Plane as its own — edit
`web/control-plane/config.js`:

```js
window.APP_CONFIG = {
  API_BASE_URL: "http://localhost:9001",   // point at your backend
  API_KEY: "",
  CONTROL_PLANE_TITLE: "<Your Team> OCF Control Plane",
};
```

This updates the page `<h1>` at runtime — no rebuild needed (zero-build
static app). Similarly, `web/chat/index.html`'s sidebar brand text
("OCF Chat" by default) and `<title>` can be edited directly
for your deployment.

### 4.3 Start the backend and both UIs

```bash
# 1. Start the consolidated backend (Orchestrator + direct OCF access + Control Plane API)
.venv\Scripts\python -m uvicorn main:app --port 9001

# 2. Serve the two static UIs (any static file server works; python's is enough for local dev)
.venv\Scripts\python -m http.server 8080 --directory web/chat            # Chat UI ("OCF Chat")
.venv\Scripts\python -m http.server 8081 --directory web/control-plane   # Control Plane UI
```

Open `http://localhost:8081` for the Control Plane and `http://localhost:8080`
for the Chat UI. Both `config.js` files already default `API_BASE_URL` to
`http://localhost:9001`.

> **Troubleshooting `429 Request limit exceeded` / `401 Unauthorized`.**
> These come from the LLM gateway/vendor API itself, not this app. `401`
> almost always means a scope/route mismatch (see §4.1); `429` is a shared
> capacity/quota issue on that `CLIENT_ID`'s deployment. Every real LLM call
> already retries a 429 with exponential backoff (5s/10s/20s/40s/60s, up to
> 6 attempts — `common/llm_auth.py::ainvoke_with_retry`) before giving up,
> so a single turn can legitimately take a few minutes under sustained
> gateway congestion. If you're hitting this constantly, use
> `LLM_STUB_MODE=true` to keep developing while you sort out quota with
> your gateway admin.

> **Troubleshooting corporate-proxy SSL errors**
> (`CERTIFICATE_VERIFY_FAILED: self-signed certificate in certificate chain`).
> Common on corporate networks running a TLS-inspecting proxy. Every
> outbound client in this project already uses `common/ssl_utils.py`'s
> OS-cert-store-based verification to handle this automatically — if you
> still see it on a *new* integration you're adding, make sure its client
> construction goes through `build_ssl_verify_arg()` rather than a bare
> `httpx.Client()`.

---

## 5. Testing the pre-configured examples

Two fully-worked example domains ship with this repo, covering every
ContextTap type (API, GraphQL, MCP, A2A) end-to-end against real public
services — use these to understand the patterns before building your own
domain.

### `public_info_service` ("Public Information Services")

| Tap | Type | Backing service |
|---|---|---|
| `weather_lookup_tap` | API | Open-Meteo (weather by lat/long) |
| `book_lookup_tap` | API | Open Library (book search) |
| `country_lookup_tap` | GraphQL | countries.trevorblades.com (country facts) |
| `mcp_microsoft_learn_*` (3 tools) | MCP | Microsoft Learn (docs search/fetch/code samples) |
| `greeting_agent_tap` | A2A | hello.a2aregistry.org (demo greeting agent) |

### `developer_utilities` ("Developer Utilities")

| Tap | Type | Backing service |
|---|---|---|
| `currency_exchange_tap` | API | Frankfurter (currency conversion) |
| `ask_wiki_question` / `read_wiki_contents` / `read_wiki_structure` | MCP | DeepWiki (GitHub repo docs) |
| `dev_board_agent_tap` | A2A | a2aboard.com (demo message-board agent) |

### Test from the Control Plane's "Test OCF" tab

This calls a domain's OCF directly (`POST /ocf/{domain}/context`),
bypassing Orchestrator routing — good for verifying tap selection/access
control in isolation, one tap at a time or in combination.

**`public_info_service` — single-tap prompts (verify precision):**
```
What's the current weather in Tokyo?
Can you recommend books about Dune by Frank Herbert?
What's the capital and currency of Japan?
Search Microsoft documentation for Azure Functions Python developer reference.
Say hello to me using the greeting agent.
```

**`public_info_service` — multi-tap prompts (verify selective, correct multi-tool use):**
```
What's the current weather in Tokyo, and what's the capital and currency of Brazil?
What's the weather in Paris right now, and what's the official language of France?
How do I create an Azure Function using Python? Can you also show me a code sample?
I need several things: the weather in Berlin, the capital of Brazil, a book
recommendation about machine learning, a quick hello from your greeting agent,
and how to use Azure Functions with Python.
```

**`developer_utilities` — single-tap prompts:**
```
Convert 100 USD to EUR.
How much is 50 GBP in Japanese Yen?
What documentation topics are available for a well-known open-source repository?
Ask the wiki how a popular open-source project handles authentication.
Post a message to the a2aboard saying "testing from the Developer Utilities domain".
```

**`developer_utilities` — multi-tap prompts:**
```
Convert 200 EUR to USD, and also tell me what topics are documented for a
popular open-source repository.
```

### Test from the Chat UI (full Orchestrator routing)

This exercises `decompose -> dispatch -> combine` — watch which domain(s)
get picked and whether cross-domain splitting works correctly.

**Single-domain (confirms correct routing to one domain):**
```
What's the weather in Tokyo and the capital of Japan?
Convert 100 USD to EUR for me.
```

**Cross-domain (the clearest proof routing actually discriminates between domains —
the Orchestrator should split this into two sub-queries and dispatch to BOTH
`public_info_service` and `developer_utilities` in parallel):**
```
What's the weather in Paris, the capital of Japan, a book about dune, and can you say hello?
Convert 50 USD to EUR, and also tell me the weather in Tokyo.
Convert 100 USD to EUR, tell me a good book to read, and ask the wiki about a
popular open-source library.
```

**Negative test (should NOT force-route into either domain):**
```
What's my account balance and can you process a refund for my last order?
```
Expect: *"This doesn't appear to relate to any of the domains I have
access to..."* — confirms the Orchestrator doesn't force a match when nothing
genuinely applies.

**Visualization test (watch for a Tabulator table/Chart.js chart rendering
under the answer, per `combine`'s table/chart proposal logic):**
```
Search Microsoft documentation for "Azure Functions Python" and show me the results.
```

The second prompt is the clearest proof routing works correctly: the
Orchestrator should split it into two sub-queries and dispatch to **both**
`public_info_service` and `developer_utilities` in parallel.

### Test LLM connectivity before relying on real reasoning

Control Plane → **"🔌 Test LLM Connectivity"** (header button) — pick a
model, send a test question, see latency/response or the real gateway
error. Once one works, click **"✅ Set as Active Model for OCF"** to promote
it live — no `.env` edit or restart needed (see §2 for how this overrides
`LLM_MODEL`).

---

## 6. Deleting and recreating the pre-configured examples

A domain with no `ocf/<domain_key>/` Python package (true for both example
domains — they're 100% data) can be deleted from the Control Plane UI
("Delete Domain" on its card) or via the API:

```bash
curl -X DELETE http://localhost:9001/control-plane/domains/public_info_service
curl -X DELETE http://localhost:9001/control-plane/domains/developer_utilities
```

This removes the entry from `ocf/domains.yaml` and its `ocf/<domain_key>/config/`
folder. To recreate them, either re-add via the Control Plane UI following
the tap-by-tap settings in §5's tables (base URLs are already allow-listed
in `common/config.py` — `open_meteo_base_url`, `open_library_base_url`,
`countries_graphql_base_url`, `hello_a2a_agent_url`,
`frankfurter_api_base_url`, `dev_board_agent_url` — so no code changes are
needed to recreate them), or restore the relevant block(s) from git history
of `ocf/domains.yaml` plus each domain's `ocf/<domain_key>/config/*.yaml`
files (`dynamic_taps.yaml`, `mcp_servers.yaml`, `ontology.yaml`,
`tap_relationships.yaml`) if you've deleted those too. After recreating,
restart the backend so MCP servers reconnect and tool discovery refreshes.

---

## 7. Deploying to production

```
KOB (static hosting only)              DataRobot (custom FastAPI/container)
┌────────────────────────┐             ┌──────────────────────────────────┐
│ web/chat/               │──HTTPS────▶│ main.py                          │
│ web/control-plane/      │  via your   │  /orchestrator/*  /ocf/*         │
│ (config.js per env)     │  gateway    │  /control-plane/*                │
└────────────────────────┘             └──────────────────────────────────┘
```

- **Backend** (`main.py` — Orchestrator, Sub Agents, OCF, Control Plane
  API) deploys to **DataRobot** as a custom FastAPI app/container. All
  domain config (`ocf/<domain>/config/*.yaml`, `ocf/domains.yaml`) lives on
  DataRobot's filesystem alongside the code, since the Control Plane's
  CRUD operations read/write it directly.
- **Both UIs** (`web/chat/`, `web/control-plane/`) deploy to **KOB** as
  pure static assets — no server-side code, just `fetch()` calls to the
  DataRobot-hosted API through your organization's internal gateway. Point each app's
  `config.js::API_BASE_URL` at the production backend URL per environment
  (no rebuild needed).
- Deploy the two UIs as **separate** KOB static sites (not bundled), so
  routing/SSO can restrict the Control Plane's path to an ops/admin group
  without affecting the Chat UI's availability to end users.
- Set `BACKEND_API_KEY` in production and `CORS_ALLOWED_ORIGINS` to the
  real KOB origin(s) — see "Auth" below for why `require_api_key` is only a
  placeholder and what to replace it with before wider exposure.

### Auth — currently a placeholder, needs a real gateway/IdP flow

`common/auth.py`'s `require_api_key` (checked against `BACKEND_API_KEY`,
sent as `X-Backend-Api-Key`) guards every route in `main.py` today, but a
static key shipped in a browser-served `config.js` isn't a real secret.
Before exposing this beyond local/dev or an internal pilot, replace
`require_api_key` with real validation of a token issued via an interactive
flow (e.g. OAuth2 Authorization Code + PKCE against your IdP) — confirm the
exact contract with your platform/infra team, since it's specific to how
your gateway is set up.

---

## 8. Calling the backend from your own agent

Other systems/agents can call this platform two ways, depending on whether
they want a synthesized answer or raw grounded context.

### Option A — full Orchestrator (routing + synthesized answer)

```bash
curl -X POST http://localhost:9001/orchestrator/ask \
  -H "Content-Type: application/json" \
  -H "X-Backend-Api-Key: <BACKEND_API_KEY, if configured>" \
  -d '{"question": "What is the weather in Tokyo?", "role": "support_agent"}'
```

Returns `{"answer": ..., "domains_used": [...], "sub_agent_responses": {...},
"visualizations": [...]}`. `role` is optional and is what every OCF's
per-tap access control is evaluated against. Use `POST
/orchestrator/ask/stream` for the same call as Server-Sent Events (progress
updates while the turn runs) — see `orchestrator/router.py`.

### Option B — direct OCF access (bypassing routing, raw context)

Best when your own agent already knows which domain it wants and just
needs grounded context to reason over itself:

```bash
curl http://localhost:9001/ocf/domains   # list every registered OCF domain

curl -X POST http://localhost:9001/ocf/public_info_service/context \
  -H "Content-Type: application/json" \
  -H "X-Backend-Api-Key: <BACKEND_API_KEY, if configured>" \
  -d '{"query": "What is the weather in Tokyo?", "role": "support_agent"}'
```

Returns `{"domain", "status", "ontology_context", "semantic_glossary",
"contexttaps_used": [{"tap_id", "args", "result", "error"}], "contexttaps_denied",
"summary"}` — the raw ContextTap results plus a short grounded summary, with
**no** Orchestrator decomposition and **no** final-answer synthesis; your
own agent decides what to do with it. Per-tap access control (§1, section
5) is still enforced regardless of caller — a direct caller gets the same
governance an Orchestrator-routed request would.

Both endpoints require `X-Backend-Api-Key` only if `BACKEND_API_KEY` is set
server-side (unset by default for local/dev).

---

## Observability

Every Orchestrator turn opens one Langfuse trace (`common/observability.py`);
every node across the Orchestrator, Sub Agent, and OCF graphs logs its own
span under that trace, so the full cross-agent path — decomposition, which
Sub Agent(s) ran, which ContextTaps were used/denied, and the final
synthesis — is inspectable in Langfuse. Tracing fails open: if Langfuse is
disabled or misconfigured, every agent keeps working.
