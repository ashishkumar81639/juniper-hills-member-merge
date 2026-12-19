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

- **Set the direction.** I asked for a design built around failure cases instead of the sample file,
  kept simple, and with mistakes that can be corrected later.
- **Challenged the design.** The first version used synchronous database access. I pushed back because
  it would not hold up at larger scale, and we moved to async.
- **Asked what could go wrong.** For example: the same record on two pages, or new data arriving while
  an export is being read.
- **Set the scope.** I made a live API pull a requirement alongside file loading, and kept the
  Kubernetes manifests in when they had been left out.
- **Rejected hand-loading as the main route.** Claude had made pushing pages by hand the way data came in.
  Real exports should arrive on their own, so a daily job now starts the pull and the service fetches the pages.
- **Chose the tooling.** I switched the project from pip to uv.

Claude proposed many of the detailed rules and wrote the code. I am responsible for the result and will
answer for every decision in it.
