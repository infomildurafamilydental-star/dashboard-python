from datetime import date, timezone, timedelta

from aggregator.kpi_builder import build_kpi_snapshot

_INCOME = {
    "income": 950.50,
    "billedIncome": 950.50,
    "takings": 950.50,
    "takingsCash": 100.0,
    "takingsBankTransfer": 220.50,
    "takingsEftpos": 450.0,
    "takingsStripe": 80.0,
    "takingsClaim": 100.0,
    "takingsOther": 0.0,
    "procedures": [],
}

_DEBT = {
    "debt": 930.0,
    "debtAging0to30": 500.0,
    "debtAging30to60": 250.0,
    "debtAging60to90": 100.0,
    "debtAging90plus": 80.0,
}

_APPOINTMENTS = {
    "appointments": 5,
    "ftaNumbers": 1,
    "ftaPercentage": 20.0,
    "cancelledNotRebookedNumbers": 1,
    "cancelledPercentage": 20.0,
    "onlineBookings": 2,
    "openCotsNextAppointment": 5,
    "hoursWorked": 3.75,
    "eph": 0.0,
}

_PATIENTS = {
    "newPatients": 3,
    "lapsedPatients": 12,
    "patientsNotRebooked": 8,
    "patientsNoFutureAppointmentPercentage": 2.0,
    "overallActivePatients": 450,
    "recallsDue": 40,
    "recallsBooked": 28,
    "recallEffectivenessPercentage": 70.0,
}

_DATE = date(2026, 4, 23)


def test_eph_calculated_correctly():
    snapshot = build_kpi_snapshot(_INCOME, _DEBT, _APPOINTMENTS, _PATIENTS, _DATE)
    # takings=950.50, hoursWorked=3.75 → eph = 950.50 / 3.75 = 253.47
    assert snapshot["eph"] == round(950.50 / 3.75, 2)


def test_eph_is_zero_when_no_hours():
    appts = {**_APPOINTMENTS, "hoursWorked": 0.0}
    snapshot = build_kpi_snapshot(_INCOME, _DEBT, appts, _PATIENTS, _DATE)
    assert snapshot["eph"] == 0.0


def test_created_at_is_8am_aest():
    snapshot = build_kpi_snapshot(_INCOME, _DEBT, _APPOINTMENTS, _PATIENTS, _DATE)
    aest = timezone(timedelta(hours=10))
    assert snapshot["createdAt"].hour == 8
    assert snapshot["createdAt"].tzinfo == aest
    assert snapshot["createdAt"].date() == _DATE


def test_snapshot_contains_all_income_fields():
    snapshot = build_kpi_snapshot(_INCOME, _DEBT, _APPOINTMENTS, _PATIENTS, _DATE)
    for key in _INCOME:
        assert key in snapshot


def test_snapshot_contains_all_debt_fields():
    snapshot = build_kpi_snapshot(_INCOME, _DEBT, _APPOINTMENTS, _PATIENTS, _DATE)
    for key in _DEBT:
        assert key in snapshot


def test_snapshot_contains_all_patient_fields():
    snapshot = build_kpi_snapshot(_INCOME, _DEBT, _APPOINTMENTS, _PATIENTS, _DATE)
    for key in _PATIENTS:
        assert key in snapshot


def test_patient_retention_rate_below_target():
    # patientsNoFutureAppointmentPercentage=2.0 → retention=98.0, below 99% target
    snapshot = build_kpi_snapshot(_INCOME, _DEBT, _APPOINTMENTS, _PATIENTS, _DATE)
    assert snapshot["patientRetentionRate"] == 98.0
    assert snapshot["retentionAboveTarget"] is False


def test_patient_retention_rate_above_target():
    patients = {**_PATIENTS, "patientsNoFutureAppointmentPercentage": 0.5}
    snapshot = build_kpi_snapshot(_INCOME, _DEBT, _APPOINTMENTS, patients, _DATE)
    assert snapshot["patientRetentionRate"] == 99.5
    assert snapshot["retentionAboveTarget"] is True


def test_chair_utilisation_basic():
    # start=2026-04-23 (Thu), end=2026-04-23 (Thu) → 1 weekday
    # available = 2 chairs × 12h × 1 day = 24h
    # hoursWorked = 3.75 → utilisation = 3.75/24*100 = 15.6%
    snapshot = build_kpi_snapshot(
        _INCOME, _DEBT, _APPOINTMENTS, _PATIENTS, _DATE,
        start_date=_DATE, clinic_chairs=2, clinic_hours_weekday=12, clinic_hours_saturday=8,
    )
    assert snapshot["availableChairHours"] == 24.0
    assert snapshot["chairUtilisationPercentage"] == round(3.75 / 24 * 100, 1)


def test_chair_utilisation_skips_sundays():
    # 2026-04-20 (Mon) to 2026-04-26 (Sun)
    # Mon–Fri: 5 days × 12h × 2 chairs = 120h
    # Sat:     1 day  ×  8h × 2 chairs =  16h
    # Sun:     closed = 0h
    # Total = 136h
    start = date(2026, 4, 20)
    end = date(2026, 4, 26)
    snapshot = build_kpi_snapshot(
        _INCOME, _DEBT, _APPOINTMENTS, _PATIENTS, end,
        start_date=start, clinic_chairs=2, clinic_hours_weekday=12, clinic_hours_saturday=8,
    )
    assert snapshot["availableChairHours"] == 136.0


def test_chair_utilisation_zero_hours():
    appts = {**_APPOINTMENTS, "hoursWorked": 0.0}
    snapshot = build_kpi_snapshot(
        _INCOME, _DEBT, appts, _PATIENTS, _DATE,
        start_date=_DATE, clinic_chairs=2, clinic_hours_weekday=12, clinic_hours_saturday=8,
    )
    assert snapshot["chairUtilisationPercentage"] == 0.0
