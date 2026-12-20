# Juniper Hills Member Merge

Takes paginated member exports, merges duplicate records into one trusted record per person, and
gives each care manager a call list in priority order. Sending the same export twice changes nothing.

Python 3.12, FastAPI, PostgreSQL. Design: [HLD](docs/HLD.md), [LLD](docs/LLD.md). Scaling:
[ARCHITECTURE.md](ARCHITECTURE.md).

**Live:** https://api-production-caeb29c7.up.railway.app ([Swagger](https://api-production-caeb29c7.up.railway.app/docs), [ReDoc](https://api-production-caeb29c7.up.railway.app/redoc),
[health](https://api-production-caeb29c7.up.railway.app/healthz), [readiness](https://api-production-caeb29c7.up.railway.app/readyz)). Data routes need an API key.

```mermaid
flowchart LR
    T[Daily schedule] -->|start| S[Ingest and merge service]
    V[Corvana API] -->|pages, over HTTP| S
    S <--> D[(PostgreSQL)]
    S --> W[Care-manager worklist app]
    S --> G[Agents: lookups]
    S <--> R[Reviewers: unsure matches]
```

## Run it

```sh
docker compose up --build          # API on http://localhost:8000, docs on /docs

export API=http://localhost:8000
export KEY=local-demo-key          # local only; see .env.example to set your own
```

Load an export (files are not in this repo), in any order and as often as you like:

```sh
for n in 1 2 3; do
  curl -s -X POST $API/v1/ingest/pages -H "Authorization: Bearer $KEY" \
    -H 'Content-Type: application/json' --data-binary @members_page_$n.json
done
```

No files? Pull generated people from the built-in mock vendor, which has its own tenant:

```sh
curl -s -X POST $API/v1/ingest/runs -H "Authorization: Bearer local-mock-key"
curl -s "$API/v1/care-managers/Mock%20Manager%201/worklist?limit=3" -H "Authorization: Bearer local-mock-key"
```

Tests, against a real Postgres:

```sh
docker compose up -d db && uv sync && uv run pytest
```

## How data arrives

Every day at 10:00 UTC, early enough for the 08:30 call list in New York, the service fetches every page
from the tenant's vendor API: paced, retried, and resumed if it fails. The schedule (`DAILY_PULL_UTC`) runs
inside the app, so it works on any host. `POST /v1/ingest/runs` starts the same pull at any time. On
Kubernetes, leave the setting empty and use `k8s/cronjob-ingest.yaml` instead. Each tenant has its own vendor address and token (`VENDOR_SOURCES`).

The vendor's documented address does not exist, so on the live deployment a small private server
([deploy/vendor](deploy/vendor)) serves the provided export over HTTP, with a token and the documented
rate limit.

`POST /v1/ingest/pages` is a fallback for loading a file by hand, and uses the same code. It is left out
of `/docs` so that nobody loads the example by accident.

## Vendor formats: v1 and v2

Each record states its own version, so one page can mix both. An adapter (`app/ingest/adapters.py`)
translates each format into our own `Member`; validation, matching and the worklist never see the
vendor's format.

**Cutover.** Set `ACCEPTED_SCHEMA_VERSIONS=["v2"]` and restart. Stored records are not affected. A late v1
record is quarantined, and holds its member only if it said revoked or deceased.

**Rollback.** Set it back to `["v1","v2"]`, restart, and call `POST /v1/quarantine/replay` until no
`retired_schema_version` records are left. Don't roll back the code: the older version can't read this feed
and does not keep disenrolled people off the list.

## Who can do what

| Caller | Signs in with | Can do |
|---|---|---|
| System (worklist app, agent, operations) | The tenant's API key | Everything in its tenant |
| Care manager | Username and password, `POST /v1/login` | See their own members and worklist, report calls |

A login lasts 8 hours (`SESSION_HOURS`) and ends at once with `POST /v1/logout`. In `/docs`, use the
**Authorize** button. Create a login with the API key:

```sh
curl -s -X POST $API/v1/users -H "Authorization: Bearer $KEY" -H 'Content-Type: application/json' \
  -d '{"username": "tester.a", "password": "a-long-made-up-password", "care_manager": "Tester A."}'
```

## Endpoints

`/docs` has every field and error code (also as [docs/openapi.json](docs/openapi.json)). All data
routes need `Authorization: Bearer <API key or login token>`.

| | |
|---|---|
| `POST /v1/login`, `POST /v1/logout`, `POST /v1/users` | Care-manager logins |
| `POST /v1/ingest/runs`, `GET /v1/ingest/runs/{run_id}` | Pull a full export in the background; progress |
| `POST /v1/ingest/pages` | Fallback: load one page by hand |
| `POST /v1/ingest/claims` | Store claims as evidence |
| `POST /v1/members/lookup` | Find a member by vendor ID, sent in the body |
| `GET /v1/members/{golden_id}`, `.../history` | One member with lineage; merges and decisions |
| `GET /v1/members?care_manager=` | Everyone, including people who must not be called |
| `GET /v1/care-managers/{name}/worklist` | Who to call next |
| `POST /v1/outcomes` | Report a call |
| `GET /v1/review-items`, `POST .../{id}/decision` | Unsure matches; answer one |
| `POST /v1/overrides/match` | Undo a wrong merge or force a missed one |
| `GET /v1/quarantine`, `POST .../{id}/dismiss`, `POST .../replay` | Bad records |
| `GET /admin/status`, `GET /admin` | Counts; the page logs in with any username and the key as password |
| `GET /healthz`, `/readyz`, `/metrics` | Open, no member data |

```sh
curl -s -X POST $API/v1/members/lookup -H "Authorization: Bearer $KEY" \
  -H 'Content-Type: application/json' -d '{"source_record_id": "T-1"}'
```

## How it works

```mermaid
flowchart TD
    P[Page arrives] --> H[Hash each record]
    H --> K{Valid?}
    K -- no --> Q[Quarantine; put a known member on hold]
    K -- yes --> N[Store the version if its hash is new; otherwise move its last-seen date]
    N --> F[Find everyone it could belong with, from any page]
    Q --> F
    F --> M[Group records into people]
    M --> S[Choose each value; note where it came from]
    S --> E{May we call?}
    E -- yes --> W[Worklist]
    E -- no --> X[Lookup only, with the reason]
```

All of this is one transaction per page. Golden records are never edited: they are recomputed from
the stored versions plus human decisions. That one idea gives safe replays, any page order, and undo.

**Same person?**

```mermaid
flowchart TD
    A[Two records share last name or phone, and birth year] --> B{Sex differs?}
    B -- yes --> N[Keep separate]
    B -- no --> C{Last name, phone and sex equal, and first names fit?}
    C -- yes --> M[Merge automatically]
    C -- no --> D{Two of last name, phone, first name agree?}
    D -- yes --> R[Keep separate and ask a person]
    D -- no --> N
```

First names fit when they are equal, one starts with the other (3+ letters), or they are a known
nickname pair. A group merges only if *every* pair in it fits: "Jon" fits both Jonathan and Jonas, so
those three are not merged. Human answers always win and survive later exports.

**Which value wins?** The latest vendor timestamp (`source_updated_at` in v2, `extracted_at` in v1); v2 wins a
tie. Records without one (the first exports) count as older, and compare by contact time in UTC.
Exceptions, on purpose:

| Field | Rule |
|---|---|
| Consent | A withdrawal sticks: `revoked` in any version of any of the person's records wins, even over a later `granted`. `unknown` means not asked, so it never blocks |
| Deceased | One valid report is enough, even if a later one disagrees (flagged) |
| Open gaps | All gaps from the newest export, because gaps are "as of" the export date. A record missing from a feed with vendor timestamps keeps its gaps |

**Who is on a worklist?** Not: revoked, deceased, pending, disenrolled, on hold, possibly the
same person as someone revoked or deceased, or without an open CBP, EED or
BCS-E gap. Order: wrong numbers last, then higher risk, more gaps, longest since contact (never
contacted first).

**Safety.** The tenant comes only from the API key or login; another tenant's ID returns 404. Logs are built
from a fixed list of fields and use route templates, not URLs. Errors name fields, never values.

## Data issues found in the export

115 records became 112 people. Loading it twice gave identical results.

| Issue | Handling |
|---|---|
| Three people appear twice, under two IDs and a nickname | Merged automatically: every signal agrees |
| Same full name, different birth year | Kept separate |
| Phone numbers shared by different people | A phone alone never merges |
| Duplicates disagree on care manager (2 people) | Newest wins, a tie goes to the lowest ID; flagged |
| Duplicates disagree on consent (2 people) and gaps (1) | Rules above |
| Contact times after the export date (2 people) | Kept and flagged; capped at the export date for ordering |
| No contact time (23 records) | Never contacted, so first among equals |
| Mixed UTC offsets | Converted to UTC |
| 14 revoked, 3 deceased, 1 pending | Off the worklists; lookups show why |
| Last outcome was a wrong number (21 people) | Called last, flagged `verify_phone` |
| All claims have the same lab code | Stored only; no mapping to a measure was given |

## Assumptions to confirm

1. An export with a `snapshot_date` is a full snapshot: someone missing from a newer one is flagged, not
   deleted. One without it may hold only changes, so nobody is flagged.
2. A page without a `snapshot_date` gets the day of the pull, or, loaded by hand, its latest vendor timestamp.
3. Pending members are not called.
4. A record without `schema_version` is v1. An unknown version is quarantined.
5. An ID that now describes a different person stays on hold until a reviewer accepts the change.
6. `left_voicemail`, which the v2 changelog does not list, means `voicemail`.
7. A time without a timezone is not used for ordering.

## Cut, and known limits

- **The vendor is a stand-in.** The pull runs over real HTTP, but against our own server, because the documented address does not exist.
- **An unsure pair stays two people until someone answers.** If one is revoked or deceased, the other is kept off worklists too (`possible_match_opted_out`).
- **Bad records hold their member** until someone dismisses or replays them, even if a good export follows.
- **A record skipped because the export shifted backwards** is caught only by the next export.
- Single field corrections, company sign-in (SSO), password reset, login rate limiting, schema migrations and closing gaps from claims are not built.
- **Kubernetes manifests** (`k8s/`) pass schema validation but have not been run in a cluster.

After changing a matching or survivorship rule: `python -m app.rebuild --tenant <id>`.
