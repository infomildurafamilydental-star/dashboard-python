"""Computes average patient value over a rolling lookback window.

Run monthly (not daily) — fetches all invoices for the lookback period
which is a large paginated call (~3 years of clinic history).
"""
from __future__ import annotations

from datetime import date

from dentally.client import DentallyClient


def fetch_avg_patient_value(
    client: DentallyClient,
    lookback_years: int = 3,
) -> dict:
    """Return average revenue per patient who visited in the last `lookback_years` years.

    Divides by patients with ≥1 invoice (not all active patients) so the
    number reflects what an engaged patient is actually worth.

    Fields returned:
        avgPatientValue3yr         — avg revenue per visited patient (rounded to 2dp)
        avgPatientValue3yrPatients — count of patients with ≥1 invoice in window
    """
    today = date.today()
    try:
        since = today.replace(year=today.year - lookback_years)
    except ValueError:
        since = today.replace(year=today.year - lookback_years, day=28)

    invoices = client.paginate("/invoices", {"created_after": since.isoformat()})

    revenue_by_patient: dict[int, float] = {}
    for inv in invoices:
        pid = inv.get("patient_id")
        if pid is None:
            continue
        revenue_by_patient[pid] = revenue_by_patient.get(pid, 0.0) + float(inv.get("amount") or 0)

    patient_count = len(revenue_by_patient)
    total_revenue = sum(revenue_by_patient.values())
    avg = round(total_revenue / patient_count, 2) if patient_count > 0 else 0.0

    return {
        "avgPatientValue3yr": avg,
        "avgPatientValue3yrPatients": patient_count,
    }
