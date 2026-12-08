"""Write verdicts as CSV, JSON and a markdown report. Output is deterministic: sorted, no timestamps."""

import csv
import io
import json
from collections import Counter
from pathlib import Path

from .models import ConfidenceLevel, Verdict, VerdictType

CSV_COLUMNS = (
    "order_id",
    "verdict",
    "confidence",
    "rule_id",
    "reason",
    "evidence",
    "flags",
    "missing_info",
    "review_priority",
    "extractor_used",
)


def _sorted(verdicts: list[Verdict]) -> list[Verdict]:
    return sorted(verdicts, key=lambda v: v.order_id)


def csv_row(verdict: Verdict) -> dict[str, str]:
    data = verdict.model_dump(mode="json")
    return {
        **{key: data[key] for key in CSV_COLUMNS},
        "evidence": " | ".join(verdict.evidence),
        "flags": ";".join(verdict.flags),
        "missing_info": ";".join(verdict.missing_info),
    }


def to_csv(verdicts: list[Verdict]) -> str:
    buffer = io.StringIO()
    writer = csv.DictWriter(buffer, fieldnames=CSV_COLUMNS, lineterminator="\n")
    writer.writeheader()
    for verdict in _sorted(verdicts):
        writer.writerow(csv_row(verdict))
    return buffer.getvalue()


def summary(verdicts: list[Verdict]) -> dict:
    by_verdict = Counter(v.verdict.value for v in verdicts)
    by_confidence = Counter(v.confidence.value for v in verdicts)
    return {
        "total": len(verdicts),
        "verdicts": {v.value: by_verdict.get(v.value, 0) for v in VerdictType},
        "confidence": {c.value: by_confidence.get(c.value, 0) for c in ConfidenceLevel},
        "high_priority_reviews": sum(1 for v in verdicts if v.review_priority.value == "high"),
    }


def to_json(verdicts: list[Verdict], warnings: list[str]) -> str:
    payload = {
        "summary": summary(verdicts),
        "warnings": warnings,
        "verdicts": [v.model_dump(mode="json") for v in _sorted(verdicts)],
    }
    return json.dumps(payload, indent=2, ensure_ascii=False) + "\n"


def _cell(text: str) -> str:
    return text.replace("|", "\\|").replace("\n", " ")


def to_markdown(verdicts: list[Verdict], warnings: list[str]) -> str:
    stats = summary(verdicts)
    counts = ", ".join(f"{n} {name}" for name, n in stats["verdicts"].items())
    spread = ", ".join(f"{n} {name}" for name, n in stats["confidence"].items())
    lines = [
        "# Dispute verdicts",
        "",
        f"{stats['total']} disputes: {counts}.",
        f"Confidence: {spread}. High-priority reviews: {stats['high_priority_reviews']}.",
        "",
        "| Order | Verdict | Confidence | Rule | Flags | Reason |",
        "| --- | --- | --- | --- | --- | --- |",
    ]
    for v in _sorted(verdicts):
        flags = ", ".join(v.flags) or "-"
        lines.append(
            f"| {v.order_id} | {v.verdict.value} | {v.confidence.value} | {v.rule_id} | {_cell(flags)} | {_cell(v.reason)} |"
        )

    lines += ["", "## Evidence and missing information", ""]
    for v in _sorted(verdicts):
        lines.append(f"### {v.order_id}: {v.verdict.value} ({v.confidence.value}, {v.rule_id})")
        lines.append("")
        lines += [f"- {e}" for e in v.evidence] or ["- (no evidence quoted)"]
        if v.missing_info:
            lines.append(f"- Missing: {', '.join(v.missing_info)}")
        lines.append("")

    if warnings:
        lines += ["## Input warnings", ""] + [f"- {_cell(w)}" for w in warnings] + [""]
    return "\n".join(lines)


def write_outputs(verdicts: list[Verdict], out_dir: Path | str, warnings: list[str]) -> list[Path]:
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    files = {
        "verdicts.csv": to_csv(verdicts),
        "verdicts.json": to_json(verdicts, warnings),
        "report.md": to_markdown(verdicts, warnings),
    }
    paths = []
    for name, content in files.items():
        path = out / name
        path.write_bytes(content.encode("utf-8"))
        paths.append(path)
    return paths
