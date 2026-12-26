# Architecture Notes

## Current design: "cron job + ETL into PostgreSQL"

The core pattern — scrape periodically, write into a relational DB — is well-understood and appropriate for this use case. The DB itself is not the bottleneck; PostgreSQL handles millions of rows easily. The ceiling is the ingestion pipeline.

### What works well

- PostgreSQL + SQLAlchemy is a solid foundation that won't need to change at any realistic scale.
- Idempotent sync (`description IS NULL` gating, `next`/`delta` scheduling) means crashes don't corrupt state.
- Many-to-many video/source modeling is correct.
- Clean module separation.

### Honest limits

**Sequential scraping is the ceiling.** Per-video `extract_info` calls are done one at a time, network-bound. 10k videos = 10k HTTP round trips in series. This can take hours and will hit YouTube rate limits before finishing at volume.

**No job queue.** Everything lives in one CLI invocation. No concurrency, no retry queue, no worker pool. If it crashes halfway through a large sync, idempotency softens the blow but all in-progress work is lost.

**yt-dlp is a scraper, not an API.** YouTube actively fights it. At scale: CAPTCHAs, IP bans, format breakage. No proxy rotation or cookie management is wired in beyond basic params.

**Scheduling is exogenous.** The `next`/`delta` fields store intent, but there is no daemon — cron or manual invocation drives everything. If any single sync run takes longer than `delta`, scheduling drifts.

### Scale verdict

| Scale | Verdict |
|---|---|
| Tens of channels, low thousands of videos, nightly runs | Completely fine as-is |
| Hundreds of channels, hundreds of thousands of videos, multiple syncs/day | Needs async/concurrent extraction and a job queue (Celery, RQ, etc.) |

For the current use case this architecture is well-matched. Simplicity is a feature — adding a job queue you don't need creates operational overhead that would dwarf the gains.

### If scale becomes a problem, in priority order

1. **Parallelize `enrich`** — run per-video `extract_info` calls concurrently (e.g. `ThreadPoolExecutor`) with a modest concurrency cap (4–8) to stay under rate limits. Highest leverage, lowest change.
2. **Add a job queue** (RQ or Celery) — lets workers run independently, survive restarts, and distribute across machines.
3. **Proxy rotation / cookie pool** — necessary before hitting YouTube at high volume regardless of the above.
