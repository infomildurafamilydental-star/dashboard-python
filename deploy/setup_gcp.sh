#!/usr/bin/env bash
# ---------------------------------------------------------------------------
# setup_gcp.sh — provision GCP resources for the mdf-analysis KPI pipeline
#
# Usage (dev only — safe to run at any time):
#   ./deploy/setup_gcp.sh
#
# Prod is BLOCKED by default. Only unblock after full dev validation:
#   ./deploy/setup_gcp.sh --project stock-management-cb644 --allow-prod
#
# Idempotent: safe to re-run. Existing resources are updated, not recreated.
# ---------------------------------------------------------------------------
set -euo pipefail

PROD_PROJECT="stock-management-cb644"
DEV_PROJECT="stock1-management-dev"

# ── Parse args ──────────────────────────────────────────────────────────────
PROJECT="${DEV_PROJECT}"
ALLOW_PROD=false
while [[ $# -gt 0 ]]; do
  case "$1" in
    --project)    PROJECT="$2"; shift 2 ;;
    --allow-prod) ALLOW_PROD=true; shift ;;
    *) echo "Unknown arg: $1"; exit 1 ;;
  esac
done

# ── Prod guard ───────────────────────────────────────────────────────────────
if [[ "$PROJECT" == "$PROD_PROJECT" ]]; then
  if [[ "$ALLOW_PROD" != "true" ]]; then
    echo "ERROR: Prod project detected. Pass --allow-prod to confirm you intend to touch prod."
    echo "       Run dev first: ./deploy/setup_gcp.sh"
    exit 1
  fi
  echo "WARNING: Targeting PROD project ${PROD_PROJECT}"
  echo "Press Ctrl-C within 5 seconds to abort ..."
  sleep 5
fi

REGION="australia-southeast1"
SA_NAME="mdf-pipeline"
SA_EMAIL="${SA_NAME}@${PROJECT}.iam.gserviceaccount.com"
IMAGE="australia-southeast1-docker.pkg.dev/${PROJECT}/mdf-analysis/pipeline:latest"
JOB_NAME="mdf-kpi-sync"
SCHEDULER_JOB="mdf-kpi-sync-daily"
SECRET_NAME="dentally-api-key"

# Shadow mode on first deploy (dev); set to false manually after validation.
# For prod, run: gcloud run jobs update mdf-kpi-sync --update-env-vars SHADOW_MODE=false ...
SHADOW_MODE="true"

echo "==> Project: ${PROJECT}"
echo "==> Region:  ${REGION}"
echo ""

# ── 1. Enable APIs ───────────────────────────────────────────────────────────
echo "--- Enabling APIs ---"
gcloud services enable \
  run.googleapis.com \
  cloudscheduler.googleapis.com \
  secretmanager.googleapis.com \
  artifactregistry.googleapis.com \
  cloudbuild.googleapis.com \
  --project="${PROJECT}"

# ── 2. Artifact Registry repo ────────────────────────────────────────────────
echo "--- Artifact Registry ---"
gcloud artifacts repositories create mdf-analysis \
  --repository-format=docker \
  --location="${REGION}" \
  --description="mdf-analysis pipeline images" \
  --project="${PROJECT}" 2>/dev/null || echo "  (repo already exists)"

# ── 3. Service account ───────────────────────────────────────────────────────
echo "--- Service account ---"
gcloud iam service-accounts create "${SA_NAME}" \
  --display-name="MDF Pipeline SA" \
  --project="${PROJECT}" 2>/dev/null || echo "  (SA already exists)"

# ── 4. IAM bindings (requires project IAM admin — skip and print for owner) ───
echo "--- IAM bindings ---"
echo "  SKIPPED: binding IAM roles requires project owner/IAM-admin rights."
echo "  Send the following 3 commands to your GCP project owner to run once:"
echo ""
echo "  ┌─────────────────────────────────────────────────────────────────────"
for ROLE in roles/datastore.user roles/secretmanager.secretAccessor roles/run.invoker; do
  echo "  │ gcloud projects add-iam-policy-binding ${PROJECT} \\"
  echo "  │   --member=serviceAccount:${SA_EMAIL} \\"
  echo "  │   --role=${ROLE} --condition=None"
  echo "  │"
done
echo "  └─────────────────────────────────────────────────────────────────────"
echo ""

# ── 5. Secret Manager ────────────────────────────────────────────────────────
echo "--- Secret Manager ---"
if ! gcloud secrets describe "${SECRET_NAME}" --project="${PROJECT}" &>/dev/null; then
  echo "  Creating secret ${SECRET_NAME} ..."
  echo -n "Enter DENTALLY_API_KEY value: "
  read -rs API_KEY
  echo ""
  printf "%s" "${API_KEY}" | gcloud secrets create "${SECRET_NAME}" \
    --data-file=- \
    --replication-policy=automatic \
    --project="${PROJECT}"
else
  echo "  Secret ${SECRET_NAME} already exists — skipping creation."
  echo "  To rotate: gcloud secrets versions add ${SECRET_NAME} --data-file=- --project=${PROJECT}"
fi

# Resource-level secret IAM — also needs secretmanager.secrets.setIamPolicy.
# Print for owner to run after the secret is created.
echo ""
echo "  Also ask the owner to run this once (grants SA access to read the secret):"
echo "  ┌─────────────────────────────────────────────────────────────────────"
echo "  │ gcloud secrets add-iam-policy-binding ${SECRET_NAME} \\"
echo "  │   --member=serviceAccount:${SA_EMAIL} \\"
echo "  │   --role=roles/secretmanager.secretAccessor \\"
echo "  │   --project=${PROJECT}"
echo "  └─────────────────────────────────────────────────────────────────────"
echo ""

# ── 6. Cloud Run Job ──────────────────────────────────────────────────────────
echo "--- Cloud Run Job ---"
if gcloud run jobs describe "${JOB_NAME}" --region="${REGION}" --project="${PROJECT}" &>/dev/null; then
  CMD="update"
else
  CMD="create"
fi

gcloud run jobs "${CMD}" "${JOB_NAME}" \
  --image="${IMAGE}" \
  --region="${REGION}" \
  --service-account="${SA_EMAIL}" \
  --set-env-vars="GCP_PROJECT_ID=${PROJECT},SHADOW_MODE=${SHADOW_MODE},LOG_LEVEL=INFO" \
  --set-secrets="DENTALLY_API_KEY=${SECRET_NAME}:latest" \
  --max-retries=1 \
  --task-timeout=900s \
  --project="${PROJECT}"

echo "  Cloud Run Job '${JOB_NAME}' ${CMD}d."
echo ""
echo "  To test manually:"
echo "    gcloud run jobs execute ${JOB_NAME} --region=${REGION} --project=${PROJECT}"
echo ""
echo "  After validating shadow writes to kpi_snapshots_v2, flip to live mode:"
echo "    gcloud run jobs update ${JOB_NAME} --region=${REGION} --project=${PROJECT} \\"
echo "      --update-env-vars SHADOW_MODE=false"

# ── 7. Cloud Scheduler ───────────────────────────────────────────────────────
echo "--- Cloud Scheduler ---"

# Cloud Scheduler triggers Cloud Run Jobs via the Jobs execute API.
JOBS_API_URI="https://${REGION}-run.googleapis.com/apis/run.googleapis.com/v1/namespaces/${PROJECT}/jobs/${JOB_NAME}:run"

if gcloud scheduler jobs describe "${SCHEDULER_JOB}" --location="${REGION}" --project="${PROJECT}" &>/dev/null; then
  SCHED_CMD="update http"
else
  SCHED_CMD="create http"
fi

gcloud scheduler jobs ${SCHED_CMD} "${SCHEDULER_JOB}" \
  --schedule="0 8 * * *" \
  --time-zone="Australia/Melbourne" \
  --uri="${JOBS_API_URI}" \
  --http-method=POST \
  --oauth-service-account-email="${SA_EMAIL}" \
  --location="${REGION}" \
  --project="${PROJECT}"

echo "  Scheduler job '${SCHEDULER_JOB}' configured."
echo "  Fires daily at 08:00 Australia/Melbourne time."
echo ""
echo "==> Setup complete for project: ${PROJECT}"
