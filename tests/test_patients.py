from datetime import date

import pytest

from dentally.patients import fetch_patients


def test_fetch_patients_new_count(mock_dentally, dentally_client):
    result, _ = fetch_patients(dentally_client, date(2026, 4, 1), date(2026, 4, 30))
    assert result["newPatients"] == 3


def test_fetch_patients_referral_sources(mock_dentally, dentally_client):
    result, _ = fetch_patients(dentally_client, date(2026, 4, 1), date(2026, 4, 30))
    sources = {s["channel"]: s["count"] for s in result["referralSources"]}
    assert sources["Google"] == 1
    assert sources["Referral"] == 1
    assert sources["Walk-in"] == 0
    assert sources["Unknown"] == 1


def test_fetch_patients_not_rebooked(mock_dentally, dentally_client):
    result, _ = fetch_patients(dentally_client, date(2026, 4, 1), date(2026, 4, 30))
    # Completed appts: pat-1, pat-2, pat-5, pat-6 (rescheduled and attended) = 4 seen
    # pat-6 is not in the patients fixture so not in next_appt_null_ids
    # pat-1 and pat-5 have no next_appointment_date → not rebooked = 2
    # pat-2 has next_appointment_date → rebooked
    assert result["patientsNotRebooked"] == 2
    # percentage = 2/4 * 100 = 50.0
    assert result["patientsNoFutureAppointmentPercentage"] == 50.0


def test_fetch_patients_registered_no_appointment(mock_dentally, dentally_client):
    result, _ = fetch_patients(dentally_client, date(2026, 4, 1), date(2026, 4, 30))
    # pat-11 (no first_appointment_date, active=True) counted
    # pat-12 (no first_appointment_date, active=False) excluded
    # pat-10 (has first_appointment_date) skipped
    assert result["registeredNoAppointment"] == 1


def test_fetch_patients_recall_stats(mock_dentally, dentally_client):
    result, _ = fetch_patients(dentally_client, date(2026, 4, 1), date(2026, 4, 30))

    # Regular (non-pre-booked): r-1,r-2,r-3,r-5 due April; r-4 is March → 4 due, 3 booked
    # Pre-booked: r-6,r-7,r-8 due April; r-9 is March → 3 due, 3 booked
    # Combined (no ID overlap): 7 due, 6 booked
    assert result["recallsDue"] == 7
    assert result["recallsBooked"] == 6
    assert result["recallEffectivenessPercentage"] == round(6 / 7 * 100, 2)


def test_fetch_patients_returns_all_expected_keys(mock_dentally, dentally_client):
    result, _ = fetch_patients(dentally_client, date(2026, 4, 1), date(2026, 4, 30))

    expected = {
        "newPatients", "lapsedPatients", "patientsNotRebooked",
        "patientsNoFutureAppointmentPercentage",
        "patientsSeenLast3Years", "registeredNoAppointment",
        "overallActivePatients",
        "overallActivePatientsWithEmail", "overallActivePatientsWithSms",
        "overallActivePatientsWithReceiveEmail", "overallActivePatientsWithReceiveSms",
        "overallActivePatientsWithGdprConsent",
        "emailPercentage", "smsPercentage", "marketingConsentPercentage",
        "openCotsNextAppointment",
        "recallsDue", "recallsBooked", "recallEffectivenessPercentage",
    }
    assert expected.issubset(result.keys())



def test_fetch_patients_active_stats(mock_dentally, dentally_client):
    result, _ = fetch_patients(dentally_client, date(2026, 4, 1), date(2026, 4, 30))
    # pat-10 and pat-11 are active; pat-12 is inactive
    assert result["overallActivePatients"] == 2
    # Both pat-10 and pat-11 have mobile_phone
    assert result["overallActivePatientsWithSms"] == 2
    # Only pat-10 has use_sms=true
    assert result["overallActivePatientsWithReceiveSms"] == 1
    # Only pat-10 has email_address
    assert result["overallActivePatientsWithEmail"] == 1
    # Only pat-10 has email_address AND use_email=true
    assert result["overallActivePatientsWithReceiveEmail"] == 1
    # Only pat-11 has marketing=true
    assert result["overallActivePatientsWithGdprConsent"] == 1


def test_fetch_patients_lapsed_and_seen_3yr(mock_dentally, dentally_client):
    result, _ = fetch_patients(dentally_client, date(2026, 4, 1), date(2026, 4, 30))
    # pat-11: last_appointment_date=2020-01-01 <= 3 years ago AND active → lapsed
    assert result["lapsedPatients"] == 1
    # patientsSeenLast3Years = overallActivePatients - lapsedPatients = 2 - 1 = 1
    assert result["patientsSeenLast3Years"] == 1


def test_fetch_patients_open_cots(mock_dentally, dentally_client):
    result, _ = fetch_patients(dentally_client, date(2026, 4, 1), date(2026, 4, 30))
    # nextAppointmentNull = {pat-10, pat-12} (no next_appointment_date)
    # tp-1 has patient_id=pat-10 (in nextAppointmentNull) → count
    # tp-2 has patient_id=pat-11 (has next appointment) → skip
    assert result["openCotsNextAppointment"] == 1


def test_fetch_patients_derived_percentages(mock_dentally, dentally_client):
    result, _ = fetch_patients(dentally_client, date(2026, 4, 1), date(2026, 4, 30))
    # 2 active patients; 1 with email → 50%; 2 with mobile → 100%; 1 with marketing → 50%
    assert result["emailPercentage"] == 50.0
    assert result["smsPercentage"] == 100.0
    assert result["marketingConsentPercentage"] == 50.0
