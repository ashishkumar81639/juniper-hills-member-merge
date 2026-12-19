# Scaling to 5M records per tenant

```mermaid
flowchart LR
    V[Vendor API] -->|paced| C[Connector]
    C -->|raw page| O[(Object storage)]
    C -->|one message per page| Q[[Bounded queue]]
    Q --> W[Workers]
    W -->|bulk writes| P[(Postgres)]
    P --> R[Read replicas] --> A[API pods]
    Q -. full: slow down .-> C
```

This describes the next step, not what is deployed.

**First bottleneck: the vendor.** 100,000 pages at 2.5 requests/second take 11 hours, which misses the 08:30 list whatever we build. We need a changed-since feed, a bulk file or a higher limit.

**Queue.** The connector saves each raw page and queues a pointer to it, so messages carry no member data. Workers run the same page function as today. Delivery can be at-least-once, because replaying a page changes nothing. Pages that keep failing go to a dead-letter queue.

**Backpressure.** The queue is bounded. When its depth or database latency rises, the connector pauses; nothing is dropped, because the vendor still has the export. Workers scale on queue age.

**Locks.** Today one lock per tenant serialises writes. That becomes the limit, so split work in two: landing rows in parallel, then resolving people partitioned by last name and birth year. Phone matches cross partitions, so they run as a second pass.

**Writes.** `COPY` into a staging table, then one set-based upsert, with tables partitioned by tenant. Publish a finished export in one switch, so a call list never mixes two days.

**What Postgres gives up.** Writes scale up, not out: one primary. Large history scans compete with lookups. Version history grows fastest, so old raw versions move to object storage. In return we keep transactions, which make replay, merge and unmerge safe, and one system to run. Past roughly 100M records per tenant, I would move history and matching to a lakehouse and keep Postgres for serving.
