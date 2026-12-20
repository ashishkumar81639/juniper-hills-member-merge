# High-level design

What the service does and why it is built this way. Details are in the [LLD](LLD.md); scaling is in
[ARCHITECTURE.md](../ARCHITECTURE.md).

## Problem

One person can appear in the vendor's export under several IDs, records arrive late and out of
order, and duplicates disagree. Care managers need one trusted record per person and a call list
they can act on.

Two mistakes matter most: **merging two different people** and **calling someone who must not be
called**. When the service is unsure, it does neither.

## Core idea

`golden record = f(stored source versions, human decisions, rules)`

Source versions are never changed, and golden records are never edited by hand: they are recomputed.
Safe replays, any arrival order, undoing a merge and changing a rule all follow from this.

```mermaid
flowchart LR
  P["Export page"] --> V["Store each distinct<br/>record version once"]
  V --> R["Group versions into people"]
  H["Human decisions"] --> R
  R --> G["Golden record"]
  G --> W["Worklist"]
  G --> L["Lookup"]
```

## Why loading twice changes nothing

```mermaid
sequenceDiagram
  participant C as Caller
  participant S as Service
  participant D as Postgres
  C->>S: Push a page
  S->>D: Store new record versions, build golden records
  S-->>C: new 50, unchanged 0
  C->>S: Push the same page again
  S->>D: Same hashes, so only last-seen dates can move
  S-->>C: new 0, unchanged 50
```

## Decisions and trade-offs

| Decision | Instead of | Why | Cost |
|---|---|---|---|
| Version key is a hash of the record's content | Record ID + contact time | Contact time can be null, and a record can change without a new contact | A harmless vendor formatting change makes a new version |
| Merge automatically only when every signal agrees | A similarity score | A wrong merge is worse than a missed one, and the rule can be explained | More pairs for people to review |
| Revoked and deceased beat newer values, across all versions and records | Newest always wins | Calling that person is the worst outcome | Nothing in the service can restore consent yet; Compliance must define how |
| Unsure match with an opted-out person is not called | Treat them as unrelated | It may be the same person | Someone callable can wait for a reviewer |
| Tenant comes from the API key or login | A tenant header | Anyone could type a header | Keys must be issued and rotated |
| Care managers log in and see only their own members | Sharing the API key | One person can be removed, and reads show who looked | Passwords to manage until there is company sign-in |
| The daily schedule runs inside the app | The host's cron | Works on any host | The app must be running |
| One write lock per tenant | Finer locks | Simple, and correct under concurrent pushes | Limits write speed at 5M records |
| PostgreSQL only | Queue or lakehouse now | 213,000 members and 25 care managers fit easily | Writes scale up, not out |

## Safety

- Member IDs travel in request bodies. Paths only use our own opaque IDs.
- Logs are built from a fixed list of fields. Errors name fields, never values.
- Every read of member data is audited with opaque IDs.
- Another tenant's ID looks exactly like an ID that does not exist.
