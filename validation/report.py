"""Formats ComparisonResult into structured output for logging and the terminal."""
import json
from dataclasses import asdict

from validation.comparator import ComparisonResult, FieldStatus


def to_dict(result: ComparisonResult) -> dict:
    """Serialise a ComparisonResult to a JSON-safe dict for Cloud Logging."""
    fields_dict = {}
    for fr in result.fields:
        entry: dict = {"status": fr.status.value}
        if fr.python_value is not None:
            entry["python"] = fr.python_value
        if fr.n8n_value is not None:
            entry["n8n"] = fr.n8n_value
        if fr.diff_pct is not None:
            entry["diff_pct"] = fr.diff_pct
        if fr.blocks_cutover:
            entry["blocks_cutover"] = True
        fields_dict[fr.field] = entry

    return {
        "run_date": result.run_date,
        "target_month": result.target_month,
        "status": result.overall_status,
        "summary": {
            "total_fields": len(result.fields),
            "matched": len(result.matched),
            "warned": len(result.warned),
            "diverged": len(result.diverged),
            "new_fields": len(result.new_fields),
            "missing_in_python": len(result.missing_in_python),
            "cutover_blockers": len(result.cutover_blockers),
        },
        "fields": fields_dict,
    }


def to_json(result: ComparisonResult, indent: int = 2) -> str:
    return json.dumps(to_dict(result), indent=indent, default=str)


def print_summary(result: ComparisonResult) -> None:
    """Print a human-readable summary to stdout."""
    status_icon = {"PASS": "✓", "WARN": "⚠", "FAIL": "✗"}.get(result.overall_status, "?")
    print(f"\n{status_icon} Comparison [{result.overall_status}]  {result.target_month}  (run: {result.run_date})")
    print(f"  Fields: {len(result.matched)} matched, {len(result.warned)} warned, "
          f"{len(result.diverged)} diverged, {len(result.new_fields)} new, "
          f"{len(result.missing_in_python)} missing")

    if result.cutover_blockers:
        print(f"\n  CUTOVER BLOCKERS ({len(result.cutover_blockers)}):")
        for fr in result.cutover_blockers:
            print(f"    {fr.field}: python={fr.python_value}  n8n={fr.n8n_value}  diff={fr.diff_pct}%")

    if result.diverged:
        print(f"\n  DIVERGED ({len(result.diverged)}):")
        for fr in result.diverged:
            print(f"    {fr.field}: python={fr.python_value}  n8n={fr.n8n_value}  diff={fr.diff_pct}%")

    if result.warned:
        print(f"\n  WARNED ({len(result.warned)}):")
        for fr in result.warned:
            print(f"    {fr.field}: python={fr.python_value}  n8n={fr.n8n_value}  diff={fr.diff_pct}%")

    if result.missing_in_python:
        print(f"\n  MISSING IN PYTHON ({len(result.missing_in_python)}):")
        for fr in result.missing_in_python:
            blocks = " [BLOCKS CUTOVER]" if fr.blocks_cutover else ""
            print(f"    {fr.field}: n8n={fr.n8n_value}{blocks}")

    if result.new_fields:
        print(f"\n  NEW FIELDS (python only) ({len(result.new_fields)}):")
        for fr in result.new_fields:
            print(f"    {fr.field}: {fr.python_value}")

    print()
