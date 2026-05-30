from __future__ import annotations

"""Fetches practitioner metadata from the Dentally API."""
from dentally.client import DentallyClient


def fetch_practitioners(client: DentallyClient) -> dict[str, dict]:
    """Return a mapping of practitioner_id → {name, dentally_practitioner_id}.

    Used to populate the practitioners/{id} parent document in Firestore.
    """
    records = client.paginate("/practitioners", {})
    result: dict[str, dict] = {}
    for r in records:
        pid = str(r.get("id") or "")
        if not pid:
            continue
        user = r.get("user") or {}
        name = f"{user.get('first_name', '')} {user.get('last_name', '')}".strip() or pid
        result[pid] = {"name": name, "dentally_practitioner_id": pid}
    return result
