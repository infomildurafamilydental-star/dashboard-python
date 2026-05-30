from datetime import date


from dentally.appointments import fetch_appointments


def test_fetch_appointments_total(mock_dentally, dentally_client):
    result = fetch_appointments(dentally_client, date(2026, 4, 1), date(2026, 4, 30))
    # Completed: appt-1, appt-2, appt-5, appt-6b (pat-6 rescheduled and attended)
    assert result["appointments"] == 4


def test_fetch_appointments_fta(mock_dentally, dentally_client):
    result = fetch_appointments(dentally_client, date(2026, 4, 1), date(2026, 4, 30))
    assert result["ftaNumbers"] == 1
    assert result["ftaPercentage"] == 25.0  # 1 / 4 * 100


def test_fetch_appointments_cancelled_not_rebooked(mock_dentally, dentally_client):
    result = fetch_appointments(dentally_client, date(2026, 4, 1), date(2026, 4, 30))
    # pat-6 cancelled then rescheduled within period → excluded despite no next_appointment_date
    # only pat-4 (true cancel, no future appt) remains
    assert result["cancelledNotRebookedNumbers"] == 1
    assert result["cancelledPercentage"] == 25.0  # 1 / 4 * 100


def test_fetch_appointments_online_bookings(mock_dentally, dentally_client):
    result = fetch_appointments(dentally_client, date(2026, 4, 1), date(2026, 4, 30))
    # appt-2 and appt-5 in completed fixture
    assert result["onlineBookings"] == 2


def test_fetch_appointments_hours_worked(mock_dentally, dentally_client):
    result = fetch_appointments(dentally_client, date(2026, 4, 1), date(2026, 4, 30))
    # Completed: 60 + 30 + 60 + 45 = 195 minutes = 3.25 hours
    assert result["hoursWorked"] == 3.25


def test_fetch_appointments_fta_hours(mock_dentally, dentally_client):
    result = fetch_appointments(dentally_client, date(2026, 4, 1), date(2026, 4, 30))
    # 1 FTA with duration=45 minutes → 0.75 hours
    assert result["ftaHours"] == 0.75


def test_fetch_appointments_cancelled_not_rebooked_hours(mock_dentally, dentally_client):
    result = fetch_appointments(dentally_client, date(2026, 4, 1), date(2026, 4, 30))
    # pat-6 excluded (rescheduled within period); only pat-4's 30 min → 0.5 hours
    assert result["cancelledNotRebookedHours"] == 0.5


def test_fetch_appointments_unique_patients_seen(mock_dentally, dentally_client):
    result = fetch_appointments(dentally_client, date(2026, 4, 1), date(2026, 4, 30))
    # pat-1, pat-2, pat-5, pat-6 from completed fixture
    assert result["uniquePatientsSeen"] == 4


def test_fetch_appointments_rescheduled_within_period_excluded(mock_dentally, dentally_client):
    # pat-6 cancelled at 09:00, completed a new appt created at 09:07 same day.
    # Even though next_appointment_date=None (they have no future appts), they must
    # not be counted as cancelled-not-rebooked because they rescheduled and attended.
    result = fetch_appointments(dentally_client, date(2026, 4, 1), date(2026, 4, 30))
    assert result["cancelledNotRebookedNumbers"] == 1  # pat-4 only, not pat-6


def test_fetch_appointments_eph_placeholder_is_zero(mock_dentally, dentally_client):
    result = fetch_appointments(dentally_client, date(2026, 4, 1), date(2026, 4, 30))
    assert result["eph"] == 0.0


def test_fetch_appointments_returns_all_expected_keys(mock_dentally, dentally_client):
    result = fetch_appointments(dentally_client, date(2026, 4, 1), date(2026, 4, 30))

    expected = {
        "appointments", "ftaNumbers", "ftaPercentage", "ftaHours",
        "cancelledNotRebookedNumbers", "cancelledNotRebookedHours", "cancelledPercentage",
        "onlineBookings", "openCotsNextAppointment", "hoursWorked",
        "uniquePatientsSeen", "eph",
    }
    assert expected.issubset(result.keys())
