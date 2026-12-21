"""Audit offline component or D-V2 readback JSON against local rule cards."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from tempfile import NamedTemporaryFile

if __package__:
    from .rule_engine import Status, evaluate_rule, verdict
    from .rule_match import load_rules, load_source_catalog, pending_sources
else:
    from rule_engine import Status, evaluate_rule, verdict
    from rule_match import load_rules, load_source_catalog, pending_sources


def adapt_entrance_clearance(readback: dict, context: dict | None = None) -> dict:
    """Map geometry reported by analyze_entrance_clearance and keep software diagnostics."""
    if not isinstance(readback, dict):
        raise ValueError("analyze_entrance_clearance: expected a JSON object")
    component = {**readback, **(context or {})}
    if "door_swing_geometry" not in component:
        door = {}
        for field, keys in (
            ("swing_direction", ("swing_direction", "door_swing_direction")),
            ("farthest_point_from_wall_mm",
             ("farthest_point_from_wall_mm", "door_swing_farthest_point_from_wall_mm")),
            ("active_leaf_farthest_point_from_wall_mm", ("active_leaf_farthest_point_from_wall_mm",)),
        ):
            for key in keys:
                if key in readback:
                    door[field] = readback[key]
                    break
        if door:
            component["door_swing_geometry"] = door
    if "platform_geometry" not in component:
        platform = {key: readback[key] for key in ("edge_identifiable", "platform_edge_from_wall_mm")
                    if key in readback}
        if "edge_identifiable" not in platform and platform.get("platform_edge_from_wall_mm") is not None:
            platform["edge_identifiable"] = True
        if platform:
            component["platform_geometry"] = platform
    for source, target in (("platform_margin_mm", "software_geometry_margin_mm"),
                           ("encroaches_step", "encroaches_step")):
        if source in readback:
            component[target] = readback[source]
    return component


def component_context(component: dict, project: dict) -> dict:
    context = {**project, **component}
    for field in ("analyze_entrance_clearance", "readback"):
        if field in component:
            readback = component[field]
            if isinstance(readback, dict) and "analyze_entrance_clearance" in readback:
                readback = readback["analyze_entrance_clearance"]
            return adapt_entrance_clearance(readback, context)
    if component.get("tool") == "analyze_entrance_clearance" and "result" in component:
        return adapt_entrance_clearance(component["result"], context)
    if "platform_margin_mm" in component or "encroaches_step" in component:
        return adapt_entrance_clearance(component, context)
    return context


def audit_drawing(payload, rules: list[dict], catalog: dict) -> dict:
    project = {}
    if isinstance(payload, list):
        components = payload
    elif isinstance(payload, dict):
        project = payload.get("project", {})
        components = payload.get("components", [payload])
    else:
        raise ValueError("input: expected a component, component list, or drawing object")
    if not isinstance(project, dict) or not isinstance(components, list):
        raise ValueError("project must be an object and components must be a list")
    counts = {status.value: 0 for status in Status}
    applicable = 0
    issues = []
    detail = []
    pending = {}
    for number, component in enumerate(components, 1):
        component_id = str(component.get("component_id", number)) if isinstance(component, dict) else str(number)
        context = None
        try:
            if not isinstance(component, dict):
                raise ValueError("component: expected an object")
            context = component_context(component, project)
            results = [evaluate_rule(rule, context) for rule in rules]
            relevant = [rule for rule, result in zip(rules, results)
                        if result.get("scope_status") == "applicable" and result["status"] != Status.NA]
            sources = pending_sources(relevant, catalog)
            pending.update((source["source_id"], source) for source in sources)
        except (TypeError, ValueError, KeyError) as error:
            results = [verdict(Status.ERROR, "INVALID_COMPONENT", detail=str(error))]
        for result in results:
            status = result["status"]
            counts[status] += 1
            applicable += result.get("rule_id") is not None and status != Status.NA
            if status in (Status.FAIL, Status.REVIEW, Status.ERROR):
                issue = {"component_id": component_id, "status": status,
                         "reason_code": result["reason_code"]}
                for field in ("rule_id", "net_depth_mm", "threshold", "canonical_clause_id", "pdf_pages",
                              "printed_pages", "cross_standard_verification", "violations", "detail",
                              "linked_rule_ids", "pending_checks"):
                    if field in result:
                        issue[field] = result[field]
                issues.append(issue)
        detail.append({"component_id": component_id, "input": component,
                       "context": context, "results": results})
    return {
        "summary": {"applicable": applicable, **counts},
        "issues": issues,
        "pending_source_verification": list(pending.values()),
        "components": detail,
    }


def write_detail(path: Path, report: dict) -> None:
    temporary = None
    try:
        with NamedTemporaryFile(dir=path.parent, mode="w", encoding="utf-8", delete=False) as handle:
            temporary = Path(handle.name)
            json.dump(report, handle, ensure_ascii=False, indent=2, allow_nan=False)
            handle.write("\n")
        temporary.replace(path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=Path, required=True)
    parser.add_argument("--include-drafts", action="store_true")
    parser.add_argument("--rule", help="只检查指定规则，状态门禁仍然生效")
    parser.add_argument("--json", action="store_true")
    parser.add_argument("--detail-out", type=Path)
    args = parser.parse_args()
    try:
        payload = json.loads(args.input.read_text(encoding="utf-8-sig"))
        rules = load_rules(args.include_drafts)
        if args.rule:
            rule_id = args.rule.strip().upper()
            rules = [rule for rule in rules if rule["rule_id"] == rule_id]
        report = audit_drawing(payload, rules, load_source_catalog())
        if args.detail_out:
            if args.detail_out.resolve() == args.input.resolve():
                raise ValueError("--detail-out must differ from --input")
            write_detail(args.detail_out, report)
    except (OSError, ValueError, KeyError, TypeError) as error:
        result = verdict(Status.ERROR, "AUDIT_ERROR", detail=str(error))
        print(json.dumps(result, ensure_ascii=False) if args.json else f"ERROR {error}")
        return 2

    summary = report["summary"]
    if args.json:
        print(json.dumps({key: report[key] for key in ("summary", "issues", "pending_source_verification")},
                         ensure_ascii=False, separators=(",", ":")))
    else:
        print(f"适用 {summary['applicable']} | "
              + " | ".join(f"{status} {summary[status]}" for status in Status))
        for issue in report["issues"]:
            line = f"- {issue['component_id']} {issue.get('rule_id', '输入')} {issue['status']} {issue['reason_code']}"
            if "net_depth_mm" in issue:
                line += f" ({issue['net_depth_mm']}/{issue['threshold']} mm)"
            print(line)
        if report["pending_source_verification"]:
            print("待核通规 " + " / ".join(source["standard_code"] for source in report["pending_source_verification"]))
    return 2 if summary[Status.ERROR] else 0


if __name__ == "__main__":
    raise SystemExit(main())
