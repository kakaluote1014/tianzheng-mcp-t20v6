"""Match locally registered rules to project and component context."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

DATA_DIR = Path(__file__).resolve().parent.parent / "data"
DRAFT_STATUS = "draft_pending_agy_review"
CONTEXT_FIELDS = ("building", "project_type", "entrance", "component_type", "entrance_type")


def read_object(path: Path) -> dict:
    value = json.loads(path.read_text(encoding="utf-8-sig"))
    if not isinstance(value, dict):
        raise ValueError(f"{path}: expected a JSON object")
    return value


def load_source_catalog() -> dict:
    return read_object(DATA_DIR / "sources.json")


def load_rules(include_drafts: bool = False, *, rules_dir: Path | None = None) -> list[dict]:
    directory = rules_dir if rules_dir is not None else DATA_DIR / "rules"
    if not directory.is_dir():
        raise FileNotFoundError(f"Rule card directory not found: {directory}")
    allowed = {"approved", DRAFT_STATUS} if include_drafts else {"approved"}
    rules = {}
    for path in sorted(directory.glob("*.json")):
        rule = read_object(path)
        if rule.get("status") not in allowed:
            continue
        rule_id = rule.get("rule_id")
        if not isinstance(rule_id, str) or not rule_id or rule_id in rules:
            raise ValueError(f"{path}: missing, invalid, or duplicate rule_id")
        rules[rule_id] = rule
    return list(rules.values())


def rule_provenance(rule: dict) -> dict:
    provenance = {
        "rule_id": rule["rule_id"],
        "status": rule["status"],
        "canonical_clause_id": rule["canonical_clause_id"],
    }
    if "source" in rule:
        provenance["source"] = rule["source"]
        primary_source = rule["source"]
    else:
        sources = rule["sources"]
        primary_code = rule["canonical_clause_id"].split("@", 1)[0]
        primary_version = rule["canonical_clause_id"].split("@", 1)[1].split("#", 1)[0]
        primary_source = next((source for source in sources
                               if (source["doc_code"], source["version"]) == (primary_code, primary_version)), None)
        if primary_source is None:
            raise ValueError(f"{rule['rule_id']}: primary clause has no matching source")
        provenance["sources"] = sources
    provenance.update(pdf_pages=primary_source["pdf_pages"],
                      printed_pages=primary_source.get("printed_pages", primary_source.get("atlas_pages", [])))
    for key in ("canonical_clause_ids", "clause_card_ref", "clause_card_refs"):
        if key in rule:
            provenance[key] = rule[key]
    return provenance


def context_label(context: dict, field: str) -> str | None:
    value = context.get(field)
    if value is not None and not isinstance(value, str):
        raise ValueError(f"{field}: expected a string")
    return value or None


def context_flag(context: dict, field: str) -> bool | None:
    value = context.get(field)
    if value is not None and type(value) is not bool:
        raise ValueError(f"{field}: expected a boolean")
    return value


def is_class_ab_workshop(context: dict) -> bool:
    category = context_label(context, "building_category")
    hazard = context_label(context, "workshop_fire_hazard_class")
    return category in {"class_a_workshop", "class_b_workshop", "class_ab_workshop"} or (
        category in {"industrial", "workshop", "industrial_workshop", "civil"}
        and hazard in {"A", "B", "甲", "乙"}
    )


def door_requires_access_control_check(context: dict) -> bool:
    residential_exterior = (
        context_label(context, "building") in {"residential", "dormitory", "apartment"}
        and context_label(context, "door_role") == "exterior_door"
    )
    crowded_evacuation = (
        context_flag(context, "crowded_occupancy") is True
        and context_flag(context, "is_evacuation_door") is True
    )
    return residential_exterior or crowded_evacuation


def rule_scope(rule: dict, context: dict) -> dict:
    scope = rule["scope"]
    if not isinstance(scope, dict):
        raise ValueError("rule scope must be an object")
    rule_id = rule["rule_id"]
    if rule_id == "FIRE-DOOR-001":
        if door_requires_access_control_check(context) and context_flag(context, "access_controlled") is not False:
            return {"status": "applicable"}
        if is_class_ab_workshop(context):
            scope = {field: value for field, value in scope.items() if field != "building_category"}
    elif rule_id == "RES-SPACE-006":
        scope = {field: value for field, value in scope.items() if field != "window_context"}
        scope["is_open_drop_window"] = True
    elif rule_id in {"RES-SPACE-008", "RES-ENV-001", "FIRE-WALL-001", "CIV-WIN-001", "CIV-DOOR-001"}:
        # These entries describe the checks in the card, rather than input selectors.
        descriptive = {"check_aspects", "window_contexts", "door_checks"}
        scope = {field: value for field, value in scope.items() if field not in descriptive}
        if rule_id in {"FIRE-WALL-001", "CIV-WIN-001"}:
            scope["check_mode"] = (["firewall_openings", "vertical_spandrel"] if rule_id == "FIRE-WALL-001"
                                   else ["public_corridor_window", "open_drop_sill"])
    elif rule_id == "CIV-STAIR-002":
        scope = {"stair_type": scope["stair_type"], **scope}
    elif rule_id in {"CIV-STAIR-003", "CONST-STAIR-001", "DEPTH-SITE-001"}:
        # The evidence lists identify these checks even when the descriptive selector is omitted.
        optional = {"CIV-STAIR-003": "stair_location", "CONST-STAIR-001": "element_type",
                    "DEPTH-SITE-001": "drawing_type"}[rule_id]
        if context.get(optional) is None:
            scope = {field: value for field, value in scope.items() if field != optional}

    if (rule_id == "FIRE-ZONE-001" and context_label(context, "building_category") == "civil"
            and context_flag(context, "is_stadium_or_theater_auditorium") is True):
        return {"status": "N/A", "reason_code": "OUT_OF_SCOPE_STADIUM_OR_THEATER_AUDITORIUM"}
    if (rule_id == "CIV-ELEV-001" and context_label(context, "building_category") == "civil"
            and context_flag(context, "has_elevator") is False):
        return {"status": "N/A", "reason_code": "NO_ELEVATOR_PRESENT"}

    missing = []
    aliases = {
        "door_locations": "door_location", "transition_locations": "transition_location",
        "room_types": "room_type", "locations": "location", "targets": "target_type",
        "floor_roles": "floor_role",
        "building_classes": "building_class", "subtypes": "building_subtype", "shaft_types": "shaft_type",
        "check_modes": "check_mode", "elevator_types": "elevator_type", "element_types": "element_type",
        "lane_types": "lane_type", "building_types": "building_type", "detail_types": "detail_type",
        "coordination_stage": "coordination_phase", "audit_modes": "audit_mode", "facility_types": "facility_type",
    }
    reason_codes = {
        ("building", "residential"): "OUT_OF_SCOPE_NOT_RESIDENTIAL",
        ("entrance", "public"): "OUT_OF_SCOPE_NOT_PUBLIC_ENTRANCE",
        ("building_category", "civil"): "OUT_OF_SCOPE_NOT_CIVIL_BUILDING",
        ("stair_type", "public_stair"): "OUT_OF_SCOPE_NOT_PUBLIC_STAIR",
        ("stair_type", "civil_stair"): "OUT_OF_SCOPE_NOT_CIVIL_STAIR",
        ("is_evacuation_door", True): "OUT_OF_SCOPE_NOT_EVACUATION_DOOR",
        ("is_evacuation_exit_or_door", True): "NOT_EVACUATION_DOOR",
        ("is_accessible_entrance_or_door", True): "NOT_ACCESSIBLE_ROUTE_DOOR",
        ("is_accessible_toilet_or_stall", True): "NOT_ACCESSIBLE_TOILET",
        ("is_wheelchair_ramp", True): "NOT_WHEELCHAIR_RAMP",
        ("is_open_drop_window", True): "OUT_OF_SCOPE_NOT_OPEN_DROP_WINDOW",
        ("space_type", "public_corridor"): "OUT_OF_SCOPE_NOT_PUBLIC_CORRIDOR",
        ("design_stage", "construction_drawing"): "OUT_OF_SCOPE_DESIGN_STAGE",
        ("project_type", "new_build"): "OUT_OF_SCOPE_PROJECT_TYPE",
        ("drawing_type", "arch_section"): "OUT_OF_SCOPE_DRAWING_TYPE",
        ("deliverable_type", "arch_construction_drawing_set"): "OUT_OF_SCOPE_DELIVERABLE_TYPE",
        ("output_mode", "paper_plot_scaled"): "OUT_OF_SCOPE_OUTPUT_MODE",
        ("check_mode", "firewall_openings"): "OUT_OF_SCOPE_CHECK_MODE",
        ("check_mode", "public_corridor_window"): "OUT_OF_SCOPE_CHECK_MODE",
    }
    label_reasons = {field: f"OUT_OF_SCOPE_{alias.upper()}" for field, alias in aliases.items()}
    for field, expected in scope.items():
        label_field = aliases.get(field, field)
        if type(expected) is bool:
            options = [expected]
            actual = context_flag(context, field)
        else:
            options = [expected] if isinstance(expected, str) else expected
            if not isinstance(options, list) or not options or not all(isinstance(label, str) for label in options):
                raise ValueError(f"rule scope {field}: expected a label, list of labels, or boolean")
            actual = context_label(context, label_field)
            if field != label_field and actual is None:
                actual = context_label(context, field)
        if actual is None:
            missing.append(label_field)
        elif actual not in options:
            reason = reason_codes.get((field, options[0]), label_reasons.get(field, "OUT_OF_SCOPE"))
            if rule_id == "RES-ENTRANCE-002" and field in {"entrance", "door_role"}:
                reason = "OUT_OF_SCOPE_NOT_PUBLIC_EXTERIOR_DOOR"
            if field == "project_type" and actual == "existing_renovation":
                reason = "OUT_OF_SCOPE_EXISTING_RENOVATION"
            if rule_id == "FIRE-SHAFT-001" and actual == "elevator_shaft":
                reason = "OUT_OF_SCOPE_ELEVATOR_SHAFT"
            if rule_id == "DEPTH-SHEET-001" and actual == "single_detail_revision_sheet":
                reason = "OUT_OF_SCOPE_SINGLE_REVISION"
            if rule_id == "DRAFT-STD-001" and actual == "unscaled_sketch":
                reason = "OUT_OF_SCOPE_UNSCALED_SKETCH"
            if rule_id == "CIV-WIN-002" and actual in {"public_corridor_window", "open_drop_sill"}:
                reason = "DEFERRED_TO_CIV_WIN_001"
            if rule_id == "RES-BALC-001" and field == "balcony_present":
                reason = "NO_BALCONY_PRESENT"
            if rule_id == "CIV-RAMP-001" and actual == "vehicle_ramp":
                reason = "DEFERRED_TO_JGJ100_VEHICLE_RAMP"
            if (rule_id == "CONST-STAIR-001" and field == "building_category"
                    and context_label(context, "building_subtype") == "service_ladder"):
                reason = "OUT_OF_SCOPE_INDUSTRIAL_LADDER"
            if rule_id == "FIRE-LANE-001" and field == "requires_fire_lane":
                reason = "FIRE_LANE_NOT_REQUIRED"
            if rule_id in {"DEPTH-DETAIL-001", "AUDIT-ERR-001"} and field == "design_stage":
                reason = "OUT_OF_SCOPE_NON_CD_STAGE"
            if rule_id == "DEPTH-SITE-001" and actual == "preliminary_design":
                reason = "OUT_OF_SCOPE_PRELIMINARY_STAGE"
            if rule_id == "COORD-MECH-001" and actual == "first_phase":
                reason = "OUT_OF_SCOPE_FIRST_PHASE_COORD"
            return {
                "status": "N/A",
                "reason_code": reason,
                "field": label_field,
                "expected": expected,
                "actual": actual,
            }
    if missing:
        return {"status": "REVIEW", "reason_code": "MISSING_SCOPE_CONTEXT", "missing_fields": missing}
    if rule_id == "RES-ENTRANCE-003" and context_label(context, "entrance_type") in rule["exceptions"]:
        return {"status": "N/A", "reason_code": "EXCEPTION_LEVEL_SLOPE_ENTRANCE",
                "entrance_type": "level_slope_entrance"}
    if rule_id in {"DEPTH-PLAN-001", "DEPTH-PLAN-004"} and context_label(context, "floor_role") == "roof_plan":
        return {"status": "N/A", "reason_code": "OUT_OF_SCOPE_ROOF_PLAN"}
    if rule_id == "DEPTH-PLAN-003" and context_flag(context, "has_doors_or_windows") is False:
        return {"status": "N/A", "reason_code": "OUT_OF_SCOPE_NO_DOORS_OR_WINDOWS"}
    if (rule_id == "CIV-WIN-001" and context_label(context, "check_mode") == "open_drop_sill"
            and context_label(context, "building_subtype") == "residential"):
        return {"status": "N/A", "reason_code": "DEFERRED_TO_GB55038_RES_SPACE_006"}
    if (rule_id == "CIV-DOOR-002"
            and (context_label(context, "check_mode") or context_label(context, "check_modes")) == "toilet_door_min_clear_width_check"
            and context_label(context, "building_subtype") == "residential_in_unit"):
        return {"status": "N/A", "reason_code": "DEFERRED_TO_RES_DOOR_001"}
    if (rule_id == "CIV-STAIR-003"
            and context_label(context, "building_subtype") == "residential_public_stairwell_or_balcony"):
        return {"status": "N/A", "reason_code": "DEFERRED_TO_GB55038_RES_STAIR_002"}
    return {"status": "applicable"}


def pending_sources(rules: list[dict], catalog: dict, *, context: dict | None = None) -> list[dict]:
    context = context or {}
    requested = context.get("standard_codes", [])
    if not isinstance(requested, list) or not all(isinstance(code, str) for code in requested):
        raise ValueError("standard_codes: expected a list of standard codes")
    related = {code.strip().upper() for code in requested}
    if context.get("building") in ("office", "non_residential_civil_building"):
        related.add("GB 55031-2022")
    for rule in rules:
        verification = rule.get("cross_standard_verification", {})
        if verification.get("status") == "pending_source_verification":
            related.update(verification["missing_local_sources"])
    return [
        {key: source[key] for key in ("source_id", "standard_code", "standard_title", "impact_note")}
        for source in catalog["missing_sources"]
        if source["status"] == "missing_local_source" and source["standard_code"] in related
    ]


def match_rules(context: dict, rules: list[dict], catalog: dict) -> dict:
    matches = {"applicable": [], "not_applicable": []}
    relevant = []
    for rule in rules:
        scope = rule_scope(rule, context)
        entry = {**rule_provenance(rule), "scope": scope}
        if scope["status"] == "N/A":
            matches["not_applicable"].append(entry)
        else:
            matches["applicable"].append(entry)
        if scope["status"] == "applicable":
            relevant.append(rule)
    return {**matches, "pending_source_verification": pending_sources(relevant, catalog, context=context)}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=Path, help="项目或构件 JSON")
    for field in CONTEXT_FIELDS:
        flags = ["--" + field.replace("_", "-")]
        if "_" in field:
            flags.append("--" + field)
        parser.add_argument(*flags, dest=field)
    parser.add_argument("--standard", action="append", help="需核对的规范编号，可重复")
    parser.add_argument("--include-drafts", action="store_true")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()
    try:
        context = read_object(args.input) if args.input else {}
        for field in CONTEXT_FIELDS:
            if getattr(args, field) is not None:
                context[field] = getattr(args, field)
            context_label(context, field)
        if args.standard is not None:
            context["standard_codes"] = args.standard
        result = match_rules(context, load_rules(args.include_drafts), load_source_catalog())
    except (OSError, ValueError, KeyError, TypeError) as error:
        result = {"status": "ERROR", "reason": str(error)}
        print(json.dumps(result, ensure_ascii=False) if args.json else f"ERROR {error}")
        return 2

    if args.json:
        print(json.dumps(result, ensure_ascii=False, separators=(",", ":")))
    else:
        for key, label in (("applicable", "适用"), ("not_applicable", "不适用")):
            entries = result[key]
            print(f"{label} {len(entries)}")
            for entry in entries:
                reason = entry["scope"].get("reason_code")
                print(f"- {entry['rule_id']}" + (f" {reason}" if reason else ""))
        pending = result["pending_source_verification"]
        if pending:
            print("待核通规 " + " / ".join(source["standard_code"] for source in pending))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
