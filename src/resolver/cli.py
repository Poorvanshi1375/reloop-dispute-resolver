"""Command line: run a data directory, resolve one JSON case, or explain a single decision."""

import argparse
import json
import logging
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Optional

from .extract_llm import PROVIDERS, LLMExtractor, detect_provider, missing_requirement
from .history import DEFAULT_PATTERN_MIN, apply_history
from .loaders import DataError, Dataset, load_case_json, load_config, load_dataset
from .merge import CrossCheckedExtractor, Extraction, heuristic_only
from .models import FACT_FIELDS, FactValue, Facts, Message, Order, Verdict
from .report import write_outputs
from .rules import Case, Decision, build_case, evaluate, processing_error, tracking_evidence

log = logging.getLogger("resolver")

Extractor = Callable[[Order, list[Message]], Extraction]


@dataclass
class Resolution:
    verdicts: list[Verdict]
    cases: dict[str, Case]
    decisions: dict[str, Decision]


def resolve_dataset(data: Dataset, config: dict, extractor: Extractor = heuristic_only) -> Resolution:
    """Decide every order; one failing case becomes escalate + processing_error and the run continues."""
    cases: dict[str, Case] = {}
    decisions: dict[str, Decision] = {}
    verdicts: dict[str, Verdict] = {}
    for order_id in sorted(data.orders):
        order = data.orders[order_id]
        try:
            extraction = extractor(order, data.messages.get(order_id, []))
            case = build_case(
                order,
                data.tracking.get(order_id),
                extraction.facts,
                config,
                [*data.issues.flags.get(order_id, []), *extraction.flags],
                extraction.disagreements,
                extraction.llm_only,
            )
            decision = evaluate(case)
        except Exception as exc:  # one bad case must never stop the run
            log.exception("case %s failed", order_id)
            verdicts[order_id] = processing_error(order_id, exc)
            continue
        cases[order_id] = case
        decisions[order_id] = decision
        verdicts[order_id] = decision.verdict

    pattern_min = int(config.get("PATTERN_MIN", DEFAULT_PATTERN_MIN))
    verdicts = apply_history(list(cases.values()), verdicts, pattern_min)
    return Resolution([verdicts[o] for o in sorted(verdicts)], cases, decisions)


def _config(path: Optional[str]) -> dict:
    if path:
        return load_config(path)
    default = Path("config.yaml")
    return load_config(default if default.is_file() else None)


def _extractor(mode: str, config: dict, provider: Optional[str] = None) -> Extractor:
    """heuristic: offline only. llm: LLM cross-checked by the heuristic. auto: llm if any provider has a key."""
    if mode == "heuristic":
        return heuristic_only
    preferred = provider or str((config.get("llm") or {}).get("provider", "anthropic"))
    if preferred not in PROVIDERS:
        raise DataError(f"unknown LLM provider {preferred!r}; use one of {', '.join(PROVIDERS)}")
    if mode == "auto":
        found = detect_provider(preferred)
        if found is None:
            return heuristic_only
        return CrossCheckedExtractor(LLMExtractor.from_config(config, provider=found))
    problem = missing_requirement(preferred)
    if problem:
        raise DataError(problem)
    return CrossCheckedExtractor(LLMExtractor.from_config(config, provider=preferred))


def _print_table(verdicts: list[Verdict]) -> None:
    for v in verdicts:
        flags = ", ".join(v.flags)
        print(f"{v.order_id:<8} {v.verdict.value:<9} {v.confidence.value:<7} {v.rule_id:<14} {flags}")


def cmd_run(args) -> int:
    config = _config(args.config)
    data = load_dataset(args.data_dir, config)
    result = resolve_dataset(data, config, _extractor(args.extractor, config, args.llm_provider))
    paths = write_outputs(result.verdicts, args.out, data.issues.warnings)
    _print_table(result.verdicts)
    counts = {k: sum(1 for v in result.verdicts if v.verdict.value == k) for k in ("refund", "deny", "escalate")}
    print(f"\n{len(result.verdicts)} disputes: " + ", ".join(f"{n} {k}" for k, n in counts.items()))
    print("wrote " + ", ".join(str(p) for p in paths))
    return 0


def cmd_case(args) -> int:
    config = _config(args.config)
    base = load_dataset(args.data_dir, config) if args.data_dir else None
    data, order_id = load_case_json(args.json, config, base)
    result = resolve_dataset(data, config, _extractor(args.extractor, config, args.llm_provider))
    verdict = next(v for v in result.verdicts if v.order_id == order_id)
    print(json.dumps(verdict.model_dump(mode="json"), indent=2, ensure_ascii=False))
    return 0


def _fact_line(name: str, facts: Facts) -> str:
    fact = getattr(facts, name)
    line = f"  {fact.value.value:<8} {name}"
    if fact.value == FactValue.YES:
        when = fact.message_date.isoformat() if fact.message_date else "undated"
        line += f'  [{when}] "{fact.quote}"'
    return line


def cmd_explain(args) -> int:
    config = _config(args.config)
    data = load_dataset(args.data_dir, config)
    result = resolve_dataset(data, config, _extractor(args.extractor, config, args.llm_provider))
    order_id = args.order_id.strip().lstrip("#").upper()
    verdict = next((v for v in result.verdicts if v.order_id == order_id), None)
    if verdict is None:
        raise DataError(f"{order_id} is not in {args.data_dir}")

    order = data.orders[order_id]
    print(f"{order_id}: {order.item} | buyer {order.buyer_handle} | seller {order.seller_handle}")
    print(f'Dispute: "{order.dispute_reason}" filed {order.dispute_filed_date or "unknown date"}')

    case = result.cases.get(order_id)
    if case is not None:
        moving = case.state.value in ("in_transit", "stalled") and case.stall_age is not None
        stall = f", last scan {case.stall_age} day(s) before the dispute" if moving else ""
        print(f"Dispute type: {case.category.value} | Tracking state: {case.state.value}{stall}")
        print(f"  {tracking_evidence(case)}")

    print("\nMessages (ordered):")
    for m in data.messages.get(order_id, []) or []:
        when = m.date.isoformat() if m.date else "undated"
        print(f"  [{when}] {m.speaker_role.value}: {m.text}")
    if not data.messages.get(order_id):
        print("  (no chat)")

    if case is not None:
        print(f"\nFacts ({case.facts.extractor}):")
        for name in FACT_FIELDS:
            print(_fact_line(name, case.facts))
        if case.disagreements:
            print("Readers differ on: " + ", ".join(sorted(case.disagreements)))
        if case.llm_only:
            print("Found only by the AI reader: " + ", ".join(sorted(case.llm_only)))
        steps = result.decisions[order_id].trace.steps
        print("\nRule path: " + " -> ".join(steps) + "  (decided)")

    print(f"\nVerdict: {verdict.verdict.value.upper()} ({verdict.confidence.value}) under {verdict.rule_id}")
    print(f"Reason: {verdict.reason}")
    for item in verdict.evidence:
        print(f"  evidence: {item}")
    print(f"Flags: {', '.join(verdict.flags) or '-'}")
    print(f"Missing info: {', '.join(verdict.missing_info) or '-'}")
    print(f"Review priority: {verdict.review_priority.value}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="resolver", description="ReLoop dispute resolver")
    sub = parser.add_subparsers(dest="command", required=True)

    def common(p, data_dir_required: bool):
        p.add_argument("--config", help="config.yaml (default: ./config.yaml if present)")
        p.add_argument("--extractor", choices=("auto", "heuristic", "llm"), default="auto")
        p.add_argument("--llm-provider", choices=PROVIDERS, help="override llm.provider in the config")
        if data_dir_required:
            p.add_argument("--data-dir", default="data/sample")

    run = sub.add_parser("run", help="decide every dispute in a data directory")
    common(run, True)
    run.add_argument("--out", default="outputs")
    run.set_defaults(func=cmd_run)

    case = sub.add_parser("case", help="decide one dispute from a JSON file")
    common(case, False)
    case.add_argument("--json", required=True, help="case file: {order, tracking, chat}")
    case.add_argument("--data-dir", help="optional history context for Rule 6")
    case.set_defaults(func=cmd_case)

    explain = sub.add_parser("explain", help="show facts, rule path and verdict for one dispute")
    common(explain, True)
    explain.add_argument("order_id")
    explain.set_defaults(func=cmd_explain)
    return parser


def main(argv: Optional[list[str]] = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(errors="replace")
    logging.basicConfig(level=logging.WARNING, format="warning: %(message)s")
    args = build_parser().parse_args(argv)
    try:
        return args.func(args)
    except DataError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
