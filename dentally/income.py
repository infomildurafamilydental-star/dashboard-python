"""Fetches income and takings data from the Dentally API.

Returns a flat dict whose keys match KpiSnapshot field names directly.
"""
import re
from datetime import date, timedelta

from dentally.client import DentallyClient

# Maps Dentally payment method strings (capitalised) to KpiSnapshot field names
_PAYMENT_METHOD_MAP: dict[str, str] = {
    "Cash":          "takingsCash",
    "Bank Transfer": "takingsBankTransfer",
    "Eftpos":        "takingsEftpos",
    "Stripe":        "takingsStripe",
    "Claim":         "takingsClaim",
}

_EMERGENCY_CODES: frozenset[str] = frozenset({"013", "014", "88013"})


def fetch_income(client: DentallyClient, start_date: date, end_date: date) -> dict:
    """Fetch income, takings, and payment method breakdown for a date range.

    Returns keys:
        income              — total invoiced amount (billed)
        billedIncome        — production value from invoice_items grand total
        takings             — total collected (all payment methods)
        takingsCash
        takingsBankTransfer
        takingsEftpos
        takingsStripe
        takingsClaim
        takingsOther        — anything not in the known payment method map
        procedures          — list of {code, name, quantity, total} dicts sorted desc by total
        emergencyVisits     — count of invoices with at least one emergency code
        emergencyRevenue    — sum of emergency code line items only
        totalEmergencyVisitRevenue — full invoice totals for emergency visits
        emergencyCodes      — per-code {count, revenue} for 013/014/88013/88014
        emergencyCoTreatments — related non-emergency treatments in emergency visits
    """
    start = start_date.isoformat()
    end = end_date.isoformat()

    invoices = client.paginate(
        "/invoices",
        {"dated_on_after": start, "dated_on_before": end},
    )
    income = sum(_to_float(inv.get("amount", 0)) for inv in invoices)

    payment_plans = client.paginate("/payment_plans", {})
    plan_names: dict[int, str] = {p["id"]: p["name"] for p in payment_plans if p.get("id")}

    payment_records = client.paginate(
        "/payments",
        {"dated_after": start, "dated_before": end},
    )

    # Some plan IDs on payments are not returned by the list endpoint (e.g. CDBS, HCF, DVA).
    # Resolve them individually so they appear by name rather than "Unallocated".
    unknown_plan_ids = {
        r["payment_plan_id"] for r in payment_records
        if r.get("payment_plan_id") and r["payment_plan_id"] not in plan_names
    }
    for pid in unknown_plan_ids:
        try:
            resp = client.get(f"/payment_plans/{pid}")
            pp = resp.get("payment_plan", {})
            if pp.get("name"):
                plan_names[pp["id"]] = pp["name"]
        except Exception:
            plan_names[pid] = f"Plan {pid}"

    takings_by_type: dict[str, float] = {}
    fee_schedule_income: dict[str, float] = {}
    for record in payment_records:
        method = record.get("method") or "Other"
        amount = _to_float(record.get("amount", 0))
        field = _PAYMENT_METHOD_MAP.get(method, "takingsOther")
        takings_by_type[field] = takings_by_type.get(field, 0.0) + amount

        plan_id = record.get("payment_plan_id")
        plan_name = plan_names.get(plan_id, "Unallocated") if plan_id else "Unallocated"
        fee_schedule_income[plan_name] = round(fee_schedule_income.get(plan_name, 0.0) + amount, 2)
    takings_total = sum(takings_by_type.values())

    invoice_item_records = _fetch_invoice_item_records(client, start_date, end_date)
    billed_income, procedures = _aggregate_invoice_items(invoice_item_records)
    emergency_stats = _compute_emergency_stats(invoice_item_records)

    return {
        "income": round(income, 2),
        "billedIncome": round(billed_income, 2),
        "takings": round(takings_total, 2),
        "takingsCash": round(takings_by_type.get("takingsCash", 0.0), 2),
        "takingsBankTransfer": round(takings_by_type.get("takingsBankTransfer", 0.0), 2),
        "takingsEftpos": round(takings_by_type.get("takingsEftpos", 0.0), 2),
        "takingsStripe": round(takings_by_type.get("takingsStripe", 0.0), 2),
        "takingsClaim": round(takings_by_type.get("takingsClaim", 0.0), 2),
        "takingsOther": round(takings_by_type.get("takingsOther", 0.0), 2),
        "feeScheduleIncome": fee_schedule_income,
        "procedures": procedures,
        **emergency_stats,
    }


def fetch_income_by_practitioner(
    client: DentallyClient, start_date: date, end_date: date
) -> dict[str, dict]:
    """Returns income + emergency stats keyed by practitioner_id.

    Invoices don't carry practitioner_id — invoice_items do.
    Uses the same timezone-offset window as _fetch_invoice_item_records.

    Each value dict contains:
        income                — total billed amount
        emergencyCodes        — per-code {count, revenue} for 013/014/88013/88014
        emergencyCoTreatments — co-treatments on emergency visits
    """
    items = _fetch_invoice_item_records(client, start_date, end_date)

    items_by_practitioner: dict[str, list[dict]] = {}
    for item in items:
        pid = str(item.get("practitioner_id") or "unknown")
        items_by_practitioner.setdefault(pid, []).append(item)

    result: dict[str, dict] = {}
    for pid, practitioner_items in items_by_practitioner.items():
        income = 0.0
        for item in practitioner_items:
            qty = _to_float(item.get("quantity") or 1)
            raw_total = item.get("total_price")
            line_total = (
                _to_float(raw_total)
                if raw_total is not None
                else _to_float(item.get("item_price") or 0) * qty
            )
            income += line_total
        emergency = _compute_emergency_stats(practitioner_items)
        result[pid] = {
            "income": round(income, 2),
            "emergencyCodes": emergency["emergencyCodes"],
            "emergencyCoTreatments": emergency["emergencyCoTreatments"],
        }

    return result


def _fetch_invoice_item_records(
    client: DentallyClient, start_date: date, end_date: date
) -> list[dict]:
    """Fetch raw invoice_item records using n8n's timezone offset params."""
    after = (start_date - timedelta(days=1)).isoformat() + "T11:00:00"
    before = end_date.isoformat() + "T10:50:00"
    return client.paginate(
        "/invoice_items",
        {"updated_after": after, "updated_before": before},
    )


def _compute_emergency_stats(records: list[dict]) -> dict:
    """Mirrors n8n emergency workflow: group by invoice_id, flag invoices with
    emergency codes 013/014/88013/88014, compute visits/revenue/co-treatments.
    """
    invoices: dict[str, dict] = {}

    for item in records:
        invoice_id = item.get("invoice_id")
        if not invoice_id:
            continue

        raw_name = item.get("name") or ""
        m = re.match(r"^([^\-\s]+)\s*-\s*(.*)$", raw_name)
        code = m.group(1) if m else None

        qty = _to_float(item.get("quantity") or 0)
        raw_total = item.get("total_price")
        line_total = _to_float(raw_total) if raw_total else _to_float(item.get("item_price") or 0) * qty

        inv = invoices.setdefault(str(invoice_id), {"items": [], "total": 0.0, "has_emergency": False})
        inv["items"].append({"code": code, "line_total": line_total, "name": raw_name})
        inv["total"] += line_total

        if code and code in _EMERGENCY_CODES:
            inv["has_emergency"] = True

    emergency_visits = 0
    emergency_revenue = 0.0
    total_visit_revenue = 0.0
    emergency_codes: dict[str, dict] = {c: {"count": 0, "revenue": 0.0} for c in sorted(_EMERGENCY_CODES)}
    related_map: dict[str, dict] = {}

    for inv in invoices.values():
        if not inv["has_emergency"]:
            continue
        emergency_visits += 1
        total_visit_revenue += inv["total"]

        for it in inv["items"]:
            code = it["code"]
            if code and code in _EMERGENCY_CODES:
                emergency_codes[code]["count"] += 1
                emergency_codes[code]["revenue"] += it["line_total"]
                emergency_revenue += it["line_total"]
            elif code:
                parts = it["name"].split(" - ", 1)
                desc = parts[1] if len(parts) > 1 else it["name"]
                entry = related_map.setdefault(code, {"count": 0, "revenue": 0.0, "description": desc})
                entry["count"] += 1
                entry["revenue"] += it["line_total"]

    co_treatments = sorted(
        [
            {"code": c, "description": v["description"], "count": v["count"], "revenue": round(v["revenue"], 2)}
            for c, v in related_map.items()
        ],
        key=lambda x: (-x["count"], -x["revenue"]),
    )

    return {
        "emergencyVisits": emergency_visits,
        "emergencyRevenue": round(emergency_revenue, 2),
        "totalEmergencyVisitRevenue": round(total_visit_revenue, 2),
        "emergencyCodes": {
            c: {"count": v["count"], "revenue": round(v["revenue"], 2)}
            for c, v in emergency_codes.items()
        },
        "emergencyCoTreatments": co_treatments,
    }


def _aggregate_invoice_items(records: list[dict]) -> tuple[float, list[dict]]:
    """Aggregate invoice_item records into (grand_total, procedures_list).

    Mirrors n8n's Calculate Totals14 logic:
    - Extracts code from "CODE - Description" name format
    - Groups by code or normalised name; deposits get their own bucket
    - Uses most-frequent clean name as display name per group
    - Sorts descending by total, drops zero-total entries
    """
    groups: dict[str, dict] = {}

    for item in records:
        raw_name = item.get("name") or "Unknown"
        normalised = re.sub(r"\s+", " ", re.sub(r"[–—]", "-", raw_name.lower())).strip()

        m = re.match(r"^([^\-\s]+)\s*-\s*(.*)$", raw_name)
        code = m.group(1) if m else None
        clean_name = m.group(2) if m else raw_name

        if "deposit" in normalised:
            key = "deposit"
        elif code:
            key = f"code_{code}"
        else:
            key = re.sub(r"\s+", " ", re.sub(r"[–—]", "-", clean_name.lower())).strip()

        qty = _to_float(item.get("quantity") or 0)
        raw_total = item.get("total_price")
        line_total = _to_float(raw_total) if raw_total else _to_float(item.get("item_price") or 0) * qty

        if key not in groups:
            groups[key] = {"code": code, "name_counts": {}, "quantity": 0.0, "total": 0.0}

        display = clean_name.strip()
        groups[key]["name_counts"][display] = groups[key]["name_counts"].get(display, 0) + 1
        groups[key]["quantity"] += qty
        groups[key]["total"] += line_total

    final = []
    for key, entry in groups.items():
        best_name = max(entry["name_counts"], key=lambda n: entry["name_counts"][n], default="")
        if key == "deposit":
            best_name = "Deposit"
        total = round(entry["total"], 2)
        if total == 0:
            continue
        final.append({
            "code": entry["code"],
            "name": best_name,
            "quantity": entry["quantity"],
            "total": total,
        })

    final.sort(key=lambda x: x["total"], reverse=True)
    grand_total = round(sum(x["total"] for x in final), 2)
    return grand_total, final


def _to_float(value: object) -> float:
    try:
        return float(value)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return 0.0
