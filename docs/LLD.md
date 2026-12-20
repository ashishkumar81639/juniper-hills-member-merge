# Low-level design

How the code works. Read the [HLD](HLD.md) first.

## Code map

```mermaid
flowchart TD
  API["app/api<br/>routes"] --> AUTH["app/auth.py<br/>key to tenant"]
  API --> RUNS["app/ingest/runs.py<br/>exports and pages"]
  PULL["app/ingest/pull.py and sources.py<br/>vendor pull"] --> RUNS
  RUNS --> PIPE["app/ingest/pipeline.py<br/>store versions"]
  PIPE --> GOLD["app/ingest/golden.py<br/>recompute people"]
  API --> GOLD
  GOLD --> DOM["app/domain<br/>pure rules, no database"]
  GOLD --> DB[("PostgreSQL")]
  PIPE --> DB
```

## Tables

Every table of member data starts its key or its queries with `tenant_id`.

| Table | Holds |
|---|---|
| `tenants` | Tenant and the hash of its API key |
| `users`, `login_sessions` | Care-manager logins; hashes only, never passwords or tokens |
| `ingest_runs`, `ingest_pages` | Which exports and pages arrived |
| `source_versions` | Every distinct content of every source record |
| `quarantine` | Records we could not trust, with a reason |
| `member_links` | Source record to golden record |
| `golden_members` | The merged person, why they can or can't be called, and sort keys |
| `review_items` | Questions for a human |
| `match_overrides`, `version_overrides` | The answers |
| `contact_outcomes`, `claims` | Reported calls; claims as evidence |
| `audit_events` | Merges, splits, decisions and reads |

## One page

One transaction, under the tenant's lock.

```mermaid
sequenceDiagram
  participant P as pipeline.py
  participant G as golden.py
  participant R as domain rules
  participant D as Postgres
  P->>D: take the tenant lock
  loop each record
    P->>R: validate
    Note over P: hash the raw content
  end
  P->>D: store good versions, quarantine bad records
  P->>G: rebuild the people touched
  G->>D: load them and everyone they could match, from any page
  G->>R: match, choose values, eligibility, priority
  G->>D: save what changed, with audit events
  P->>D: commit everything together
```

**Bad fields.** A bad ID, name, birth year, consent or enrollment quarantines the record and holds
its member if known, because the bad record might have said "revoked". Other bad fields become null
with a flag.

## Matching

Records are compared only if they share last name + birth year, or phone + birth year. Merged
groups must agree pairwise:

```mermaid
flowchart LR
  A["Jonathan"] ---|fits| B["Jon"]
  B ---|fits| C["Jonas"]
  A -.-|does not fit| C
  C --> X["No merge: all three stay separate<br/>and go to review"]
```

**Golden ID.** Each record has the ID it would have alone, derived from a secret and its key. A
group uses the ID of its lowest record key, and any older ID still finds the group. No redirect
table is needed, and a full rebuild gives the same IDs.

## Which value wins

1. Within one source record: latest vendor timestamp, then v2 over v1, then newest contact time, then
   newest export, then "revoked", then the hash.
   Arrival time is never used, because it would make the result depend on page order.
2. Across a person's records: the newest record wins, except consent (strictest), deceased (sticky)
   and gaps (all from the newest export).

Each value stores its record and rule in `lineage`.

## Worklist

```mermaid
flowchart TD
  G["Golden record"] --> E{"Revoked, deceased, pending, on hold,<br/>possible match to an opted-out person,<br/>or no open gap?"}
  E -->|yes| X["Not listed. Lookup shows the reason"]
  E -->|no| S["1. Wrong numbers last<br/>2. Higher risk<br/>3. More open gaps<br/>4. Longest since contact<br/>5. Golden ID"]
```

## Vendor pull

```mermaid
stateDiagram-v2
  [*] --> running
  running --> failed: vendor error or shutdown
  failed --> running: start again within 12 hours, resumes
  running --> complete: all pages, nothing moved
  running --> inconsistent: still wrong after a second read
```

Requests are paced at 2.5 per second. A 429 waits for `Retry-After`; network and 5xx errors back off,
up to five attempts. A run with no progress for five minutes can be taken over.

`app/scheduler.py` starts the daily pull. Every minute it asks the database whether today's pull has
happened, so a restart or a second replica neither skips a day nor pulls twice. A failed pull is retried
after 15 minutes.
