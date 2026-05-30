from __future__ import annotations

"""Fetches patient statistics from the Dentally API.

Returns a flat dict whose keys match KpiSnapshot field names.
"""
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta

from dentally.client import DentallyClient


def fetch_patients(client: DentallyClient, start_date: date, end_date: date) -> tuple[dict, set]:
    """Fetch all patient-related KPI fields.

    Returns keys:
        newPatients, lapsedPatients, patientsNotRebooked,
        patientsNoFutureAppointmentPercentage, patientsSeenLast3Years,
        registeredNoAppointment, overallActivePatients,
        overallActivePatientsWithEmail, overallActivePatientsWithSms,
        overallActivePatientsWithReceiveEmail, overallActivePatientsWithReceiveSms,
        overallActivePatientsWithGdprConsent,
        emailPercentage, smsPercentage, marketingConsentPercentage,
        openCotsNextAppointment,
        recallsDue, recallsBooked, recallEffectivenessPercentage,
        referralSources
    """
    start = start_date.isoformat()
    end = end_date.isoformat()

    # Single parallel batch — all API calls fire concurrently.
    # Slowest tasks submitted first so they grab workers at t=0.
    # treatment_plans paginated here; filtered in memory after next_appt_null_ids is ready.
    try:
        one_year_ago = end_date.replace(year=end_date.year - 1).isoformat()
    except ValueError:
        one_year_ago = end_date.replace(year=end_date.year - 1, day=28).isoformat()

    with ThreadPoolExecutor(max_workers=3) as pool:
        f_active     = pool.submit(_fetch_active_patient_stats, client)
        f_pat_stats  = pool.submit(_fetch_patient_stats_data, client, start, end)
        f_appts      = pool.submit(
            client.paginate, "/appointments",
            {"after": start, "before": end, "state": "Completed"},
        )
        f_treatment  = pool.submit(
            _fetch_treatment_plans, client, one_year_ago, end,
        )
        f_referral   = pool.submit(_fetch_referral_sources, client, start)
        f_recalls    = pool.submit(_fetch_recalls, client, start, end)
        f_new        = pool.submit(client.count, "/patients", {"created_after": start, "active": 1})
        f_plans      = pool.submit(client.paginate, "/payment_plans", {})

    active_stats, active_patient_ids, plan_id_counts = f_active.result()
    lapsed_ids, next_appt_null_ids, reg_no_appt_candidates = f_pat_stats.result()
    completed_appts   = f_appts.result()
    treatment_plans   = f_treatment.result()
    referral_sources  = f_referral.result()
    recall_data       = f_recalls.result()
    new_patients      = f_new.result()
    payment_plans_raw = f_plans.result()

    # All remaining work is pure in-memory — no API calls
    lapsed_count       = len(lapsed_ids & active_patient_ids)
    registered_no_appt = len(reg_no_appt_candidates & active_patient_ids)
    open_cots          = sum(
        1 for plan in treatment_plans
        if str(plan.get("patient_id") or "") in next_appt_null_ids
    )

    # Resolve plan IDs → names for patientCountByFeeSchedule
    plan_names: dict[int, str] = {p["id"]: p["name"] for p in payment_plans_raw if p.get("id")}
    for pid in {pid for pid in plan_id_counts if pid not in plan_names}:
        try:
            pp = client.get(f"/payment_plans/{pid}").get("payment_plan", {})
            if pp.get("name"):
                plan_names[pp["id"]] = pp["name"]
        except Exception:
            plan_names[pid] = f"Plan {pid}"
    patient_count_by_fee_schedule: dict[str, int] = {
        plan_names.get(plan_id, f"Plan {plan_id}"): count
        for plan_id, count in plan_id_counts.items()
    }

    patients_seen_ids  = {str(a["patient_id"]) for a in completed_appts if a.get("patient_id")}
    patients_seen      = len(patients_seen_ids)
    patients_not_rebooked = len(patients_seen_ids & next_appt_null_ids)

    # patientsSeenLast3Years = active - lapsed (confirmed: 10821 - 2362 = 8459)
    patients_seen_3yr = active_stats["overallActivePatients"] - lapsed_count

    # Derived percentages
    active = active_stats["overallActivePatients"] or 1
    email_pct = round(active_stats["overallActivePatientsWithEmail"] / active * 100, 2)
    sms_pct = round(active_stats["overallActivePatientsWithSms"] / active * 100, 2)
    # marketingConsentPercentage uses gdprConsent (p.marketing), not receiveEmail
    marketing_pct = round(active_stats["overallActivePatientsWithGdprConsent"] / active * 100, 2)
    seen = patients_seen or 1
    no_future_appt_pct = round(patients_not_rebooked / seen * 100, 2)

    return {
        "newPatients": new_patients,
        "lapsedPatients": lapsed_count,
        "registeredNoAppointment": registered_no_appt,
        "patientsNotRebooked": patients_not_rebooked,
        "patientsNoFutureAppointmentPercentage": no_future_appt_pct,
        "patientsSeenLast3Years": patients_seen_3yr,
        "overallActivePatients": active_stats["overallActivePatients"],
        "overallActivePatientsWithEmail": active_stats["overallActivePatientsWithEmail"],
        "overallActivePatientsWithSms": active_stats["overallActivePatientsWithSms"],
        "overallActivePatientsWithReceiveEmail": active_stats["overallActivePatientsWithReceiveEmail"],
        "overallActivePatientsWithReceiveSms": active_stats["overallActivePatientsWithReceiveSms"],
        "overallActivePatientsWithGdprConsent": active_stats["overallActivePatientsWithGdprConsent"],
        "emailPercentage": email_pct,
        "smsPercentage": sms_pct,
        "marketingConsentPercentage": marketing_pct,
        "openCotsNextAppointment": open_cots,
        "referralSources": referral_sources,
        "patientCountByFeeSchedule": patient_count_by_fee_schedule,
        **recall_data,
    }, next_appt_null_ids


def fetch_no_future_appt_by_practitioner(
    patient_ids_by_practitioner: dict[str, set[str]],
    next_appt_null_ids: set,
) -> dict[str, int]:
    """For each practitioner, count patients (from their seen-patient set) who have
    no future appointment. Uses the already-fetched next_appt_null_ids set from
    fetch_patients — no additional API calls needed.
    """
    return {
        prac_id: sum(1 for pid in ids if pid in next_appt_null_ids)
        for prac_id, ids in patient_ids_by_practitioner.items()
    }


def fetch_patients_by_practitioner(
    client: DentallyClient, start_date: date, end_date: date
) -> dict[str, dict]:
    """Returns new patient counts keyed by practitioner_id."""
    start = start_date.isoformat()
    end = end_date.isoformat()

    records = client.paginate(
        "/patients",
        {"new_patient_since": start, "new_patient_before": end},
    )

    by_practitioner: dict[str, dict] = {}
    for patient in records:
        pid = str(
            patient.get("primary_practitioner_id")
            or patient.get("practitioner_id")
            or patient.get("dentist_id")
            or "unknown"
        )
        if pid not in by_practitioner:
            by_practitioner[pid] = {"newPatients": 0}
        by_practitioner[pid]["newPatients"] += 1

    return by_practitioner


def fetch_new_patients_by_fee_schedule(
    client: DentallyClient, start_date: date, end_date: date
) -> dict:
    """Identify new patients (first-ever invoice in target month) and group by fee schedule.

    Uses a 2-year bulk lookback instead of per-patient invoice checks to minimise API calls.
    Prior approach made ~N individual calls (N = patients with invoices this month).
    This approach uses ~50 paginated calls regardless of patient volume.

    Returns:
        newPatientsByFeeSchedule      — count per plan name
        newPatientsRevenueByFeeSchedule — sum of invoice amounts per plan name
    """
    start = start_date.isoformat()
    end = end_date.isoformat()
    prev_end = (start_date - timedelta(days=1)).isoformat()
    try:
        lookback = start_date.replace(year=start_date.year - 2).isoformat()
    except ValueError:
        lookback = start_date.replace(year=start_date.year - 2, day=28).isoformat()

    # Step 1: invoices this month grouped by patient
    invoices = client.paginate("/invoices", {"dated_on_after": start, "dated_on_before": end})
    patient_invoices: dict[int, list] = {}
    for inv in invoices:
        pid = inv.get("patient_id")
        if pid is not None:
            patient_invoices.setdefault(pid, []).append(inv)

    if not patient_invoices:
        return {"newPatientsByFeeSchedule": {}, "newPatientsRevenueByFeeSchedule": {}}

    # Step 2: bulk paginate prior invoices (2yr lookback) to find returning patients.
    # Replaces ~N individual /invoices?patient_id={pid} calls with ~50 paginated calls.
    target_pids = set(patient_invoices.keys())
    returning_pids: set[int] = set()
    prior_invoices = client.paginate(
        "/invoices", {"dated_on_after": lookback, "dated_on_before": prev_end}
    )
    for inv in prior_invoices:
        pid = inv.get("patient_id")
        if pid is not None and pid in target_pids:
            returning_pids.add(pid)

    new_patient_ids = [pid for pid in target_pids if pid not in returning_pids]

    if not new_patient_ids:
        return {"newPatientsByFeeSchedule": {}, "newPatientsRevenueByFeeSchedule": {}}

    # Step 3: get payment_plan_id for new patients by paginating recently-created patients.
    # Replaces ~N individual /patients/{pid} calls — new patients are recently registered
    # so their records appear in a bounded created_after paginate.
    recent_patients = client.paginate("/patients", {"created_after": lookback})
    pid_to_plan_id: dict[int, int | None] = {
        p["id"]: p.get("payment_plan_id")
        for p in recent_patients
        if p.get("id") in set(new_patient_ids)
    }
    # Fallback individual call for any new patient not found in recent paginate (edge case)
    for pid in new_patient_ids:
        if pid not in pid_to_plan_id:
            try:
                pid_to_plan_id[pid] = client.get(f"/patients/{pid}")["patient"].get("payment_plan_id")
            except Exception:
                pid_to_plan_id[pid] = None

    # Step 4: resolve plan names
    payment_plans = client.paginate("/payment_plans", {})
    plan_names: dict[int, str] = {p["id"]: p["name"] for p in payment_plans if p.get("id")}
    unknown_ids = {pid for pid in pid_to_plan_id.values() if pid and pid not in plan_names}
    for pid in unknown_ids:
        try:
            pp = client.get(f"/payment_plans/{pid}").get("payment_plan", {})
            if pp.get("name"):
                plan_names[pp["id"]] = pp["name"]
        except Exception:
            plan_names[pid] = f"Plan {pid}"

    counts: dict[str, int] = {}
    revenue: dict[str, float] = {}
    for pid in new_patient_ids:
        plan_id = pid_to_plan_id.get(pid)
        name = plan_names.get(plan_id, "Unallocated") if plan_id else "Unallocated"
        counts[name] = counts.get(name, 0) + 1
        amt = sum(_to_float(inv.get("amount", 0)) for inv in patient_invoices[pid])
        revenue[name] = round(revenue.get(name, 0.0) + amt, 2)

    return {
        "newPatientsByFeeSchedule": counts,
        "newPatientsRevenueByFeeSchedule": {k: round(v, 2) for k, v in revenue.items()},
    }


def _to_float(value: object) -> float:
    try:
        return float(value)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return 0.0


def _fetch_active_patient_stats(client: DentallyClient) -> tuple[dict, set, dict[int, int]]:
    """A19-A24: Paginate ALL /patients, count active patients and sub-fields.

    Matches n8n 'Patient data' sub-workflow field names exactly:
      p.active, p.mobile_phone, p.use_sms, p.email_address, p.use_email, p.marketing

    Returns (stats_dict, active_patient_ids_set, plan_id_counts).
    plan_id_counts maps payment_plan_id → count of active patients on that plan.
    """
    all_patients = client.paginate("/patients", {})

    active_count = 0
    mobile_count = 0
    receive_sms = 0
    email_count = 0
    receive_email = 0
    gdpr_consent = 0
    active_patient_ids: set = set()
    plan_id_counts: dict[int, int] = {}

    for p in all_patients:
        if p.get("active"):
            pid = p.get("id")
            if pid is not None:
                active_patient_ids.add(str(pid))
            active_count += 1
            if p.get("mobile_phone"):
                mobile_count += 1
                if p.get("use_sms"):
                    receive_sms += 1
            if p.get("email_address"):
                email_count += 1
                if p.get("use_email"):
                    receive_email += 1
            if p.get("marketing"):
                gdpr_consent += 1
            plan_id = p.get("payment_plan_id")
            if plan_id is not None:
                plan_id_counts[plan_id] = plan_id_counts.get(plan_id, 0) + 1

    return {
        "overallActivePatients": active_count,
        "overallActivePatientsWithSms": mobile_count,
        "overallActivePatientsWithReceiveSms": receive_sms,
        "overallActivePatientsWithEmail": email_count,
        "overallActivePatientsWithReceiveEmail": receive_email,
        "overallActivePatientsWithGdprConsent": gdpr_consent,
    }, active_patient_ids, plan_id_counts


def _fetch_patient_stats_data(
    client: DentallyClient, start: str, end: str
) -> tuple[set, set, set]:
    """Paginate ALL /patient_stats once, returning raw sets for three metrics.
    Intersections with active_patient_ids happen in the caller after both
    ALL-paginate calls (_fetch_active_patient_stats + this) complete in parallel.

    Returns:
      lapsed_ids               — patient_ids with last_appointment_date > 3 years ago
      next_appt_null_ids       — patient_ids with no next_appointment_date
      reg_no_appt_candidates   — patient_ids created in [start, end] with no first_appointment_date
    """
    date_3_years_ago = _years_ago(date.today(), 3)

    stats = client.paginate("/patient_stats", {})

    lapsed_ids: set = set()
    next_appt_null_ids: set = set()
    reg_no_appt_candidates: set = set()

    for p in stats:
        patient_id = p.get("patient_id")
        if patient_id is None:
            continue
        pid_str = str(patient_id)

        last_appt = p.get("last_appointment_date") or ""
        if last_appt and last_appt <= date_3_years_ago:
            lapsed_ids.add(pid_str)

        if not p.get("next_appointment_date"):
            next_appt_null_ids.add(pid_str)

        created_at = (p.get("created_at") or "")[:10]
        if start <= created_at <= end and not p.get("first_appointment_date"):
            reg_no_appt_candidates.add(pid_str)

    return lapsed_ids, next_appt_null_ids, reg_no_appt_candidates



def _fetch_treatment_plans(client: DentallyClient, one_year_ago: str, end: str) -> list:
    try:
        return client.paginate(
            "/treatment_plans",
            {"created_after": one_year_ago, "completed": "false", "created_before": end},
        )
    except Exception:
        return []


def _fetch_referral_sources(client: DentallyClient, start: str) -> list[dict]:
    """Matches n8n referral sources workflow:
    Fetches acquisition_sources for the id→name map, then counts new patients
    (created_after=start) by acquisition_source_id. Returns [{channel, count}].
    """
    sources_raw = client.paginate("/acquisition_sources", {})
    source_map = {str(s["id"]): s["name"] for s in sources_raw if s.get("id")}

    patients = client.paginate("/patients", {"created_after": start})
    counts: dict[str, int] = {}
    for p in patients:
        key = str(p.get("acquisition_source_id") or "unknown")
        counts[key] = counts.get(key, 0) + 1

    result = [{"channel": name, "count": counts.get(sid, 0)} for sid, name in source_map.items()]
    if counts.get("unknown"):
        result.append({"channel": "Unknown", "count": counts["unknown"]})
    return result



def _fetch_recalls(client: DentallyClient, start: str, end: str) -> dict:
    """Fetch all recalls due in the target month and compute effectiveness.

    Two separate API calls are required:
    - Default call (no prebooked param): returns only non-pre-booked recalls, filtered
      by creation date using a 2-month lookback window (matches n8n A16/A17 logic).
    - prebooked=true call: returns only pre-booked recalls (patients who booked their
      next recall at their last appointment). These are excluded from the default response
      entirely, so must be fetched separately. There are ~1000 total in the system so no
      date filter is needed — we filter to the target month in Python.
    The two sets have no ID overlap; they are unioned before counting.
    """
    target_month = start[:7]
    two_months_ago = _months_before(start, 2)

    regular = client.paginate(
        "/recalls",
        {"created_after": two_months_ago, "created_before": end},
    )
    prebooked = client.paginate("/recalls", {"prebooked": True})

    seen: dict[str, dict] = {}
    for r in regular + prebooked:
        seen[r["id"]] = r

    recalls_due = 0
    recalls_booked = 0
    for r in seen.values():
        if (r.get("due_date") or "")[:7] != target_month:
            continue
        recalls_due += 1
        if r.get("status") in {"Booked", "Completed"}:
            recalls_booked += 1

    effectiveness = round(recalls_booked / recalls_due * 100, 2) if recalls_due else 0.0
    return {
        "recallsDue": recalls_due,
        "recallsBooked": recalls_booked,
        "recallEffectivenessPercentage": effectiveness,
    }


def _months_before(iso_date: str, months: int) -> str:
    """Return ISO date string for N months before the given date string."""
    d = date.fromisoformat(iso_date)
    month = d.month - months
    year = d.year
    if month <= 0:
        month += 12
        year -= 1
    try:
        return d.replace(year=year, month=month).isoformat()
    except ValueError:
        return d.replace(year=year, month=month, day=28).isoformat()


def _years_ago(reference: date, years: int) -> str:
    """Return ISO date string for N years before the reference date."""
    try:
        return reference.replace(year=reference.year - years).isoformat()
    except ValueError:
        return reference.replace(year=reference.year - years, day=28).isoformat()
