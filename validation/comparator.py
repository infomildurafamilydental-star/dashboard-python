from __future__ import annotations

"""Compares Python-generated KPI snapshots against live n8n Firestore documents.

Used exclusively in Phase 1 shadow mode — this module never writes to Firestore.
"""
from dataclasses import dataclass, field
from enum import Enum
from typing import Any

# Fields the frontend currently displays — MISSING_IN_PYTHON on any of these
# blocks Phase 2 cutover.
FRONTEND_DISPLAYED_FIELDS = frozenset({
    # Income
    "income",
    "billedIncome",
    "takings",
    "takingsCash",
    "takingsBankTransfer",
    "takingsEftpos",
    "takingsStripe",
    "takingsClaim",
    "takingsOther",
    "emergencyRevenue",
    "totalEmergencyVisitRevenue",
    "emergencyVisits",
    # Debt
    "debt",
    "debtAging0to30",
    "debtAging30to60",
    "debtAging60to90",
    "debtAging90plus",
    # Appointments
    "appointments",
    "ftaNumbers",
    "ftaPercentage",
    "ftaHours",
    "cancelledNotRebookedNumbers",
    "cancelledNotRebookedHours",
    "cancelledPercentage",
    "onlineBookings",
    "openCotsNextAppointment",
    "hoursWorked",
    "eph",
    # Patients
    "newPatients",
    "lapsedPatients",
    "patientsNotRebooked",
    "patientsNoFutureAppointmentPercentage",
    "patientsSeenLast3Years",
    "uniquePatientsSeen",
    "registeredNoAppointment",
    "overallActivePatients",
    "overallActivePatientsWithEmail",
    "overallActivePatientsWithSms",
    "overallActivePatientsWithReceiveEmail",
    "overallActivePatientsWithReceiveSms",
    "overallActivePatientsWithGdprConsent",
    "recallsDue",
    "recallsBooked",
    "recallEffectivenessPercentage",
    # Marketing
    "emailPercentage",
    "smsPercentage",
    "marketingConsentPercentage",
})

# Manually-entered fields — skip these in comparison (n8n may have them, Python won't)
MANUAL_FIELDS = frozenset({
    "googleReviews",
    "npsScore",
    "avgLifetimeValue",
    "referralSources",  # may come from a non-Dentally source
})

# Absolute tolerance for currency fields (AUD)
_CURRENCY_ABSOLUTE_TOLERANCE = 1.0
_CURRENCY_FIELDS = frozenset({
    "income", "billedIncome", "takings", "takingsCash", "takingsBankTransfer",
    "takingsEftpos", "takingsStripe", "takingsClaim", "takingsOther",
    "debt", "debtAging0to30", "debtAging30to60", "debtAging60to90", "debtAging90plus", "eph",
})

# Percentage tolerance thresholds
_WARN_PCT = 1.0    # 1–5% → WARN
_DIVERGED_PCT = 5.0  # >5% → DIVERGED


class FieldStatus(str, Enum):
    MATCH = "MATCH"
    WARN = "WARN"          # difference 1–5%
    DIVERGED = "DIVERGED"  # difference >5%
    NEW_FIELD = "NEW_FIELD"          # Python has it, n8n doesn't
    MISSING_IN_PYTHON = "MISSING_IN_PYTHON"  # n8n has it, Python doesn't
    SKIPPED = "SKIPPED"    # manual fields, non-numeric, or metadata


@dataclass
class FieldResult:
    field: str
    status: FieldStatus
    python_value: Any = None
    n8n_value: Any = None
    diff_pct: float | None = None
    blocks_cutover: bool = False


@dataclass
class ComparisonResult:
    run_date: str
    target_month: str
    overall_status: str  # "PASS" | "WARN" | "FAIL"
    fields: list[FieldResult] = field(default_factory=list)

    @property
    def matched(self) -> list[FieldResult]:
        return [f for f in self.fields if f.status == FieldStatus.MATCH]

    @property
    def warned(self) -> list[FieldResult]:
        return [f for f in self.fields if f.status == FieldStatus.WARN]

    @property
    def diverged(self) -> list[FieldResult]:
        return [f for f in self.fields if f.status == FieldStatus.DIVERGED]

    @property
    def new_fields(self) -> list[FieldResult]:
        return [f for f in self.fields if f.status == FieldStatus.NEW_FIELD]

    @property
    def missing_in_python(self) -> list[FieldResult]:
        return [f for f in self.fields if f.status == FieldStatus.MISSING_IN_PYTHON]

    @property
    def cutover_blockers(self) -> list[FieldResult]:
        return [f for f in self.fields if f.blocks_cutover]


def compare(
    python_doc: dict,
    n8n_doc: dict,
    run_date: str,
    target_month: str,
) -> ComparisonResult:
    """Compare a Python-generated snapshot against the live n8n Firestore document.

    Args:
        python_doc:    Output of kpi_builder.build_kpi_snapshot()
        n8n_doc:       Document read from the live kpi_snapshots collection
        run_date:      ISO date string for today (YYYY-MM-DD)
        target_month:  ISO year-month string (YYYY-MM)
    """
    results: list[FieldResult] = []

    all_keys = (
        set(python_doc.keys()) | set(n8n_doc.keys())
    ) - MANUAL_FIELDS - {"createdAt", "_source", "_updated_at", "procedures"}

    for key in sorted(all_keys):
        result = _compare_field(key, python_doc, n8n_doc)
        results.append(result)

    overall = _derive_overall_status(results)

    return ComparisonResult(
        run_date=run_date,
        target_month=target_month,
        overall_status=overall,
        fields=results,
    )


def _compare_field(key: str, python_doc: dict, n8n_doc: dict) -> FieldResult:
    in_python = key in python_doc
    in_n8n = key in n8n_doc

    if not in_python and in_n8n:
        return FieldResult(
            field=key,
            status=FieldStatus.MISSING_IN_PYTHON,
            n8n_value=n8n_doc[key],
            blocks_cutover=key in FRONTEND_DISPLAYED_FIELDS,
        )

    if in_python and not in_n8n:
        return FieldResult(
            field=key,
            status=FieldStatus.NEW_FIELD,
            python_value=python_doc[key],
        )

    py_val = python_doc[key]
    n8n_val = n8n_doc[key]

    # Non-numeric fields — just mark as match/diverged by equality
    if not _is_numeric(py_val) or not _is_numeric(n8n_val):
        status = FieldStatus.MATCH if py_val == n8n_val else FieldStatus.DIVERGED
        return FieldResult(
            field=key,
            status=status,
            python_value=py_val,
            n8n_value=n8n_val,
            blocks_cutover=status == FieldStatus.DIVERGED and key in FRONTEND_DISPLAYED_FIELDS,
        )

    py_f = float(py_val)
    n8n_f = float(n8n_val)

    if key in _CURRENCY_FIELDS:
        diff = abs(py_f - n8n_f)
        status = FieldStatus.MATCH if diff <= _CURRENCY_ABSOLUTE_TOLERANCE else (
            FieldStatus.WARN if diff <= _CURRENCY_ABSOLUTE_TOLERANCE * 10 else FieldStatus.DIVERGED
        )
        diff_pct = round(diff / max(abs(n8n_f), 0.01) * 100, 2)
    else:
        denominator = max(abs(n8n_f), 0.01)
        diff_pct = round(abs(py_f - n8n_f) / denominator * 100, 2)
        if diff_pct <= _WARN_PCT:
            status = FieldStatus.MATCH
        elif diff_pct <= _DIVERGED_PCT:
            status = FieldStatus.WARN
        else:
            status = FieldStatus.DIVERGED

    return FieldResult(
        field=key,
        status=status,
        python_value=py_f,
        n8n_value=n8n_f,
        diff_pct=diff_pct,
        blocks_cutover=status == FieldStatus.DIVERGED and key in FRONTEND_DISPLAYED_FIELDS,
    )


def _derive_overall_status(results: list[FieldResult]) -> str:
    if any(r.status == FieldStatus.DIVERGED for r in results):
        return "FAIL"
    if any(r.status in (FieldStatus.WARN, FieldStatus.MISSING_IN_PYTHON) for r in results):
        return "WARN"
    return "PASS"


def _is_numeric(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)
