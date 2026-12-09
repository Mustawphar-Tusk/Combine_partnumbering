# Claude handoff: building and improving the CPQ UI

**For:** a Claude session (Claude Code, Claude in an IDE, or chat with the repo attached) that will build
and improve the user interface of this project.
**Written:** at roadmap v1.39. **Authority:** the code and `docs/PROJECT_MASTER_ROADMAP.md` win over this
file. If they disagree, trust them and tell the user this file needs a fix.

Read sections 1 to 4 first. Section 11 lists the rules you must follow. Section 14 says what this
document could not verify.

---

## 1. Mission and scope

The user wants you to **build and improve the UI** of the CPQ (configure, price, quote) web app that sits on
top of the pump configurator platform. That means the React single-page app in `spa/`, and the way it uses
the FastAPI backend.

You are **not** here to change engineering rules, part-number logic, pricing logic or database schema.
Those are owned by the backend and by engineering. If a UI feature seems to need a backend change, stop
and write down what is needed (endpoint, field, rule) before touching `src/` or `sql/`, and ask the user.

Everything the UI shows about configuration, part numbers, prices, discounts and workflow comes from the
server. The UI renders it and sends the user's choices back.

## 2. The project in one minute

- **What it is:** a metadata-driven configurator for two pump families, **Dean** (`DEAN`, engineering site
  Indianapolis `IND`) and **Fybroc** (`FYBROC`, engineering site Telford `TEL`). It resolves a valid
  configuration, builds the part number (PN) and SKU, prices it, builds a BOM, and supports quotes, engineering
  review and orders.
- **Stack:** Python 3.14 + FastAPI + pyodbc, SQL Server database `PumpConfiguratorDB`, React 18 + TypeScript +
  Vite single-page app. Python is managed with `uv`; the SPA uses `npm`.
- **Source of truth for data:** Excel workbooks (not in git) are compiled and loaded into SQL. The running app
  reads SQL only.
- **Fybroc is frozen.** Dean work is additive. Never weaken a prior correction.

## 3. Architecture

```
                         ┌────────────────────────────────────────────┐
  Browser                │ FastAPI  (src/api, port 8080)              │
  ┌──────────────┐ HTTP  │  /api/v2/...   v2_routes.py  acct_routes.py │       ┌───────────────────┐
  │ React SPA    │──────►│  auth.py (roles, dev identities)           │──────►│ SQL Server        │
  │ /app (spa/)  │ JSON  │  engines: configuration, identifier (PN),  │ pyodbc│ PumpConfiguratorDB│
  └──────────────┘       │  pricing, BOM, quote, review, orders       │       │ schemas: cfg,     │
  Legacy UI  /ui         └────────────────────────────────────────────┘       │ price, stg, quote,│
  Excel / D365 (other API clients)                                            │ acct, bom         │
                                                                              └───────────────────┘
```

- The SPA is built to `spa/dist` and served by FastAPI at **`/app`** (`src/api/app.py` mounts it only if
  `spa/dist` exists). The older single-file UI is at `/ui` (`ui/configurator.html`) and stays until the planned
  cutover.
- All business logic runs on the server. The API is shared with Excel and other tools, so changes must keep
  existing clients working.
- Data flow for the configurator: the SPA sends the current selections to `resolve-state`; the server returns
  the full valid configuration (every field, its allowed options, conflicts); the SPA sends the final
  selections to `resolve`; the server returns the PN, SKU and price lines.

## 4. Repository map

| Path | What is there |
|---|---|
| `spa/` | The React SPA (your main working area). `spa/src` has pages, components, `api/client.ts`, `api/types.ts` |
| `ui/` | Legacy single-file UI (`configurator.html`, `config.js`). Kept until cutover |
| `src/api/` | FastAPI app: `app.py`, `v2_routes.py` (configuration, quotes, custom codes), `acct_routes.py` (me, accounts, review, orders), `auth.py`, `settings.py`, `dean_identifier.py`, `dean_seal.py` |
| `src/` (others) | `compiler/`, `pricing_engine/`, config and repository code |
| `sql/` | Numbered schema scripts. `00_Deploy_All.sql` lists the order. Do not run `01` or `24` on a database that has data |
| `scripts/` | Loaders, audits, regression gate, tools. Index in `scripts/README.md` |
| `config/` | JSON profiles for pricing, constraints, identifiers, runtime |
| `tests/` | pytest suite (Python only; there are no SPA tests) |
| `docs/` | Roadmap, register, design notes, evidence per milestone |
| `docs/design/` | `CPQ_SPA_*` design docs. Start with `CPQ_SPA_BASELINE_AND_GAP.md` and `CPQ_SPA_AGENT_HANDOFF.md` (the owner's requirements) |
| `docs/reference/cpq_demo/` | Reference demo for the look and feel (`cpq-style.css`, `cpq-ui.js`). Mock engine, not to be ported |
| `SETUP.md`, `docs/Pump_Configurator_Project_Guide.pdf` | How to set up a machine |

## 5. Current state (what the UI can do today)

Details and evidence live in `docs/PROJECT_MASTER_ROADMAP.md` section 12A and
`docs/progress/MilestoneRegister.md`. UI-relevant summary:

**Built and passing their audits** (CPQ phases C, U1 to U4 and Adjustments A1 to A7):
distributor onboarding and admin approval, loyalty tiers (server-computed), the configurator for both
families, quotes list and workspace, editable and removable quote lines, per-grouping customization requests,
engineering review queue scoped by brand and site, completion gate, order confirmation with PDF, governed
custom segment codes, engineer-authored quotes with contact and ship-to.

**In progress:** the owner says the overall CPQ functionality is **not complete**. New features were added to
improve how the CPQ works, and the remaining feature list has not been written down yet. Ask the user for
the feature or screen they want before you start, and do not assume a backlog exists.

**Not built:** real Microsoft Entra ID sign-in (SPA phase U5), cutover that retires `/ui`, automated UI tests,
accessibility pass, mixed-brand quotes.

Pricing for Dean and Fybroc is implemented from engineering's documentation, and the part-number codes for
groupings and spec values are correct (owner-confirmed). Known exceptions are in the roadmap; do not
"fix" them in the UI: Cooling Plan and Barrier Plan segments are placeholders because engineering's tables
are empty, and the seal segment position awaits owner confirmation.

## 6. The SPA in detail

### 6.1 Tooling (`spa/package.json`, `vite.config.ts`, `tsconfig.json`)

- React 18.3, `react-router-dom` 6.26, `jspdf` 2.5 (order PDF), TypeScript 5.6 (strict), Vite 5.4.
- **No** state library, no data-fetching library, no UI component library, no ESLint, no Prettier, no test runner.
  Data comes from a hand-written `fetch` wrapper; state is `useState`, `useRef`, `useEffect`; drafts use
  `sessionStorage`.
- `tsconfig.json`: `strict`, `noUnusedLocals`, `noUnusedParameters`. **Unused variables fail the build.**
- Scripts: `npm run dev` (Vite, port 5173, proxies `/api` to `http://127.0.0.1:8080`), `npm run build`
  (`tsc -b && vite build`), `npm run typecheck`, `npm run preview`.
- The app base path is `/app/`. In dev open `http://localhost:5173/app/`. After a build, FastAPI serves
  `http://127.0.0.1:8080/app/`.
- `spa/dist` and `node_modules` are gitignored. After any change you want to see on port 8080, run
  `npm run build` in `spa/`.

### 6.2 Source layout (`spa/src`)

| File or folder | Purpose |
|---|---|
| `main.tsx` | Mounts `<BrowserRouter basename="/app">` and `styles.css` |
| `App.tsx` | Top bar, nav, route table, **all capability gating** |
| `useMe.ts` | Hook for `GET /me`; returns `{me, loading, error, reload}`. No context provider, so `App` passes `me` down as props |
| `api/client.ts` | The typed `api` object; every backend call goes through `request<T>()` |
| `api/types.ts` | Hand-written payload types mirroring `src/api/acct_routes.py` and `v2_routes.py` |
| `draft.ts` | `sessionStorage` hand-offs between pages (see 6.5) |
| `orderPdf.ts` | `downloadOrderPdf(order)` using jsPDF |
| `format.ts` | `money()` display helper |
| `styles.css` | One global stylesheet with CSS variables (light and dark) |
| `components/` | `CustomRequestModal`, `PendingCustomModal`, `DevRoleSwitcher`, `QuotePartyCard`, `StatusBadge` |
| `pages/` | `HomePage`, `ConfiguratorPage` (largest, about 680 lines), `LookupPage`, `QuotesListPage`, `QuoteWorkspacePage`, `ApplicationsQueuePage`, `MyReviewsPage`, `NotificationsPage`, `DistributorOnboardingPage`, `DistributorAccountPage`, `AdminApplicationsPage` |

### 6.3 Routes (all under `/app`)

| Path | Page | Shown when |
|---|---|---|
| `/` | HomePage | always |
| `/distributor` | account page if `caps.account_status` is set, else onboarding | `caps.is_distributor` |
| `/distributor/apply` | onboarding | `caps.submit_application` |
| `/admin/applications` | AdminApplicationsPage | `caps.review_applications` |
| `/configure` | ConfiguratorPage | `caps.configure` |
| `/lookup` | LookupPage | `caps.configure` |
| `/quotes`, `/quotes/:id` | list, workspace | `caps.create_quote` or `caps.author_quote` |
| `/applications` | ApplicationsQueuePage | the user has the `engineering` role |
| `/my-reviews` | MyReviewsPage | `caps.is_distributor` |
| `/notifications` | NotificationsPage | always |

A failed check redirects to `/`. Observed quirk: `/applications` is gated by the role string, not a
capability, so an admin does not see the Engineering link.

### 6.4 Identity, capabilities and dev identities

- `GET /me` returns `{user:{app_user_id, email, display_name, roles}, capabilities, account}`. The nav and routes
  depend only on this. **Gate UI with `me.capabilities.*`**, not with role names (the engineering route is the
  one exception today).
- Capabilities: `is_admin`, `is_distributor`, `submit_application`, `view_own_account`, `review_applications`,
  `configure`, `create_quote`, `author_quote`, `account_status`. A distributor gets `configure` and
  `create_quote` only when the account status is `APPROVED`.
- Roles (`src/api/auth.py`): `admin`, `engineering`, `pricing`, `configurator`, `distributor`.
- **Local dev auth:** with `APP_ENVIRONMENT` unset or `development`, the API gives every caller a mock admin and
  honors the headers `X-Dev-Assume-Role`, `X-Dev-Subject`, `X-Dev-Email`. The SPA sends them from
  `localStorage` keys `cpq.devAssumeRole` and `cpq.devSubject`, set by the `DevRoleSwitcher` in the top bar.
  Its options: default admin, `distributor`, `configurator`, `engineering` as IND (Dean) or TEL (Fybroc).
- To test the distributor path: pick `distributor`, submit the onboarding form, switch to admin, approve the
  application under Applications, switch back and reload `/me`.
- **Real sign-in does not exist yet.** In production mode the server returns HTTP 501 for any token. Do not
  build features that depend on the dev switcher, and do not remove its development-only guard.

### 6.5 Draft hand-offs (`draft.ts`, `sessionStorage`)

| Key | Set by | Used by |
|---|---|---|
| `cpq.configDraft` | Configurator (selections, PN, SKU, price, pending customizations) | Quote workspace "Add current configuration to quote" |
| `cpq.editContext` | "Edit Configuration" on a draft quote line | Configurator saves back to the same line with PUT |
| `cpq.seedContext` | Lookup page | Configurator starts from that pump's selections |

If an edit context exists, a seed context is ignored.

### 6.6 Styling

One global `styles.css` with CSS variables on `:root` (`--ink`, `--paper`, `--panel`, `--rule`, `--blue`,
`--amber`, `--green`, `--red`, `--plate`, and others), light and dark via `prefers-color-scheme`. Classes in use:
`.app-shell`, `.topbar`, `.navlink`, `.card`, `.btn` (`primary`, `secondary`, `amber`, `ghost`, `danger`, `sm`),
`.chip`, `.notice.err`, `.qmeta`, `.party-grid`, `.muted`, `.row`. The look comes from
`docs/reference/cpq_demo/cpq-style.css`. The header of `styles.css` mentions `docs/style.md`, which does not exist.
The owner has final say on visual changes. Keep existing tokens and class names unless asked.

## 7. API essentials for UI work

Base path `/api/v2`. Every call in the SPA is in `spa/src/api/client.ts`; the route list is in
`src/api/v2_routes.py` and `src/api/acct_routes.py`. `docs/api/V2-API-Contract.md` is **stale** (v2.1, before
quotes and accounts); trust the code.

### 7.1 Configurator core

`POST /families/{family}/configurations/resolve-state` with `{series, selections, changed_field?}`:

- With empty `selections` it seeds the standard (STD) value for every field of the series.
- Returns `selections` (a value for every field), `allowable_options` (per field, valid given all the other
  fields), `standard_defaults`, `reset_fields`, `dropped_fields`, `conflicts`, `ordered_fields`,
  `field_groups` (Dean only; empty for Fybroc), `resolved_codes` and `errors`.
- A user's selection that has become incompatible is **kept**, never silently changed. It appears in
  `conflicts` as `{field, value, conflicts_with[], recommended[]}`; show it and let the user decide.
- `dropped_fields` are fields that no longer apply (not conflicts). `reset_fields` are fields reset to STD.
- Stale responses must be ignored. `ConfiguratorPage` uses a sequence counter (`seq` ref) for this; keep it in
  any new fetch path.

`POST /families/{family}/configured-products/resolve` with `{series, selections, requested_by?}` returns the
`part_number`, `sku`, `configuration_signature`, `existing_configuration`, `configured_product_id`, `bom`,
`pricing` (priced lines), `component_pricing` (every selected component) and `total_price`.

### 7.2 Reading prices

- `component_pricing[]` items: `{component, selection, amount, status, detail}`.
- `status: "found"` with `amount: 0` means standard, no charge. `status: "C/F"` (and `amount: null`) means the
  price is set by an application engineer; show "Contact factory", never `$0`.
- Quote lines carry `pricing_status`: `found`, `partial`, `call_for_price`, `not_found`. The SPA shows
  "Partial, needs review" for `partial`.
- Dean pricing can include **negative** lines (a credit when an item is removed). Do not clamp amounts.
- A configuration with any C/F line or customization request needs engineering review before it can be completed
  (`GET /families/{family}/quotes/{id}/unresolved` lists them).

### 7.3 Quotes, review, orders (see `client.ts` for every call)

Create and edit quotes and lines, customizations per line, parties (contact and ship-to), quote pricing with
loyalty, submit for review, engineering cases (list, claim, resolve a line, request changes, complete), the
distributor's review cases (view, request further review, confirm order), order by case, custom segment codes
(mint, resolve, list), notifications and distributor applications.

## 8. Server-owned rules: the UI must not reimplement these

- Constraints, allowable options, STD defaults, conflicts and conditional applicability.
- PN, SKU and configuration signature. Identical configurations reuse the same product identity.
- Prices, C/F decisions, totals. Display with `money()`; never compute totals in the browser.
- Loyalty discount: `GET /quotes/{id}/pricing`. The tier rate (0, 15, 30 percent) is admin-assigned and applies
  to the merchandise subtotal of fully priced lines only. Unpriced lines are carried at list. The UI never owns
  the rate.
- Brand and site routing: Dean goes to IND, Fybroc to TEL, derived on the server from the saved quote. A quote
  that mixes brands becomes a routing exception for admin.
- Authorization: every action is enforced on the API. Hiding a button is not security.
- Custom segment codes: minted and reused by the server (per grouping, base 36). A code can come back as HTTP 409
  (space full, or width not defined for seal). Show the error; do not retry.

One known client-side mirror: `ConfiguratorPage` has `SEGMENT_FIELDS`, a copy of `SEGMENT_FIELD_ORDER` from
`src/api/dean_identifier.py`, used to find which segment a field belongs to when flagging a Custom option. It can
drift from the server. If you touch this, compare both lists.

## 9. Running and checking UI work

```powershell
# one-time
uv sync --locked
copy config\api.env.example .env          # set CONFIGURATION_TOKEN_SECRET (32+ chars)
# a restored PumpConfiguratorDB is required: see SETUP.md

# terminal 1: API
$env:PYTHONPATH = "."
$env:CONFIGURATION_TOKEN_SECRET = "local-dev-configuration-token-secret-0123456789"
uv run python -m uvicorn src.api.app:app --host 127.0.0.1 --port 8080

# terminal 2: SPA with hot reload
cd spa
npm install
npm run dev            # open http://localhost:5173/app/
```

Before you say a UI change is done:

1. `npm run build` in `spa/` passes (TypeScript strict plus Vite). This is the only automated SPA check.
2. Exercise the change in a browser against the real API, as the roles that matter (switcher in the top bar),
   for **both** a Dean and a Fybroc series when the screen is family-aware.
3. If you changed behavior a CPQ audit covers, run it: `uv run python scripts/audit_cpq_u1.py`, `u2`, `u3`, `u4`,
   `a1`, `a2`, `a3`, `a5`, `a6`, `audit_cpq_custom_codes.py` (API on 127.0.0.1:8080). They test the API, not the
   browser. They are re-runnable and clean up after themselves.
4. `uv run pytest` still passes if you touched Python (108 tests; 14 skip without the workbooks).
5. Do **not** run `scripts/run_all_fybroc_audits.py` for a UI-only change. It takes about 25 minutes and needs
   port 8080 free. It is for changes that touch backend, data or shared schema.

Be honest in your report: say what you ran and what you could only reason about. A build that compiles is not
proof the screen works.

## 10. Where UI work is likely to go (candidates, not an approved backlog)

The owner has not listed the remaining CPQ features. These come from documented gaps and observations. Treat
each as a suggestion to raise with the user, not as permission to start.

| Candidate | Why | Notes |
|---|---|---|
| Whatever the user asks for next | The CPQ is incomplete by the owner's account | Ask for the screen, role and acceptance check |
| SPA phase U5 | Planned: real Entra sign-in, accessibility, concurrency, regression, cutover from `/ui` | Needs the user's go-ahead; sign-in touches `src/api/auth.py` |
| Accessibility pass | Listed in U5; no check exists | Keyboard use, labels, contrast, focus |
| Automated checks | No SPA tests or lint; CI does not build the SPA | Adding Vitest, ESLint or a CI build step is a change to the project: ask first |
| Deep-link refresh | Direct reload of e.g. `/app/quotes/5` is unverified | Test it; FastAPI static mount behavior may need a fix on the server side |
| Context for `me` | `me` is passed as props everywhere | A provider would reduce prop passing; low risk refactor |
| Admin sees no Engineering link | Route gated by role string | Decide with the owner whether admin should oversee read-only |
| Mixed-brand quotes | Currently a routing exception | Product decision D7; do not design around it without the owner |
| Quote PDF layout | No formal quote template in the repo (decision D6) | Interim layout in `orderPdf.ts`; owner provides the format |
| Freight, tax, engineer loyalty | Outside the discount base; engineer quotes get 0 percent | Business rules; owner decides |
| Dean line pricing display | Dean price version V2 is new; re-verify how lines show | Compare against `audit_dean_pricing.py` expectations |

## 11. Rules you must follow in this repository

1. **Python: `uv` only.** `uv run`, `uv add`, `uv sync --locked`. Never `pip install`. SPA packages: `npm` inside `spa/`.
2. **Ask before** pushing, deleting files or data, changing the database, changing dependencies, or adding a tool
   or framework. Say what you intend and why first.
3. **No unrequested refactors or features.** Make the smallest change that does the job and matches the existing
   style (naming, class names, file layout).
4. **Fybroc is frozen** except by explicit owner instruction. Dean changes are additive.
5. **Database:** additive, reviewed migrations only. Never run `sql/01_Create_Database.sql` (drops the database) or
   `sql/24_Create_Quote_Engine.sql` (drops quote tables) against a database with data. Do not delete rows to make
   something pass.
6. **Never weaken an audit or a check** to make new work pass. A regression in the Fybroc gate blocks the work.
7. **Secrets:** never commit `.env`, workbooks (`workbooks/`), database backups (`*.bak`) or `database_backup/`.
   Do not put secrets in code, logs or screenshots.
8. **Scripts** in `scripts/` follow `<verb>_<family>_<subject>.py`, a header docstring (Purpose, Source / inputs,
   Outputs / side effects, Run, Exit code), descriptive names, no milestone codes in new names.
9. **Milestones:** a milestone is not complete until its exit audit passes and an evidence doc is written
   (`docs/evidence/<MILESTONE>/`). UI-only polish does not need that ceremony; a new CPQ phase does. Small change:
   one targeted check, one focused commit. Full change: milestone audit, the Fybroc gate, isolation counts,
   evidence doc, roadmap and register update.
10. **Git:** branch from `main` (`git switch -c feature/<name>`), small commits with clear messages, run the build
    and tests first, `git add` files by name, never force-push `main`. CI must be green (tests, plus a SQL and
    import check). Commit messages say what and why.
11. **Report plainly:** what you changed, what you ran, what you could not verify, and what you need decided.

## 12. Pitfalls already found

- **Custom flags:** the configurator keeps `<SEGMENT>__CUSTOM` flags in a `useRef`. `resolve-state` drops unknown
  keys, so the flags must be merged back into every `resolve` and save call. Keep that behavior.
- **Pending custom requests** are saved when the line is added, then cleared to avoid saving twice.
- **Dean versus Fybroc:** `field_groups` is filled for Dean only, and `SEGMENT_FIELDS` applies to Dean. A screen
  that works for one family can break for the other: test both.
- **Admin cannot claim or edit engineering cases** (read-only oversight). Engineers see only their own site and
  brand queue; filtering by site only in the browser is never enough.
- **Money:** display only. Do not add, round or discount in the browser.
- **TypeScript strictness:** an unused import or variable breaks `npm run build`.
- **Dev header only:** `X-Dev-*` is inert outside development. Do not depend on it for real behavior.
- **`spa/dist` is not in git.** A teammate's fresh clone needs `npm install && npm run build` before `/app` loads.
- **`APP_ENVIRONMENT`:** `auth.py` reads `APP_ENVIRONMENT`; `settings.py` reads `API_ENVIRONMENT`. An unset
  `APP_ENVIRONMENT` means development (open admin). Do not deploy anything public in that state.
- **Windows shell:** commands here are PowerShell. Long output can be swallowed; write results to a file when needed.

## 13. Starting a session

Suggested opening for the teammate (paste to Claude):

> Read `docs/CLAUDE_HANDOFF.md`, then `docs/PROJECT_MASTER_ROADMAP.md` section 12A. We are working on the CPQ
> UI in `spa/`. Today's goal: *(say it in one or two sentences, and name the role and family involved)*.
> Before changing anything, tell me which files you will touch and how you will check the result. Ask me before
> pushing.

Claude's first moves should be: confirm the API and database run (`/docs` loads, `/me` returns), open the page
in question in the browser, read the page's source and the endpoints it calls, then propose a plan.

## 14. What this document could not verify

- I read `client.ts`, `App.tsx`, the API models and `auth.py` in full. I did **not** read the bodies of most pages
  (`ConfiguratorPage`, `QuoteWorkspacePage`, `ApplicationsQueuePage`, the modals, `orderPdf.ts`) or the reference demo
  files. Read a page before changing it.
- I did not run the SPA or the API for this document. Behavior is from code and the exit documents.
- Deep-link refresh behavior under `/app` is untested.
- The remaining CPQ feature list does not exist yet; section 10 is inference.
- The owner's requirements for the SPA are in `docs/design/CPQ_SPA_AGENT_HANDOFF.md` (v1.1, written for an earlier
  agent). Its sections on roles, routing and review are still the best statement of intent. Some of its open
  decisions (D1 to D7 in `CPQ_SPA_BASELINE_AND_GAP.md`) were settled in code by the later phases; check the exit
  docs in `docs/evidence/CPQ_U1` to `CPQ_U4` and `CPQ_ADJUSTMENTS` before treating any as open.

## 15. Document index

| Need | File |
|---|---|
| Status, what is done and what remains | `docs/PROJECT_MASTER_ROADMAP.md` (section 12A) |
| Azure deployment plan | `docs/PROJECT_MASTER_ROADMAP.md` (section 12B) |
| Per-milestone status | `docs/progress/MilestoneRegister.md` |
| SPA gap analysis and phase plan | `docs/design/CPQ_SPA_BASELINE_AND_GAP.md` |
| The owner's SPA requirements | `docs/design/CPQ_SPA_AGENT_HANDOFF.md` |
| SPA phase designs and exit evidence | `docs/design/CPQ_SPA_U1_DESIGN.md` to `U4`, `docs/evidence/CPQ_U1` to `CPQ_U4`, `CPQ_ADJUSTMENTS` |
| Database tables | `docs/database_architecture.md` |
| All scripts and audits | `scripts/README.md` |
| Open engineering questions | `docs/evidence/DEAN_ENGINEERING_QUESTIONS.md` |
| Machine setup | `SETUP.md`, `docs/Pump_Configurator_Project_Guide.pdf` |
