from datetime import date, timezone, timedelta

import pytest

from aggregator.practitioner_kpi_builder import build_practitioner_snapshots

_DATE = date(2026, 4, 1)
_AEST = timezone(timedelta(hours=10))


_EMPTY_CODES = {
    "013": {"count": 0, "revenue": 0.0},
    "014": {"count": 0, "revenue": 0.0},
    "88013": {"count": 0, "revenue": 0.0},
}


def _appts(appointments=10, hours=8.0, patient_ids=None):
    return {
        "appointments": appointments,
        "hoursWorked": hours,
        "ftaNumbers": 1,
        "ftaHours": 0.5,
        "ftaPercentage": 10.0,
        "patientIds": set(patient_ids or ["p1", "p2", "p3"]),
    }


def _income(amount=800.0, emergency_codes=None, co_treatments=None):
    return {
        "income": amount,
        "emergencyCodes": emergency_codes or _EMPTY_CODES,
        "emergencyCoTreatments": co_treatments or [],
    }


def test_basic_snapshot_fields():
    income = {"101": _income(800.0)}
    appts = {"101": _appts(10, 8.0, ["p1", "p2"])}
    no_future = {"101": 1}

    result = build_practitioner_snapshots(income, appts, no_future, _DATE)

    assert len(result) == 1
    snap = result[0]
    assert snap["practitionerId"] == "101"
    assert snap["totalBilling"] == 800.0
    assert snap["appointmentsWorkedOn"] == 10
    assert snap["hoursWorked"] == 8.0
    assert snap["eph"] == 100.0
    assert snap["patientsWorkedOn"] == 2
    assert snap["patientsWithNoFutureAppointment"] == 1


def test_created_at_is_8am_aest():
    income = {"101": _income(0.0)}
    appts = {"101": _appts()}
    result = build_practitioner_snapshots(income, appts, {}, _DATE)
    dt = result[0]["createdAt"]
    assert dt.hour == 8
    assert dt.minute == 0
    assert dt.utcoffset().total_seconds() == 10 * 3600


def test_eph_zero_when_no_hours():
    income = {"101": _income(500.0)}
    appts = {"101": _appts(5, 0.0)}
    result = build_practitioner_snapshots(income, appts, {}, _DATE)
    assert result[0]["eph"] == 0.0


def test_missing_income_defaults_to_zero():
    appts = {"101": _appts(5, 4.0, ["p1"])}
    result = build_practitioner_snapshots({}, appts, {}, _DATE)
    assert result[0]["totalBilling"] == 0.0
    assert result[0]["eph"] == 0.0


def test_missing_appointments_defaults_to_zero():
    income = {"101": _income(200.0)}
    result = build_practitioner_snapshots(income, {}, {}, _DATE)
    assert result[0]["appointmentsWorkedOn"] == 0
    assert result[0]["hoursWorked"] == 0.0
    assert result[0]["patientsWorkedOn"] == 0
    assert result[0]["eph"] == 0.0


def test_unknown_practitioner_excluded():
    income = {"unknown": _income(100.0), "101": _income(50.0)}
    appts = {"101": _appts()}
    result = build_practitioner_snapshots(income, appts, {}, _DATE)
    ids = {s["practitionerId"] for s in result}
    assert "unknown" not in ids
    assert "101" in ids


def test_multiple_practitioners_sorted():
    income = {"202": _income(300.0), "101": _income(500.0)}
    appts = {
        "101": _appts(10, 5.0, ["p1"]),
        "202": _appts(8, 4.0, ["p2", "p3"]),
    }
    no_future = {"101": 0, "202": 1}
    result = build_practitioner_snapshots(income, appts, no_future, _DATE)
    assert [s["practitionerId"] for s in result] == ["101", "202"]
    assert result[1]["patientsWithNoFutureAppointment"] == 1


def test_no_future_appt_defaults_to_zero():
    income = {"101": _income(100.0)}
    appts = {"101": _appts(3, 2.0, ["p1"])}
    result = build_practitioner_snapshots(income, appts, {}, _DATE)
    assert result[0]["patientsWithNoFutureAppointment"] == 0


def test_n8n_field_names_present():
    """Ensure the exact field names that match n8n Firestore schema are present."""
    income = {"101": _income(95168.15)}
    appts = {"101": _appts(131, 109.17, [f"p{i}" for i in range(113)])}
    no_future = {"101": 47}
    snap = build_practitioner_snapshots(income, appts, no_future, _DATE)[0]

    expected_fields = {
        "appointmentsWorkedOn", "createdAt", "eph", "hoursWorked",
        "patientsWithNoFutureAppointment", "patientsWorkedOn", "totalBilling",
        "practitionerId", "emergencyCodes", "emergencyCoTreatments",
    }
    assert expected_fields.issubset(snap.keys())

    unexpected_fields = {"income", "appointments", "uniquePatientsSeen", "newPatients",
                         "ftaNumbers", "ftaPercentage", "onlineBookings"}
    assert not unexpected_fields.intersection(snap.keys())


def test_emergency_codes_passed_through():
    codes = {
        "013": {"count": 2, "revenue": 170.0},
        "014": {"count": 1, "revenue": 85.0},
        "88013": {"count": 0, "revenue": 0.0},
        "88014": {"count": 1, "revenue": 85.0},
    }
    co = [{"code": "114", "description": "Full Examination", "count": 2, "revenue": 150.0}]
    income = {"101": _income(800.0, emergency_codes=codes, co_treatments=co)}
    appts = {"101": _appts()}
    snap = build_practitioner_snapshots(income, appts, {}, _DATE)[0]

    assert snap["emergencyCodes"] == codes
    assert snap["emergencyCoTreatments"] == co


def test_emergency_fields_default_when_no_income():
    appts = {"101": _appts()}
    snap = build_practitioner_snapshots({}, appts, {}, _DATE)[0]

    assert snap["emergencyCodes"] == _EMPTY_CODES
    assert snap["emergencyCoTreatments"] == []


def test_emergency_fields_default_when_income_missing_keys():
    income = {"101": {"income": 100.0}}  # old-style dict without emergency keys
    appts = {"101": _appts()}
    snap = build_practitioner_snapshots(income, appts, {}, _DATE)[0]

    assert snap["emergencyCodes"] == _EMPTY_CODES
    assert snap["emergencyCoTreatments"] == []


def test_excluded_ids_are_not_in_result():
    income = {"101": _income(800.0), "202": _income(300.0), "303": _income(100.0)}
    appts = {"101": _appts(), "202": _appts(), "303": _appts()}
    result = build_practitioner_snapshots(
        income, appts, {}, _DATE,
        excluded_practitioner_ids=["202", "303"],
    )
    ids = {s["practitionerId"] for s in result}
    assert ids == {"101"}


def test_excluded_ids_none_excludes_nothing():
    income = {"101": _income(800.0)}
    appts = {"101": _appts()}
    result = build_practitioner_snapshots(income, appts, {}, _DATE, excluded_practitioner_ids=None)
    assert len(result) == 1
    assert result[0]["practitionerId"] == "101"


def test_excluded_ids_empty_list_excludes_nothing():
    income = {"101": _income(800.0)}
    appts = {"101": _appts()}
    result = build_practitioner_snapshots(income, appts, {}, _DATE, excluded_practitioner_ids=[])
    assert len(result) == 1
    assert result[0]["practitionerId"] == "101"


def test_excluded_id_not_in_inputs_is_harmless():
    income = {"101": _income(800.0)}
    appts = {"101": _appts()}
    result = build_practitioner_snapshots(
        income, appts, {}, _DATE,
        excluded_practitioner_ids=["999"],
    )
    assert len(result) == 1
    assert result[0]["practitionerId"] == "101"
