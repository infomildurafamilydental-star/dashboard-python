"""Initialises and returns a Firestore client.

Uses Application Default Credentials in Cloud Run (Workload Identity).
For local dev, set GOOGLE_APPLICATION_CREDENTIALS to a service account key path.
"""
from functools import lru_cache

import google.cloud.firestore as firestore

from config.settings import get_settings


@lru_cache(maxsize=1)
def get_firestore_client() -> firestore.Client:
    settings = get_settings()
    return firestore.Client(project=settings.gcp_project_id)
