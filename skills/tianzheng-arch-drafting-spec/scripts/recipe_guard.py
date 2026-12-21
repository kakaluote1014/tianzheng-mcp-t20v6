"""Check proposed drawing parameters before creating any drawing entities."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

if __package__:
    from .drawing_audit import audit_drawing, write_detail
    from .rule_engine import Status
    from .rule_match import DATA_DIR, load_rules, load_source_catalog, read_object
else:
    from drawing_audit import audit_drawing, write_detail
    from rule_engine import Status
    from rule_match import DATA_DIR, load_rules, load_source_catalog, read_object


def clause_anchors(references: set[str], catalog: dict) -> dict:
    source_prefixes = {source["source_id"]: f"{source['standard_code']}@{source['version']}"
                       for source in catalog["local_sources"]}
    anchors = {}
    for reference in sorted(references):
        path = (DATA_DIR.parent / reference).resolve()
        if not path.is_relative_to(DATA_DIR / "clauses"):
            raise ValueError(f"clause card reference outside data/clauses: {reference}")
        card = read_object(path)
        anchor = card["page_anchor"]
        anchors[card["canonical_id"]] = anchor
        anchors.setdefault(card["canonical_id"].split("(", 1)[0], anchor)
        prefix = card["canonical_id"].split("#", 1)[0]
        companion_anchors = {source_prefixes[companion["source_id"]]: companion
                             for companion in card.get("companion_source_files", [])
                             if companion["source_id"] in source_prefixes}
        for identifier in card.get("related_canonical_ids", []):
            related_prefix = identifier.split("#", 1)[0]
            related = anchor if related_prefix == prefix else companion_anchors.get(related_prefix)
            if related:
                anchors.setdefault(identifier, related)
        for field in ("verified_items", "verified_clauses"):
            for item in card.get(field, {}):
                if isinstance(item, str) and item[:1].isdigit():
                    anchors.setdefault(f"{prefix}#{item}", anchor)
        for subclause in card.get("subclauses", []):
            anchors[subclause["canonical_id"]] = subclause
    return anchors


def blocking_issue(issue: dict, anchors: dict) -> list[dict]:
    canonical = issue.get("canonical_clause_id")
    violations = issue.get("violations") or [{}]
    findings = []
    for violation in violations:
        clause = violation.get("canonical_clause_id", canonical)
        fallback = issue if clause == canonical else {}
        anchor = anchors.get(clause)
        if anchor is None and clause:
            anchor = anchors.get(clause.split("(", 1)[0])
        if anchor is None:
            anchor = fallback
        advice = violation.get("design_parameter")
        if advice is None and violation:
            advice = {key: violation[key] for key in ("parameter", "operator", "target")}
        detail = issue.get("detail")
        if advice is None and detail:
            field, separator, expected = detail.partition(": ")
            if separator and field.replace("_", "").isidentifier():
                advice = {"parameter": field, "instruction": expected}
        finding = {
            "component_id": issue["component_id"],
            "rule_id": issue.get("rule_id"),
            "status": issue["status"],
            "reason_code": violation.get("reason_code", issue["reason_code"]),
            "canonical_clause_id": clause,
            "pdf_pages": anchor.get("pdf_pages", []),
            "printed_pages": anchor.get("printed_pages", anchor.get("atlas_pages", [])),
            "recommendation": advice,
        }
        for key in ("parameter", "actual"):
            if key in violation:
                finding[key] = violation[key]
        if detail:
            finding["detail"] = detail
        if "cross_standard_verification" in issue:
            finding["cross_standard_verification"] = issue["cross_standard_verification"]
        for field in ("linked_rule_ids", "pending_checks"):
            if field in issue:
                finding[field] = issue[field]
        findings.append(finding)
    return findings


def guard_recipe(payload, rules: list[dict], catalog: dict) -> dict:
    if not payload or (isinstance(payload, dict) and
                       ("components" in payload or "project" in payload) and not payload.get("components")):
        raise ValueError("recipe: expected at least one component")

    audit = audit_drawing(payload, rules, catalog)
    summary = audit["summary"]
    blocked = bool(summary[Status.FAIL] or summary[Status.ERROR])
    blockers, warnings = [], []
    failed_ids = set()
    for issue in audit["issues"]:
        if issue["status"] in (Status.FAIL, Status.ERROR):
            failed_ids.add(issue.get("rule_id"))
            failed_ids.update(issue.get("linked_rule_ids", []))
    references = {
        reference
        for rule in rules if rule["rule_id"] in failed_ids
        for reference in rule.get("clause_card_refs", [rule.get("clause_card_ref")])
        if reference
    }
    anchors = clause_anchors(references, catalog)
    for issue in audit["issues"]:
        if issue["status"] in (Status.FAIL, Status.ERROR):
            blockers.extend(blocking_issue(issue, anchors))
        else:
            warnings.append(issue)
    if blocked:
        status = "BLOCKED"
    elif not rules:
        status = "NO_RULES"
    else:
        status = "REVIEW" if warnings else "ALLOW"
    return {**audit, "status": status, "blocked": blocked, "blockers": blockers, "warnings": warnings}


def reject_nonfinite(value: str):
    raise ValueError(f"recipe: invalid non-finite JSON number {value}")


def compact_output(report: dict) -> None:
    summary = report["summary"]
    print(f"{report['status']} | " + " | ".join(f"{status} {summary[status]}" for status in Status))
    for issue in report["blockers"]:
        identifier = issue["canonical_clause_id"] or issue.get("rule_id") or "input"
        pages = "/".join(map(str, issue["pdf_pages"]))
        anchor = f" PDF {pages}" if pages else ""
        line = f"- {issue['component_id']} {issue['status']} {identifier}{anchor} {issue['reason_code']}"
        suggestion = issue["recommendation"]
        if suggestion and "target" in suggestion:
            target = json.dumps(suggestion["target"], ensure_ascii=False)
            actual = json.dumps(issue["actual"], ensure_ascii=False)
            line += f" {issue['parameter']}={actual} → {suggestion['parameter']} {suggestion['operator']} {target}"
        elif suggestion:
            line += f" 修正 {suggestion['parameter']} ({suggestion['instruction']})"
        elif issue.get("detail"):
            line += f" 修正输入 {issue['detail']}"
        print(line)
    if report["warnings"]:
        for issue in report["warnings"][:10]:
            print(f"- {issue['component_id']} REVIEW {issue['rule_id']} {issue['reason_code']}")
        if len(report["warnings"]) > 10:
            print(f"另有 {len(report['warnings']) - 10} 项待复核，见 --detail-out")
    pending = report["pending_source_verification"]
    if pending:
        print("待核通规 " + " / ".join(source["standard_code"] for source in pending))
    if report["status"] == "NO_RULES":
        print("当前状态门禁下无已启用规则")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=Path, required=True)
    parser.add_argument("--include-drafts", action="store_true")
    parser.add_argument("--no-fail-exit", action="store_true")
    parser.add_argument("--json", action="store_true")
    parser.add_argument("--detail-out", type=Path)
    args = parser.parse_args()
    try:
        payload = json.loads(args.input.read_text(encoding="utf-8-sig"), parse_constant=reject_nonfinite)
        report = guard_recipe(payload, load_rules(args.include_drafts), load_source_catalog())
        if args.detail_out:
            if args.detail_out.resolve() == args.input.resolve():
                raise ValueError("--detail-out must differ from --input")
            write_detail(args.detail_out, report)
    except (OSError, ValueError, KeyError, TypeError) as error:
        result = {"status": "BLOCKED", "blocked": True, "reason_code": "RECIPE_INPUT_ERROR", "detail": str(error)}
        print(json.dumps(result, ensure_ascii=False) if args.json else f"BLOCKED ERROR 修正输入 {error}")
        return 0 if args.no_fail_exit else 2
    if args.json:
        keys = ("status", "blocked", "summary", "blockers", "warnings", "pending_source_verification")
        print(json.dumps({key: report[key] for key in keys}, ensure_ascii=False, separators=(",", ":")))
    else:
        compact_output(report)
    if report["blocked"] and not args.no_fail_exit:
        return 2 if report["summary"][Status.ERROR] else 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
