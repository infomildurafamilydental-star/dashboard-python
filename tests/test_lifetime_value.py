import respx
from httpx import Response

from dentally.lifetime_value import fetch_avg_patient_value


_INVOICES = [
    {"id": "i-1", "patient_id": 1, "amount": "600.00"},
    {"id": "i-2", "patient_id": 1, "amount": "400.00"},
    {"id": "i-3", "patient_id": 2, "amount": "200.00"},
    {"id": "i-4", "patient_id": 3, "amount": "800.00"},
]

_INVOICES_RESP = {
    "invoices": _INVOICES,
    "meta": {"total": 4, "current_page": 1, "total_pages": 1},
}


def _make_client():
    from config.settings import get_settings
    from dentally.client import DentallyClient
    return DentallyClient(get_settings())


def test_avg_patient_value_calculation():
    # pat-1: 600+400=1000, pat-2: 200, pat-3: 800 → total=2000, 3 patients
    # avg = 2000 / 3 = 666.67
    with respx.mock(base_url="https://api.apac.dentally.com/v1", assert_all_called=False) as mock:
        mock.get("/invoices").mock(return_value=Response(200, json=_INVOICES_RESP))
        result = fetch_avg_patient_value(_make_client(), lookback_years=3)

    assert result["avgPatientValue3yr"] == round(2000 / 3, 2)
    assert result["avgPatientValue3yrPatients"] == 3


def test_avg_patient_value_no_invoices():
    empty = {"invoices": [], "meta": {"total": 0, "current_page": 1, "total_pages": 1}}
    with respx.mock(base_url="https://api.apac.dentally.com/v1", assert_all_called=False) as mock:
        mock.get("/invoices").mock(return_value=Response(200, json=empty))
        result = fetch_avg_patient_value(_make_client(), lookback_years=3)

    assert result["avgPatientValue3yr"] == 0.0
    assert result["avgPatientValue3yrPatients"] == 0


def test_skips_invoices_with_no_patient_id():
    invoices_with_null = {
        "invoices": [
            {"id": "i-1", "patient_id": None, "amount": "500.00"},
            {"id": "i-2", "patient_id": 1,    "amount": "300.00"},
        ],
        "meta": {"total": 2, "current_page": 1, "total_pages": 1},
    }
    with respx.mock(base_url="https://api.apac.dentally.com/v1", assert_all_called=False) as mock:
        mock.get("/invoices").mock(return_value=Response(200, json=invoices_with_null))
        result = fetch_avg_patient_value(_make_client(), lookback_years=3)

    # null-patient invoice skipped; only pat-1's $300 → avg = 300/1 = 300.0
    assert result["avgPatientValue3yr"] == 300.0
    assert result["avgPatientValue3yrPatients"] == 1
