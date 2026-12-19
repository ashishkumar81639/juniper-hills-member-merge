# AI usage

Tool: Claude Code (Claude Opus 5.5).

Used for: discussing the design, writing the code, tests and documents from that design, and
checking the result against the provided export.

## AI output that was rejected or fixed

| # | AI output | Problem | What was done |
|---|---|---|---|
| 1 | Tenant taken from an `X-Tenant-ID` header | On a public URL anyone could type another tenant's name | Tenant comes only from a hashed API key |
| 2 | Version key `(mbr_id, event time)` | Contact time can be null, and a record can change without a new contact | Key is a hash of the record's content; event time only orders versions |
| 3 | Ties between versions broken by arrival time | The same pages in another order gave a different winner | Ties use the export date, then "revoked", then the hash |
| 4 | Missing contact time replaced by the export date | A never-contacted version could beat a real, later contact | Missing sorts as oldest; consent from the newest export always counts |
| 5 | Blocks over 50 records skipped | A common surname could silently undo correct merges | The cap applies only to review suggestions, never to automatic merges |
| 6 | A redirect table for old golden IDs | It depended on the order of merges and needed loop protection | Each record keeps the ID it has alone, which resolves any old ID |
| 7 | Five AI agents building in parallel | Mismatched interfaces were the largest risk | Built in one pass, slice by slice |
| 8 | Vendor pull sent an empty `Bearer` header when no token was set | Invalid HTTP; unit tests with fakes missed it, running the container found it | Header sent only with a token; test over real HTTP added |
| 9 | An unsure match to a person who opted out could still be called | A missed merge could lead to calling someone who said no | Found in review: kept off worklists until a human answers |
| 10 | Any tenant could pull the mock vendor's invented people | One call could mix fake members into a real tenant | Found in review: only the demo tenant may pull the mock |

## What I did myself

**Decisions I made**

- **Stack.** FastAPI with SQLAlchemy, and one PostgreSQL database. I chose Postgres over a NoSQL or OLAP
  store because 213,000 members need transactions and indexed lookups more than elasticity. No Kafka
  until the scale needs it.
- **Matching.** No single ID is trusted. Merge automatically only when several strong signals agree; send
  partial matches to a review queue; keep merge history so a bad merge can be undone.
- **Conflicts.** The newest event time wins, not arrival order. `revoked` from any source blocks contact,
  because calling someone who opted out is worse than missing one call.
- **Privacy.** Member lookups are a `POST` with the ID in the body, so IDs stay out of URLs and logs.
- **Scheduled pull.** A daily job starts the pull and the service fetches the pages. Claude had made
  loading pages by hand the main route, and I rejected that.

- **Logins.** Care managers must not share an API key. I asked for a username and password login; each
  login sees only its own members and expires.
- **No vendor lock-in.** The daily job first used the hosting provider's cron. I had it moved into the app.

**How I steered the AI**

- I asked for a design built around failure cases instead of the sample file, kept simple, with mistakes
  that can be corrected later.
- The first design used synchronous database access. I pushed back because it would not hold up at larger
  scale, and we moved to async.
- I asked what happens when a record is on two pages, or new data arrives while an export is being read.
- I kept the Kubernetes manifests in when they had been left out, and switched the project from pip to uv.

Claude helped me work through the Stage 1 decisions, proposed many of the detailed rules, and wrote the code. I am responsible for the result and will
answer for every decision in it.
