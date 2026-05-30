# mdf-analysis — Clinic Analytics Pipeline

## What This Project Is

A Python-based analytics pipeline for a dental clinic, replacing a live n8n workflow that hits the Dentally APAC API. It produces daily KPI snapshots (income, debt, patient stats, appointments) and writes them to Firestore, where the clinic's frontend dashboard reads them.

The migration is phased — n8n stays live until the Python pipeline is validated. Do not break the Firestore schema or the frontend will go dark.

## Key External Services

| Service | Detail |
|---|---|
| **Dentally API** | `https://api.apac.dentally.com/v1` — APAC instance |
| **Dentally Site ID** | `32bc4e7a-50ca-4020-8e54-72e1578f1e5c` |
| **GCP Project (prod)** | `stock-management-cb644` |
| **GCP Project (dev)** | `stock1-management-dev` |
| **Firestore collection** | `kpi_snapshots` — live, frontend reads this |
| **Firestore shadow** | `kpi_snapshots_v2` — Python writes here during validation |
| **Practitioners sub-collection** | `practitioners/{id}/kpi_snapshots` |

## Firestore Schema Contract (DO NOT CHANGE)

The frontend reads `kpi_snapshots` ordered by `createdAt desc`. Document IDs are `YYYY-MM-DD`. The `createdAt` field is a Firestore Timestamp set to **8:00am AEST** on the report date (clinic is in Mildura, VIC — AEST/AEDT UTC+10/+11). This ensures the frontend's month-grouping (`format(createdAt, 'yyyy-MM')`) is unambiguous.

Fields that are entered manually (NOT pulled from Dentally) and must be preserved on every write:
- `googleReviews`
- `npsScore`
- `avgLifetimeValue`

## Phase Status

| Phase | Status | Description |
|---|---|---|
| **Phase 1** | ✅ Complete | Python fetchers validated against n8n on 2026-04-25 — all fields match |
| **Phase 2** | In progress | Firestore writer + Cloud Run Job + Cloud Scheduler |
| **Phase 3** | Not started | FastAPI endpoints on Cloud Run Service |
| **Phase 4** | Not started | Claude chatbot / skill (interface TBD) |

## Phase 1 Validation Results (2026-04-25)

All 52 KPI fields validated against live n8n output. Remaining differences are pure timing (invoices created between runs) — not bugs.

**Confirmed correct:**
- All takings fields (cash, eftpos, claim, stripe, bank transfer, other) ✅
- All debt fields including aging buckets ✅
- All appointment stats (FTA, cancelled, hours, online bookings, unique patients) ✅
- All patient stats (active, lapsed, rebooked, recalls, referrals, GDPR) ✅
- Emergency stats (visits, revenue, codes, co-treatments) ✅
- `income` from `/invoices` is correct — n8n's higher value is due to newer invoices at time of run ✅
- `eph` = income / hoursWorked ✅
- 44 unit tests passing ✅

**Key formula fixes made during Phase 1:**
- `ftaPercentage` = ftaNumbers / completedAppointments (not total incl. cancelled)
- `cancelledPercentage` = cancelledNotRebooked / completedAppointments (not allCancelled / allTotal)
- `marketingConsentPercentage` uses `p.marketing` (GDPR consent), not receiveEmail
- Patient counts iterate all patients and inspect fields directly (Dentally ignores filter params)

## Architecture

```
dentally/          # API fetchers — one file per domain, return flat dicts
aggregator/        # Pure calculation layer — no API calls, just data transformation
firestore/         # Firestore client + idempotent writer
validation/        # Comparator between Python output and live n8n Firestore docs
jobs/              # Entrypoints: shadow_run.py (Phase 1), daily_sync.py (Phase 2+)
api/               # FastAPI layer (Phase 3)
scripts/           # One-shot utilities (backfill, etc.)
tests/             # Unit tests with mocked httpx (respx) and Firestore
deploy/            # Dockerfile, cloudbuild.yaml, Cloud Scheduler config
```

## Critical Design Decisions

- **Document ID = `YYYY-MM-DD`**: idempotent reruns, safe backfills. Never use auto-generated IDs.
- **Sync Python + ThreadPoolExecutor**: the four domain fetchers run in parallel threads. No async/await — adequate for a daily batch job.
- **Pagination via `client.paginate()`**: the core fix over n8n's record-by-record subworkflows. All bulk data comes through the paginator in `dentally/client.py`.
- **`shadow_mode = True` in Phase 1**: controlled by `settings.shadow_mode`. Flip to `False` for Phase 2 writes. Never hardcode writes.
- **Secrets via GCP Secret Manager in prod**: local dev uses `.env` + `pydantic-settings`. Never commit `.env` or any service account key file.
- **Preserve manual fields on write**: `firestore/writer.py` reads the existing doc before writing and merges back the manual fields listed above.

## Running Locally

```bash
# Install deps
pip install -r requirements.txt

# Copy and fill in secrets
cp .env.example .env

# Run shadow mode (no writes, prints diff vs live n8n data)
python -m jobs.shadow_run

# Run tests
pytest tests/

# Backfill a historical month (dry-run, no writes)
python scripts/backfill_month.py --month 2026-03 --dry-run
```

## Phase 2 Cutover Checklist (do not proceed until all checked)

- [x] Zero `DIVERGED` fields — all fields validated on 2026-04-25
- [x] No `MISSING_IN_PYTHON` fields that the frontend displays
- [ ] Firestore writer implemented and writing to `kpi_snapshots_v2`
- [ ] Cloud Run Job + Cloud Scheduler configured and running daily at 8am AEST
- [ ] Manual spot-check of 3 historical months via `backfill_month.py`
- [ ] Cutover on a Sunday morning (low traffic)
- [ ] n8n workflow disabled (not deleted) — keep as rollback for 2 weeks

## Dependencies

```
httpx>=0.27          # HTTP client
tenacity>=8.3        # Retry with backoff
pydantic>=2.7
pydantic-settings
google-cloud-firestore>=2.16
structlog>=24.0      # Structured JSON logs for Cloud Logging
fastapi>=0.111       # Phase 3 only
uvicorn[standard]    # Phase 3 only
pytest>=8.2
respx                # httpx mock for tests
```

## Full Plan

See `/Users/jyoti/.claude/plans/plan-first-curried-pudding.md` for the complete phased plan with implementation details.
