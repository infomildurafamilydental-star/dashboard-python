"""Shared pytest fixtures for the mdf-analysis test suite."""
import json
import re
from pathlib import Path

import pytest
import respx
from httpx import Response

from config.settings import Settings, get_settings

FIXTURES_DIR = Path(__file__).parent / "fixtures"


def load_fixture(name: str) -> dict:
    return json.loads((FIXTURES_DIR / name).read_text())


# ---------------------------------------------------------------------------
# Settings fixture — uses a fake API key so tests never need a real .env
# ---------------------------------------------------------------------------

@pytest.fixture(autouse=True)
def override_settings(monkeypatch):
    """Inject test settings so tests run without a real .env file."""
    monkeypatch.setenv("DENTALLY_API_KEY", "test-api-key")
    monkeypatch.setenv("SHADOW_MODE", "true")
    monkeypatch.setenv("GCP_PROJECT_ID", "test-project")
    # Clear the lru_cache so tests get fresh settings
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


@pytest.fixture
def settings() -> Settings:
    return get_settings()


# ---------------------------------------------------------------------------
# Dentally HTTP mock fixtures
# ---------------------------------------------------------------------------

@pytest.fixture
def mock_dentally():
    """Context manager that mocks all Dentally API endpoints with fixture data."""
    with respx.mock(base_url="https://api.apac.dentally.com/v1", assert_all_called=False) as mock:
        # Income endpoints
        mock.get("/invoices").mock(
            return_value=Response(200, json=load_fixture("invoices.json"))
        )
        mock.get("/payments").mock(
            return_value=Response(200, json=load_fixture("payments.json"))
        )
        mock.get("/payment_plans").mock(
            return_value=Response(200, json=load_fixture("payment_plans.json"))
        )
        mock.get("/invoice_items").mock(
            return_value=Response(200, json=load_fixture("invoice_items.json"))
        )

        # Appointment endpoints — dispatch by params
        def appointment_dispatcher(request):
            if request.url.params.get("booked_via_api"):
                return Response(200, json={"appointments": [], "meta": {"total": 2, "total_pages": 1, "current_page": 1}})
            state = request.url.params.get("state", "")
            if state == "Did not attend":
                return Response(200, json=load_fixture("appointments_fta.json"))
            if state == "Cancelled":
                return Response(200, json=load_fixture("appointments_cancelled.json"))
            return Response(200, json=load_fixture("appointments_completed.json"))

        mock.get("/appointments").mock(side_effect=appointment_dispatcher)
        mock.get("/availability/open_slots").mock(
            return_value=Response(200, json={"open_slots": 5})
        )

        # Patient endpoints
        mock.get("/acquisition_sources").mock(
            return_value=Response(200, json=load_fixture("acquisition_sources.json"))
        )
        mock.get("/patient_stats").mock(
            return_value=Response(200, json=load_fixture("patient_stats.json"))
        )
        mock.get("/patients").mock(
            return_value=Response(200, json=load_fixture("patients.json"))
        )

        def patient_stats_dispatcher(request):
            # Extract patient_id from /patients/{id}/stats
            patient_id = request.url.path.split("/")[-2]
            # pat-1, pat-4, pat-5 have no next appointment (not rebooked); pat-2 has one.
            # pat-6 also has no next appointment — but is excluded by the rescheduled-within-period
            # check (completed appt created after their cancellation), not by this stats check.
            next_appt = None if patient_id in {"pat-1", "pat-4", "pat-5", "pat-6"} else "2026-05-10"
            stat = {"patient_id": patient_id}
            if next_appt:
                stat["next_appointment_date"] = next_appt
            return Response(200, json={"patient_stat": stat})

        # Register /stats before the general /patients/{id} pattern (first-match wins)
        mock.get(re.compile(r"/patients/[\w-]+/stats")).mock(side_effect=patient_stats_dispatcher)

        def patient_lookup_dispatcher(request):
            patient_id = request.url.path.split("/")[-1]
            # pat-11 is active, pat-12 is inactive
            active = patient_id == "pat-11"
            return Response(200, json={"patient": {"id": patient_id, "active": active}})

        mock.get(re.compile(r"/patients/[\w-]+")).mock(side_effect=patient_lookup_dispatcher)
        def recalls_dispatcher(request):
            if request.url.params.get("prebooked") == "true":
                return Response(200, json=load_fixture("recalls_prebooked.json"))
            return Response(200, json=load_fixture("recalls.json"))

        mock.get("/recalls").mock(side_effect=recalls_dispatcher)
        mock.get("/treatment_plans").mock(
            return_value=Response(200, json=load_fixture("treatment_plans.json"))
        )

        yield mock


@pytest.fixture
def dentally_client(settings):
    from dentally.client import DentallyClient
    client = DentallyClient(settings)
    yield client
    client.close()
