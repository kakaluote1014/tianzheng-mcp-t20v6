"""Evaluate a rule card against evidence from an offline drawing."""

from __future__ import annotations

import math
import operator
import re
from decimal import Decimal
from enum import StrEnum

if __package__:
    from .rule_match import (
        DRAFT_STATUS, context_flag, context_label, door_requires_access_control_check,
        is_class_ab_workshop, rule_provenance, rule_scope,
    )
else:
    from rule_match import (
        DRAFT_STATUS, context_flag, context_label, door_requires_access_control_check,
        is_class_ab_workshop, rule_provenance, rule_scope,
    )


class Status(StrEnum):
    PASS = "PASS"
    FAIL = "FAIL"
    REVIEW = "REVIEW"
    NA = "N/A"
    ERROR = "ERROR"


def verdict(status: Status, reason_code: str, **details) -> dict:
    return {"status": status, "reason_code": reason_code, **details}


def optional_geometry(context: dict, field: str) -> dict:
    value = context.get(field)
    if value is None:
        return {}
    if not isinstance(value, dict):
        raise ValueError(f"{field}: expected an object")
    return value


def decimal_value(value, field: str, *, unit: str) -> Decimal | None:
    if value is None:
        return None
    if type(value) not in (int, float) or (isinstance(value, float) and not math.isfinite(value)):
        raise ValueError(f"{field}: expected a finite number ({unit})")
    if value < 0:
        raise ValueError(f"{field}: expected a value >= 0 ({unit})")
    return Decimal(str(value))


def distance_mm(value, field: str) -> Decimal | None:
    return decimal_value(value, field, unit="mm")


def json_number(value: Decimal) -> int | float:
    return int(value) if value == value.to_integral_value() else float(value)


def distances(context: dict, *fields: str) -> tuple:
    return tuple(distance_mm(context.get(field), field) for field in fields)


def missing_evidence(reason: str, **fields) -> dict | None:
    missing = [field for field, value in fields.items() if value is None]
    return verdict(Status.REVIEW, reason, missing_fields=missing) if missing else None


class ThresholdEvaluator:
    comparisons = {">=": operator.ge, ">": operator.gt, "<=": operator.le,
                   "<": operator.lt, "==": operator.eq}

    def compare(self, rule: dict, value: Decimal, pass_reason: str, fail_reason: str, *,
                field: str, **details) -> dict:
        threshold = distance_mm(rule["threshold"], "threshold")
        if threshold is None:
            raise ValueError("threshold: required")
        return evaluate_checks(
            pass_reason, check(fail_reason, field, value, rule["operator"], threshold),
            threshold=rule["threshold"], operator=rule["operator"], **details,
        )


def check(reason: str, field: str, actual, op: str, target, *, clause: str | None = None) -> dict | None:
    if ThresholdEvaluator.comparisons[op](actual, target):
        return None
    result = {
        "reason_code": reason,
        "parameter": field,
        "actual": json_number(actual) if isinstance(actual, Decimal) else actual,
        "operator": op,
        "target": json_number(target) if isinstance(target, Decimal) else target,
    }
    if clause:
        result["canonical_clause_id"] = clause
    return result


def evaluate_checks(pass_reason: str, *checks: dict | None, **details) -> dict:
    violations = [entry for entry in checks if entry is not None]
    if violations:
        return verdict(Status.FAIL, violations[0]["reason_code"], violations=violations, **details)
    return verdict(Status.PASS, pass_reason, **details)


class ResidentialEntranceDepth(ThresholdEvaluator):
    swing_directions = {"outward", "inward"}

    def evaluate(self, rule: dict, context: dict) -> dict:
        if context_label(context, "entrance_type") != "stepped_platform":
            return verdict(Status.REVIEW, "MISSING_ENTRANCE_TYPE")
        door = optional_geometry(context, "door_swing_geometry")
        platform = optional_geometry(context, "platform_geometry")
        direction = context_label(door, "swing_direction")
        farthest_field = "farthest_point_from_wall_mm"
        if door.get(farthest_field) is None:
            farthest_field = "active_leaf_farthest_point_from_wall_mm"
        farthest = distance_mm(door.get(farthest_field), farthest_field)
        edge_identifiable = platform.get("edge_identifiable")
        if edge_identifiable is not None and type(edge_identifiable) is not bool:
            raise ValueError("edge_identifiable: expected a boolean")
        edge = distance_mm(platform.get("platform_edge_from_wall_mm"), "platform_edge_from_wall_mm")

        if direction not in self.swing_directions or farthest is None:
            return verdict(Status.REVIEW, "MISSING_DOOR_SWING_GEOMETRY")
        if edge_identifiable is not True:
            return verdict(Status.REVIEW, "MISSING_PLATFORM_GEOMETRY")

        measured = distance_mm(context.get("measured_net_depth_mm"), "measured_net_depth_mm")
        if edge is not None:
            net_depth = edge - farthest
            if measured is not None and net_depth != measured:
                return verdict(
                    Status.REVIEW, "NET_DEPTH_MEASUREMENT_MISMATCH",
                    geometry_net_depth_mm=json_number(net_depth),
                    measured_net_depth_mm=json_number(measured),
                )
            measurement_source = "platform_edge_minus_door_swing"
        elif measured is not None:
            net_depth = measured
            measurement_source = "measured_net_depth_mm"
        else:
            return verdict(Status.REVIEW, "MISSING_NET_DEPTH")
        result = self.compare(
            rule, net_depth, "NET_DEPTH_MEETS_THRESHOLD", "NET_DEPTH_BELOW_THRESHOLD",
            field="net_depth_mm", net_depth_mm=json_number(net_depth), measurement_source=measurement_source,
        )
        if result["status"] == Status.FAIL and edge is not None:
            result["violations"][0]["design_parameter"] = {
                "parameter": "platform_geometry.platform_edge_from_wall_mm",
                "operator": rule["operator"],
                "target": json_number(farthest + distance_mm(rule["threshold"], "threshold")),
            }
        return result


def residential_exterior_width(rule: dict, context: dict) -> dict:
    leaves = context.get("leaf_count")
    if leaves is not None and (type(leaves) is not int or leaves not in {1, 2}):
        raise ValueError("leaf_count: expected one or two leaves")
    total, leaf = distances(context, "total_clear_width_mm", "max_single_leaf_clear_width_mm")
    source = context_label(context, "clear_width_source_type")
    if source != "verified_clear_width" or total is None:
        return verdict(Status.REVIEW, "MISSING_VERIFIED_CLEAR_WIDTH")
    if leaves is None:
        return verdict(Status.REVIEW, "MISSING_LEAF_COUNT")
    if leaves == 2 and leaf is None:
        return verdict(Status.REVIEW, "MISSING_SINGLE_LEAF_CLEAR_WIDTH")
    if leaf is not None and leaf > total:
        raise ValueError("max_single_leaf_clear_width_mm exceeds total_clear_width_mm")
    limits = rule["thresholds"]
    total_limit = limits["total_clear_width_mm"]
    leaf_limit = limits["double_leaf_max_single_leaf_clear_width_mm"]
    return evaluate_checks(
        "EXTERIOR_DOOR_CLEAR_WIDTH_OK",
        check("TOTAL_CLEAR_WIDTH_BELOW_1100", "total_clear_width_mm", total,
              total_limit["operator"], total_limit["value"]),
        check("DOUBLE_LEAF_SINGLE_LEAF_BELOW_800", "max_single_leaf_clear_width_mm", leaf,
              leaf_limit["operator"], leaf_limit["value"]) if leaves == 2 else None,
    )


def residential_canopy_and_guardrail(rule: dict, context: dict) -> dict:
    limits = rule["thresholds"]
    canopy = context_flag(context, "canopy_present")
    width, projection, opening, swing, step, rail = distances(
        context, "canopy_width_mm", "canopy_projection_mm", "door_opening_width_mm",
        "door_swing_farthest_point_from_wall_mm", "step_total_height_mm", "guardrail_clear_height_mm",
    )
    risk = context_flag(context, "under_overhead_opening_fall_risk")
    protection = context_flag(context, "fall_protection_provided")
    open_side = context_flag(context, "has_open_drop_side")
    guardrail_required = (step is not None and step > limits["step_guardrail_trigger_height_gt_mm"]
                          and open_side is True)
    if canopy is not False:
        gap = missing_evidence(
            "MISSING_CANOPY_EVIDENCE", canopy_present=canopy, canopy_width_mm=width,
            canopy_projection_mm=projection, door_opening_width_mm=opening,
            door_swing_farthest_point_from_wall_mm=swing,
        )
        if gap:
            return gap
    if risk is None or (risk and protection is None):
        return verdict(Status.REVIEW, "MISSING_FALL_RISK_EVIDENCE" if risk is None else "MISSING_FALL_PROTECTION_EVIDENCE")
    if step is None or open_side is None:
        return verdict(Status.REVIEW, "MISSING_STEP_GEOMETRY")
    if guardrail_required and rail is None:
        return verdict(Status.REVIEW, "MISSING_GUARDRAIL_HEIGHT")

    guardrail_clause = "GB 55038-2025@2025#4.2.7(5)"
    canopy_checks = [
        check("MISSING_CANOPY", "canopy_present", canopy, "==", True),
    ]
    if canopy:
        # Combine both projection conditions so any recommended value satisfies both.
        minimum = limits["canopy_projection_min_mm"]
        if projection < minimum:
            relation, target = (">", swing) if swing >= minimum else (">=", minimum)
            projection_check = check("CANOPY_PROJECTION_BELOW_1000", "canopy_projection_mm",
                                     projection, relation, target)
        else:
            projection_check = check("CANOPY_PROJECTION_NOT_EXCEEDING_DOOR_SWING", "canopy_projection_mm",
                                     projection, ">", swing)
        canopy_checks.extend((
            check("CANOPY_WIDTH_BELOW_DOOR_OPENING", "canopy_width_mm", width, ">=", opening),
            projection_check,
        ))
    return evaluate_checks(
        "CANOPY_AND_STEP_PROTECTION_OK", *canopy_checks,
        check("MISSING_FALL_PROTECTION", "fall_protection_provided", protection, "==", True) if risk else None,
        check("STEP_GUARDRAIL_BELOW_1200", "guardrail_clear_height_mm", rail, ">=",
              limits["step_guardrail_min_clear_height_mm"], clause=guardrail_clause) if guardrail_required else None,
    )


def residential_door_width(rule: dict, context: dict) -> dict:
    location = context_label(context, "door_location") or context_label(context, "door_locations")
    project_type = context_label(context, "project_type")
    source = context_label(context, "clear_width_source_type")
    width, = distances(context, "clear_opening_width_mm")
    retrofit = context_flag(context, "accessibility_retrofit_provision")
    if source != "verified_clear_width" or width is None:
        return verdict(Status.REVIEW, "MISSING_VERIFIED_CLEAR_WIDTH")
    if location == "unit_entry_door" and project_type not in {"new_build", "existing_renovation"}:
        return verdict(Status.REVIEW, "MISSING_PROJECT_TYPE")
    key = f"unit_entry_door_{project_type}" if location == "unit_entry_door" else location
    limit = rule["thresholds_by_door_type"][key]
    needs_retrofit = limit.get("requires_accessibility_retrofit_provision", False)
    if needs_retrofit and retrofit is None:
        return verdict(Status.REVIEW, "MISSING_ACCESSIBILITY_RETROFIT_EVIDENCE")
    return evaluate_checks(
        "RES_DOOR_CLEAR_WIDTH_OK",
        check("CLEAR_WIDTH_BELOW_THRESHOLD", "clear_opening_width_mm", width,
              limit["operator"], limit["threshold_mm"]),
        check("MISSING_ACCESSIBILITY_RETROFIT_PROVISION", "accessibility_retrofit_provision", retrofit,
              "==", True) if needs_retrofit else None,
    )


def residential_floor_transition(rule: dict, context: dict) -> dict:
    location = context_label(context, "transition_location") or context_label(context, "transition_locations")
    difference, threshold_height = distances(context, "level_diff_mm", "threshold_height_mm")
    slope = context_flag(context, "slope_transition_provided")
    limit, op = rule["threshold"], rule["operator"]
    if location == "unit_entry_door":
        if threshold_height is None:
            return verdict(Status.REVIEW, "MISSING_THRESHOLD_HEIGHT")
        if difference is None:
            return verdict(Status.REVIEW, "MISSING_LEVEL_DIFF")
        return evaluate_checks(
            "THRESHOLD_AND_LEVEL_DIFF_OK",
            check("UNIT_ENTRY_THRESHOLD_EXCEEDS_15MM", "threshold_height_mm", threshold_height, op, limit),
            check("UNIT_ENTRY_LEVEL_DIFF_EXCEEDS_15MM", "level_diff_mm", difference, op, limit),
        )
    if difference is None:
        return verdict(Status.REVIEW, "MISSING_LEVEL_DIFF")
    if difference > 0 and slope is None:
        return verdict(Status.REVIEW, "MISSING_SLOPE_TRANSITION_EVIDENCE")
    return evaluate_checks(
        "WET_OR_BALCONY_LEVEL_DIFF_OK",
        check("WET_OR_BALCONY_LEVEL_DIFF_EXCEEDS_15MM", "level_diff_mm", difference, op, limit),
        check("MISSING_SLOPE_TRANSITION", "slope_transition_provided", slope, "==", True)
        if difference > 0 else None,
    )


def residential_flight_width(rule: dict, context: dict) -> dict:
    height, width = distances(context, "max_entry_floor_height_mm", "flight_clear_width_mm")
    enclosure = context_label(context, "enclosure_type")
    if height is None:
        return verdict(Status.REVIEW, "MISSING_MAX_ENTRY_FLOOR_HEIGHT")
    if width is None:
        return verdict(Status.REVIEW, "MISSING_FLIGHT_CLEAR_WIDTH")
    if height <= 15000 and enclosure not in {"one_side_railing", "both_sides_wall"}:
        return verdict(Status.REVIEW, "MISSING_ENCLOSURE_TYPE")
    if height > 15000:
        key = "height_gt_15000mm"
    elif enclosure == "one_side_railing":
        key = "height_le_15000mm_and_one_side_railing"
    else:
        key = "height_le_15000mm_and_both_sides_wall"
    limit = rule["thresholds_by_condition"][key]
    return evaluate_checks(
        "FLIGHT_CLEAR_WIDTH_OK",
        check(f"FLIGHT_CLEAR_WIDTH_BELOW_{limit['threshold_mm']}", "flight_clear_width_mm", width,
              limit["operator"], limit["threshold_mm"]),
    )


def residential_stair_safety(rule: dict, context: dict) -> dict:
    limits = rule["thresholds"]
    tread, riser, rail, horizontal_length, horizontal_height, spacing, well = distances(
        context, "tread_width_mm", "riser_height_mm", "handrail_height_mm", "horizontal_railing_length_mm",
        "horizontal_railing_height_mm", "vertical_bar_clear_spacing_mm", "stairwell_clear_width_mm",
    )
    uniform = context_flag(context, "uniform_within_flight")
    marks = context_flag(context, "first_last_step_marked")
    protection = context_flag(context, "stairwell_fall_and_climb_protection")
    gap = missing_evidence(
        "MISSING_STAIR_SECTION_AND_RAILING_EVIDENCE", tread_width_mm=tread, riser_height_mm=riser,
        uniform_within_flight=uniform, first_last_step_marked=marks, handrail_height_mm=rail,
        horizontal_railing_length_mm=horizontal_length, vertical_bar_clear_spacing_mm=spacing, stairwell_clear_width_mm=well,
    )
    if gap:
        return gap
    horizontal_required = horizontal_length > limits["horizontal_railing_trigger_length_gt_mm"]
    well_protection_required = well > limits["stairwell_trigger_clear_width_gt_mm"]
    if horizontal_required and horizontal_height is None:
        return verdict(Status.REVIEW, "MISSING_HORIZONTAL_RAILING_HEIGHT")
    if well_protection_required and protection is None:
        return verdict(Status.REVIEW, "MISSING_STAIRWELL_PROTECTION_EVIDENCE")
    railing_clause = "GB 55038-2025@2025#4.2.2(3)"
    return evaluate_checks(
        "STAIR_STEP_AND_SAFETY_OK",
        check("TREAD_WIDTH_BELOW_260", "tread_width_mm", tread, ">=", limits["tread_width_min_mm"]),
        check("RISER_HEIGHT_EXCEEDS_175", "riser_height_mm", riser, "<=", limits["riser_height_max_mm"]),
        check("NON_UNIFORM_STEPS", "uniform_within_flight", uniform, "==", True),
        check("MISSING_FIRST_LAST_STEP_MARKINGS", "first_last_step_marked", marks, "==", True),
        check("HANDRAIL_HEIGHT_BELOW_900", "handrail_height_mm", rail, ">=",
              limits["handrail_height_min_mm"], clause=railing_clause),
        check("VERTICAL_BAR_SPACING_EXCEEDS_110", "vertical_bar_clear_spacing_mm", spacing, "<=",
              limits["vertical_bar_clear_spacing_max_mm"], clause=railing_clause),
        check("HORIZONTAL_RAILING_HEIGHT_BELOW_1200", "horizontal_railing_height_mm", horizontal_height, ">=",
              limits["horizontal_railing_height_min_mm"], clause=railing_clause) if horizontal_required else None,
        check("MISSING_STAIRWELL_FALL_CLIMB_PROTECTION", "stairwell_fall_and_climb_protection", protection,
              "==", True, clause="GB 55038-2025@2025#4.2.2(4)") if well_protection_required else None,
    )


def civil_landing_and_headroom(rule: dict, context: dict) -> dict:
    limits = rule["thresholds"]
    layout = context_label(context, "stair_layout_type")
    flight_width, landing, landing_head, flight_head = distances(
        context, "flight_clear_width_mm", "landing_clear_width_mm", "landing_passage_headroom_mm", "flight_headroom_mm",
    )
    if layout not in {"turning", "straight_run"}:
        return verdict(Status.REVIEW, "MISSING_STAIR_LAYOUT_TYPE")
    if landing is None:
        return verdict(Status.REVIEW, "MISSING_LANDING_CLEAR_WIDTH")
    gap = missing_evidence("MISSING_HEADROOM_EVIDENCE", landing_passage_headroom_mm=landing_head, flight_headroom_mm=flight_head)
    if gap:
        return gap
    if layout == "turning":
        if flight_width is None:
            return verdict(Status.REVIEW, "MISSING_FLIGHT_CLEAR_WIDTH")
        minimum = limits["turning_landing_min_mm"]
        reason = "TURNING_LANDING_BELOW_FLIGHT_WIDTH" if flight_width >= minimum else "TURNING_LANDING_BELOW_1200"
        minimum = max(flight_width, minimum)
    else:
        reason = "STRAIGHT_LANDING_BELOW_900"
        minimum = limits["straight_landing_min_mm"]
    headroom_clause = "GB 50352-2019@2019#6.8.6"
    return evaluate_checks(
        "CIV_STAIR_LANDING_AND_HEADROOM_OK",
        check(reason, "landing_clear_width_mm", landing, ">=", minimum),
        check("LANDING_HEADROOM_BELOW_2000", "landing_passage_headroom_mm", landing_head, ">=",
              limits["landing_passage_headroom_min_mm"], clause=headroom_clause),
        check("FLIGHT_HEADROOM_BELOW_2200", "flight_headroom_mm", flight_head, ">=",
              limits["flight_headroom_min_mm"], clause=headroom_clause),
    )


def fire_evacuation_door(rule: dict, context: dict) -> dict:
    evacuation = context_flag(context, "is_evacuation_door")
    if evacuation is None:
        return verdict(Status.REVIEW, "MISSING_EVACUATION_DOOR_STATUS")
    access_scope = door_requires_access_control_check(context)
    access = context_flag(context, "access_controlled") if access_scope else False
    if access is None:
        return verdict(Status.REVIEW, "MISSING_ACCESS_CONTROL_STATUS")
    checks = []
    if access:
        tool_free = context_flag(context, "emergency_openable_from_inside_without_tools")
        signage = context_flag(context, "emergency_opening_signage_visible")
        gap = missing_evidence("MISSING_EMERGENCY_ACCESS_CONTROL_EVIDENCE",
                               emergency_openable_from_inside_without_tools=tool_free,
                               emergency_opening_signage_visible=signage)
        if gap:
            return gap
        clause = "18J811-1@2018#6.4.11(4)"
        checks.extend((
            check("EMERGENCY_OPENING_REQUIRES_TOOLS", "emergency_openable_from_inside_without_tools",
                  tool_free, "==", True, clause=clause),
            check("MISSING_EMERGENCY_OPENING_SIGNAGE", "emergency_opening_signage_visible",
                  signage, "==", True, clause=clause),
        ))
    pass_reason = "EVAC_DOOR_COMPLIANT"
    if evacuation:
        door_type = context_label(context, "door_type")
        swing = context_flag(context, "swing_direction_matches_evacuation")
        into_path = context_flag(context, "opens_into_stair_or_evac_corridor")
        if door_type is None:
            return verdict(Status.REVIEW, "MISSING_EVAC_DOOR_TYPE")
        if swing is None:
            return verdict(Status.REVIEW, "MISSING_EVAC_SWING_DIRECTION")
        if into_path is None:
            return verdict(Status.REVIEW, "MISSING_EVAC_PATH_CONTEXT")
        if context.get("room_occupant_count") is not None and type(context["room_occupant_count"]) is not int:
            raise ValueError("room_occupant_count: expected an integer")
        occupants, average = distances(context, "room_occupant_count", "avg_occupants_per_door")
        remaining, required = distances(context, "remaining_effective_width_mm_when_fully_open",
                                         "required_effective_width_mm")
        if into_path and (remaining is None or required is None):
            return verdict(Status.REVIEW, "MISSING_LANDING_CLEARANCE_EVIDENCE")
        exception = False
        if not swing and not is_class_ab_workshop(context):
            if occupants is None or average is None:
                return verdict(Status.REVIEW, "MISSING_SMALL_ROOM_EVIDENCE")
            exception = occupants <= 60 and average <= 30
        if exception:
            pass_reason = "SMALL_ROOM_SWING_EXCEPTION_OK"
        checks.extend((
            check("PROHIBITED_EVAC_DOOR_TYPE", "door_type", door_type, "==", rule["measurement"]["allowed_door_type"]),
            check("SWING_DIRECTION_NOT_TOWARD_EVACUATION", "swing_direction_matches_evacuation",
                  swing, "==", True) if not exception else None,
            check("REDUCES_STAIR_LANDING_OR_CORRIDOR_WIDTH", "remaining_effective_width_mm_when_fully_open",
                  remaining, ">=", required, clause="18J811-1@2018#6.4.11(3)") if into_path else None,
        ))
    return evaluate_checks(pass_reason, *checks)


def count_value(context: dict, field: str, *, minimum: int = 0) -> int | None:
    value = context.get(field)
    if value is not None and (type(value) is not int or value < minimum):
        raise ValueError(f"{field}: expected an integer >= {minimum}")
    return value


def area_ratio(context: dict, field: str) -> Decimal | None:
    ratio = decimal_value(context.get(field), field, unit="ratio")
    if ratio is not None and ratio > 1:
        raise ValueError(f"{field}: expected a ratio between 0 and 1")
    return ratio


def residential_story_height(rule: dict, context: dict) -> dict:
    height, = distances(context, "story_height_mm")
    if height is None:
        return verdict(Status.REVIEW, "MISSING_STORY_HEIGHT")
    return ThresholdEvaluator().compare(rule, height, "STORY_HEIGHT_MEETS_3000", "STORY_HEIGHT_BELOW_3000",
                                        field="story_height_mm")


def residential_room_clear_height(rule: dict, context: dict) -> dict:
    room = context_label(context, "room_type") or context_label(context, "room_types")
    limits = rule["thresholds"]
    clause = "GB 55038-2025@2025#4.1.2"
    height, = distances(context, "clear_height_mm")
    if room in {"kitchen", "bathroom"}:
        if height is None:
            return verdict(Status.REVIEW, "MISSING_KITCHEN_BATHROOM_CLEAR_HEIGHT")
        return evaluate_checks("KITCHEN_BATHROOM_CLEAR_HEIGHT_OK",
                               check("KITCHEN_BATHROOM_CLEAR_HEIGHT_BELOW_2200", "clear_height_mm", height,
                                     ">=", limits["kitchen_bathroom_min_mm"], clause=clause + "(4)"))
    pitched = context_flag(context, "is_pitched_roof_space")
    if pitched is None:
        return verdict(Status.REVIEW, "MISSING_PITCHED_ROOF_STATUS")
    if pitched:
        ratio = area_ratio(context, "ge_2200_area_ratio")
        if ratio is None:
            return verdict(Status.REVIEW, "MISSING_PITCHED_ROOF_AREA_RATIO")
        return evaluate_checks("PITCHED_ROOF_CLEAR_HEIGHT_OK",
                               check("PITCHED_ROOF_AREA_RATIO_BELOW_HALF", "ge_2200_area_ratio", ratio,
                                     ">=", limits["pitched_roof_ge_2200_area_ratio_min"], clause=clause + "(3)"))
    local_height, = distances(context, "local_min_clear_height_mm")
    below = area_ratio(context, "below_2600_area_ratio")
    gap = missing_evidence("MISSING_LOCAL_CLEAR_HEIGHT_EVIDENCE", clear_height_mm=height,
                           local_min_clear_height_mm=local_height, below_2600_area_ratio=below)
    if gap:
        return gap
    # The source sets an exact one third. The card stores a rounded decimal approximation.
    one_third = Decimal(1) / 3
    return evaluate_checks(
        "BEDROOM_LIVING_CLEAR_HEIGHT_OK",
        check("BEDROOM_LIVING_CLEAR_HEIGHT_BELOW_2600", "clear_height_mm", height,
              ">=", limits["bedroom_living_main_min_mm"]),
        check("LOCAL_CLEAR_HEIGHT_BELOW_2200", "local_min_clear_height_mm", local_height,
              ">=", limits["bedroom_living_local_min_mm"]),
        check("BELOW_2600_AREA_RATIO_EXCEEDS_ONE_THIRD", "below_2600_area_ratio", below, "<=", one_third),
    )


def residential_public_corridor(rule: dict, context: dict) -> dict:
    corridor = context_label(context, "corridor_type")
    width, height = distances(context, "corridor_clear_width_mm", "corridor_clear_height_mm")
    if corridor not in {"interior_corridor", "open_exterior_corridor", "enclosed_exterior_corridor"}:
        return verdict(Status.REVIEW, "MISSING_CORRIDOR_TYPE")
    if width is None:
        return verdict(Status.REVIEW, "MISSING_CORRIDOR_CLEAR_WIDTH")
    if height is None:
        return verdict(Status.REVIEW, "MISSING_CORRIDOR_CLEAR_HEIGHT")
    enclosed = corridor == "enclosed_exterior_corridor"
    window = context_flag(context, "operable_window_provided")
    if enclosed and window is None:
        return verdict(Status.REVIEW, "MISSING_OPERABLE_WINDOW_EVIDENCE")
    limits = rule["thresholds"]
    return evaluate_checks(
        "PUBLIC_CORRIDOR_OK",
        check("CORRIDOR_CLEAR_WIDTH_BELOW_1200", "corridor_clear_width_mm", width, ">=", limits["clear_width_min_mm"]),
        check("CORRIDOR_CLEAR_HEIGHT_BELOW_2200", "corridor_clear_height_mm", height, ">=", limits["clear_height_min_mm"]),
        check("ENCLOSED_EXTERIOR_CORRIDOR_NO_OPERABLE_WINDOW", "operable_window_provided",
              window, "==", True, clause="GB 55038-2025@2025#4.2.1(2)") if enclosed else None,
    )


def residential_elevators(rule: dict, context: dict) -> dict:
    floor = count_value(context, "max_entry_floor", minimum=1)
    count = count_value(context, "elevator_count_per_unit")
    height, = distances(context, "max_entry_floor_height_mm")
    gap = missing_evidence("MISSING_ELEVATOR_COUNT_EVIDENCE", max_entry_floor=floor,
                           max_entry_floor_height_mm=height, elevator_count_per_unit=count)
    if gap:
        return gap
    base = "GB 55038-2025@2025#4.2.4"
    minimum = 2 if floor >= 12 or height > 33000 else int(floor >= 4 or height > 9000)
    count_check = check(f"ELEVATOR_COUNT_BELOW_MIN_{minimum}", "elevator_count_per_unit", count, ">=", minimum,
                        clause=f"{base}({minimum})")
    if count == 0:
        return evaluate_checks("ELEVATOR_NOT_REQUIRED_AND_NONE_PROVIDED", count_check)

    car = context.get("compliant_car")
    if car is None:
        return verdict(Status.REVIEW, "MISSING_CAR_DIMENSIONS_EVIDENCE")
    if not isinstance(car, dict) or not car:
        raise ValueError("compliant_car: expected a non-empty object")
    car_type = context_label(car, "car_type")
    door, button = distances(car, "door_clear_width_mm", "emergency_button_center_height_mm")
    dimensions = {
        "wide": ("long_side_mm", 1600, "short_side_mm", 1500),
        "deep": ("width_mm", 1100, "depth_mm", 2100),
    }
    if car_type not in dimensions:
        return verdict(Status.REVIEW, "MISSING_CAR_TYPE")
    field_a, min_a, field_b, min_b = dimensions[car_type]
    length_a, length_b = distances(car, field_a, field_b)
    gap = missing_evidence("MISSING_CAR_DIMENSIONS_EVIDENCE", door_clear_width_mm=door,
                           emergency_button_center_height_mm=button, **{field_a: length_a, field_b: length_b})
    if gap:
        return gap
    reason = "STRETCHER_CAR_DIMENSIONS_FAIL"
    return evaluate_checks(
        "ELEVATOR_COUNT_AND_CAR_OK", count_check,
        check(reason, "compliant_car.door_clear_width_mm", door, ">=", 900, clause=base + "(3)"),
        check(reason, "compliant_car." + field_a, length_a, ">=", min_a, clause=base + "(3)"),
        check(reason, "compliant_car." + field_b, length_b, ">=", min_b, clause=base + "(3)"),
        check("ELEVATOR_EMERGENCY_BUTTON_BELOW_850", "compliant_car.emergency_button_center_height_mm",
              button, ">=", 850, clause=base + "(4)"),
        check("ELEVATOR_EMERGENCY_BUTTON_ABOVE_1100", "compliant_car.emergency_button_center_height_mm",
              button, "<=", 1100, clause=base + "(4)"),
    )


def residential_open_edge_railing(rule: dict, context: dict) -> dict:
    location = context_label(context, "location") or context_label(context, "locations")
    height, spacing = distances(context, "railing_clear_height_mm", "vertical_bar_clear_spacing_mm")
    climb = context_flag(context, "anti_climb_measures_provided")
    bars = context_flag(context, "has_vertical_bars")
    objects = context_flag(context, "anti_fall_object_measures_provided")
    gap = missing_evidence("MISSING_RAILING_DETAIL_EVIDENCE", railing_clear_height_mm=height,
                           anti_climb_measures_provided=climb, has_vertical_bars=bars)
    if gap:
        return gap
    if bars and spacing is None:
        return verdict(Status.REVIEW, "MISSING_VERTICAL_BAR_SPACING")
    public = location != "balcony"
    if public and objects is None:
        return verdict(Status.REVIEW, "MISSING_OBJECT_FALL_PROTECTION_EVIDENCE")
    limits = rule["thresholds"]
    railing_clause = "GB 55038-2025@2025#4.2.8(1)" if public else rule["canonical_clause_id"]
    protection_clause = "GB 55038-2025@2025#4.2.8(2)" if public else railing_clause
    return evaluate_checks(
        "RAILING_COMPLIANT",
        check("RAILING_HEIGHT_BELOW_1200", "railing_clear_height_mm", height,
              ">=", limits["railing_clear_height_min_mm"], clause=railing_clause),
        check("MISSING_ANTI_CLIMB_MEASURES", "anti_climb_measures_provided", climb, "==", True, clause=protection_clause),
        check("VERTICAL_BAR_SPACING_EXCEEDS_110", "vertical_bar_clear_spacing_mm", spacing,
              "<=", limits["vertical_bar_clear_spacing_max_mm"], clause=protection_clause) if bars else None,
        check("MISSING_OBJECT_FALL_PROTECTION", "anti_fall_object_measures_provided", objects,
              "==", True, clause=protection_clause) if public else None,
    )


def residential_window_guard(rule: dict, context: dict) -> dict:
    kind = context_label(context, "window_type")
    sill, rail = distances(context, "sill_height_mm", "guard_height_from_datum_mm")
    if kind not in {"standard_window", "bay_window"} or sill is None:
        return verdict(Status.REVIEW, "MISSING_WINDOW_SILL_EVIDENCE")
    limits = rule["thresholds"]
    bay = kind == "bay_window"
    present = context_flag(context, "guard_present")
    datum = context_flag(context, "guard_datum_valid")
    flush = context_flag(context, "guard_flush_to_exterior_window")
    if not bay and sill >= limits["standard_window_sill_trigger_lt_mm"]:
        return verdict(Status.PASS, "STANDARD_WINDOW_SILL_GE_900")
    reason = "BAY_WINDOW_NO_GUARD" if bay else "STANDARD_LOW_SILL_NO_GUARD"
    if present is False:
        return evaluate_checks("WINDOW_GUARD_OK", check(reason, "guard_present", present, "==", True))
    evidence = {"guard_present": present, "guard_datum_valid": datum, "guard_height_from_datum_mm": rail}
    if bay:
        evidence["guard_flush_to_exterior_window"] = flush
    gap = missing_evidence("MISSING_WINDOW_GUARD_EVIDENCE", **evidence)
    if gap:
        return gap
    if not bay:
        return evaluate_checks(
            "STANDARD_LOW_SILL_GUARD_OK",
            check("INVALID_WINDOW_GUARD_DATUM", "guard_datum_valid", datum, "==", True),
            check("STANDARD_WINDOW_GUARD_BELOW_900", "guard_height_from_datum_mm", rail,
                  ">=", limits["standard_window_guard_min_mm"]),
        )
    limit = ("bay_window_guard_min_when_sill_le_450_mm" if sill <= limits["bay_window_sill_split_mm"]
             else "bay_window_guard_min_when_sill_gt_450_mm")
    return evaluate_checks(
        "BAY_WINDOW_GUARD_OK",
        check("INVALID_WINDOW_GUARD_DATUM", "guard_datum_valid", datum, "==", True),
        check("BAY_WINDOW_GUARD_NOT_FLUSH_TO_EXTERIOR", "guard_flush_to_exterior_window", flush, "==", True),
        check("BAY_WINDOW_GUARD_HEIGHT_BELOW_MINIMUM", "guard_height_from_datum_mm", rail, ">=", limits[limit]),
    )


def residential_ventilation(rule: dict, context: dict) -> dict:
    target = context_label(context, "target_type") or context_label(context, "targets")
    whole = target == "whole_dwelling_unit"
    kitchen = target == "kitchen"
    source = context_label(context, "vent_opening_source_type")
    field = "floor_area_m2" if whole and context.get("room_floor_area_m2") is None else "room_floor_area_m2"
    floor = decimal_value(context.get(field), field, unit="m²")
    vent = decimal_value(context.get("vent_opening_area_m2"), "vent_opening_area_m2", unit="m²")
    balcony = context_flag(context, "has_exterior_balcony") if not whole else False
    vent_field = "vent_opening_area_m2"
    if balcony and context.get("room_to_balcony_vent_opening_area_m2") is not None:
        vent_field = "room_to_balcony_vent_opening_area_m2"
        room_vent = decimal_value(context[vent_field], vent_field, unit="m²")
        if vent is not None and vent != room_vent:
            return verdict(Status.REVIEW, "VENT_OPENING_MEASUREMENT_MISMATCH")
        vent = room_vent
    if source != "operable_vent_area" or vent is None:
        return verdict(Status.REVIEW, "MISSING_OPERABLE_VENT_AREA")
    if floor is None:
        return verdict(Status.REVIEW, "MISSING_FLOOR_AREA")
    if floor == 0:
        raise ValueError(f"{field}: expected a positive area")
    if balcony is None:
        return verdict(Status.REVIEW, "MISSING_EXTERIOR_BALCONY_STATUS")

    proportion = Decimal("0.10" if kitchen else "0.05")
    minimum = Decimal("0.60") if kitchen else Decimal(0)
    reason = "VENT_AREA_BELOW_5_PERCENT"
    if kitchen:
        reason = "KITCHEN_VENT_BELOW_0_60_M2" if vent < minimum else "KITCHEN_VENT_BELOW_10_PERCENT"
    base = rule["canonical_clause_id"]
    clause = base if whole else f"{base}({2 if kitchen else 1})"
    direct_check = check(reason, vent_field, vent, ">=", max(proportion * floor, minimum), clause=clause)
    if not balcony:
        return evaluate_checks("VENTILATION_OPENING_AREA_OK", direct_check)
    balcony_area = decimal_value(context.get("balcony_floor_area_m2"), "balcony_floor_area_m2", unit="m²")
    balcony_vent = decimal_value(context.get("balcony_vent_opening_area_m2"), "balcony_vent_opening_area_m2", unit="m²")
    gap = missing_evidence("MISSING_BALCONY_VENT_EVIDENCE", balcony_floor_area_m2=balcony_area,
                           balcony_vent_opening_area_m2=balcony_vent)
    if gap:
        return gap
    if balcony_area == 0:
        raise ValueError("balcony_floor_area_m2: expected a positive area")
    reason = "KITCHEN_BALCONY_VENT_BELOW_MINIMUM" if kitchen else "BALCONY_MERGED_VENT_AREA_BELOW_5_PERCENT"
    return evaluate_checks(
        "VENTILATION_OPENING_AREA_OK", direct_check,
        check(reason, "balcony_vent_opening_area_m2", balcony_vent,
              ">=", max(proportion * (floor + balcony_area), minimum), clause=clause),
    )


def residential_slab_and_acoustics(rule: dict, context: dict) -> dict:
    project = context_label(context, "project_type")
    slab = context_label(context, "slab_type")
    thickness, = distances(context, "rc_solid_slab_thickness_mm")
    role = context_label(context, "party_element_room_role")
    airborne = decimal_value(context.get("airborne_dn_tw_plus_c_db"), "airborne_dn_tw_plus_c_db", unit="dB")
    impact_required = context_flag(context, "check_impact_sound")
    impact = decimal_value(context.get("impact_sound_pressure_level_db"), "impact_sound_pressure_level_db", unit="dB")
    if project not in {"new_build", "existing_renovation"} or slab is None:
        return verdict(Status.REVIEW, "MISSING_SLAB_CONTEXT")
    thickness_required = project == "new_build" and slab == "rc_solid_slab"
    if thickness_required and thickness is None:
        return verdict(Status.REVIEW, "MISSING_RC_SOLID_SLAB_THICKNESS")
    if role not in {"bedroom_party", "other_party"} or airborne is None or impact_required is None:
        return verdict(Status.REVIEW, "MISSING_ACOUSTIC_PERFORMANCE_EVIDENCE")
    if impact_required and impact is None:
        return verdict(Status.REVIEW, "MISSING_ACOUSTIC_PERFORMANCE_EVIDENCE")
    limits = rule["thresholds"]
    bedroom = role == "bedroom_party"
    airborne_limit = limits["bedroom_party_dn_tw_plus_c_min_db" if bedroom else "other_party_dn_tw_plus_c_min_db"]
    airborne_reason = "BEDROOM_PARTY_AIRBORNE_BELOW_50DB" if bedroom else "OTHER_PARTY_AIRBORNE_BELOW_48DB"
    return evaluate_checks(
        "SLAB_AND_ACOUSTICS_OK",
        check("RC_SOLID_SLAB_THICKNESS_BELOW_100", "rc_solid_slab_thickness_mm", thickness,
              ">=", limits["rc_solid_slab_thickness_min_mm"]) if thickness_required else None,
        check(airborne_reason, "airborne_dn_tw_plus_c_db", airborne, ">=", airborne_limit,
              clause="GB 55038-2025@2025#6.1.2(1)"),
        check("IMPACT_SOUND_EXCEEDS_65DB", "impact_sound_pressure_level_db", impact,
              "<=", limits["bedroom_living_impact_sound_max_db"],
              clause="GB 55038-2025@2025#6.1.2(2)") if impact_required else None,
    )


def plan_dimension_chains(rule: dict, context: dict) -> dict:
    role = context_label(context, "floor_role")
    upper = role in {"upper_or_typical_floor", "typical_shared_floor", "upper_floor"}
    if not upper and role not in {"ground_floor", "basement"}:
        return verdict(Status.REVIEW, "MISSING_FLOOR_ROLE")
    required = {
        "has_axis_grid_and_numbers": "MISSING_AXIS_NUMBERS",
        "has_outer_total_dim": "MISSING_OUTER_TOTAL_DIM",
        "has_middle_axis_dim": "MISSING_MIDDLE_AXIS_DIM",
        "dim_chain_order_valid": "INVALID_THREE_LINE_DIM_ORDER",
        "dim_chain_closed": "DIM_CHAIN_NOT_CLOSED",
    }
    flags = {field: context_flag(context, field) for field in required}
    detail = context_flag(context, "has_inner_opening_detail_dim")
    note = context_flag(context, "detail_dim_omission_note")
    gap = missing_evidence("MISSING_DIM_CHAIN_EVIDENCE", has_inner_opening_detail_dim=detail,
                           **{field: value for field, value in flags.items() if field != "dim_chain_closed"})
    if gap:
        return gap
    if flags["dim_chain_closed"] is None:
        return verdict(Status.REVIEW, "MISSING_DIM_CHAIN_CLOSURE_CHECK")
    if upper and not detail and note is None:
        return verdict(Status.REVIEW, "MISSING_DETAIL_DIM_OMISSION_NOTE_EVIDENCE")

    checks = [
        check(reason, field, flags[field], "==", True,
              clause="09J801@2009#4.3.4(1)" if field == "has_axis_grid_and_numbers" else None)
        for field, reason in required.items()
    ]
    pass_reason = "THREE_LINE_DIMS_AND_AXES_OK"
    if upper and not detail:
        pass_reason = "UPPER_FLOOR_OMISSION_WITH_NOTE_OK"
        checks.append(check("MISSING_DETAIL_DIM_OMISSION_NOTE", "detail_dim_omission_note", note, "==", True,
                            clause="09J801@2009#4.3.4(20)"))
    elif not upper:
        reason = "GROUND_FLOOR_MISSING_DETAIL_DIM_CHAIN" if role == "ground_floor" else "BASEMENT_MISSING_DETAIL_DIM_CHAIN"
        checks.append(check(reason, "has_inner_opening_detail_dim", detail, "==", True))
    return evaluate_checks(pass_reason, *checks)


def plan_floor_checklist(rule: dict, context: dict) -> dict:
    role = context_label(context, "floor_role") or context_label(context, "floor_roles")
    base = "09J801@2009#"
    if role == "ground_floor":
        # key, expected flag, reason, clause
        requirements = (
            ("has_ground_000_elevation", True, "GROUND_FLOOR_MISSING_000_ELEVATION", "4.1.3(2)"),
            ("has_exterior_elevations", True, "GROUND_FLOOR_MISSING_EXTERIOR_ELEVATIONS", "4.1.3(2)"),
            ("has_section_cut_symbols", True, "GROUND_FLOOR_MISSING_SECTION_OR_NORTH_ARROW", "4.1.3(3)"),
            ("has_north_arrow", True, "GROUND_FLOOR_MISSING_SECTION_OR_NORTH_ARROW", "4.1.3(4)"),
            ("has_ground_exterior_elements", True, "GROUND_FLOOR_MISSING_EXTERIOR_ELEMENTS", "4.1.3(1)"),
        )
        missing_reason, pass_reason = "MISSING_GROUND_FLOOR_CHECK_EVIDENCE", "GROUND_FLOOR_DEPTH_OK"
    else:
        requirements = (
            ("has_floor_range_in_title", True, "TYPICAL_FLOOR_MISSING_RANGE_IN_TITLE", "4.1.4(2)"),
            ("has_stacked_multi_floor_elevations", True, "TYPICAL_FLOOR_MISSING_STACKED_ELEVATIONS", "4.1.4(2)"),
            ("retains_window_door_marks", True, "TYPICAL_FLOOR_MISSING_DOOR_WINDOW_MARKS", "4.1.4(3)"),
            ("copied_ground_section_cut", False, "TYPICAL_FLOOR_HAS_COPIED_GROUND_ELEMENTS", "4.1.4(3)"),
            ("copied_ground_apron_or_steps", False, "TYPICAL_FLOOR_HAS_COPIED_GROUND_ELEMENTS", "4.1.4(3)"),
        )
        missing_reason, pass_reason = "MISSING_TYPICAL_FLOOR_CHECK_EVIDENCE", "TYPICAL_FLOOR_DEPTH_OK"
    evidence = {field: context_flag(context, field) for field, _, _, _ in requirements}
    gap = missing_evidence(missing_reason, **evidence)
    if gap:
        return gap
    return evaluate_checks(pass_reason, *(
        check(reason, field, evidence[field], "==", expected, clause=base + clause)
        for field, expected, reason, clause in requirements
    ))


def plan_opening_schedule(rule: dict, context: dict) -> dict:
    openings = context_flag(context, "has_doors_or_windows")
    if openings is None:
        return verdict(Status.REVIEW, "MISSING_DOORS_OR_WINDOWS_STATUS")
    requirements = (
        ("plan_all_openings_numbered", "MISSING_PLAN_OPENING_NUMBERS", "4.3.4(1)"),
        ("plan_door_swing_shown", "MISSING_PLAN_DOOR_SWING", "4.3.4(1)"),
        ("schedule_present", "MISSING_DOOR_WINDOW_SCHEDULE", "4.4.7"),
        ("schedule_has_required_columns", "MISSING_DOOR_WINDOW_SCHEDULE_COLUMNS", "4.4.7"),
        ("plan_schedule_codes_consistent", "PLAN_SCHEDULE_CODE_MISMATCH", "4.4.7(2)"),
    )
    flags = {field: context_flag(context, field) for field, _, _ in requirements}
    elevation = context_flag(context, "elevation_present")
    line_convention = context_flag(context, "elevation_view_convention_valid")
    gap = missing_evidence("MISSING_SCHEDULE_EVIDENCE", **flags)
    if gap:
        return gap
    if elevation is None or (elevation and line_convention is None):
        return verdict(Status.REVIEW, "MISSING_ELEVATION_CONVENTION_EVIDENCE")
    checks = [check(reason, field, flags[field], "==", True, clause=f"09J801@2009#{clause}")
              for field, reason, clause in requirements]
    if elevation:
        checks.append(check("INVALID_ELEVATION_OPENING_LINE_CONVENTION", "elevation_view_convention_valid",
                            line_convention, "==", True, clause="09J801@2009#4.4.7(1)"))
    return evaluate_checks("DOOR_WINDOW_PLAN_AND_SCHEDULE_OK", *checks)


def plan_annotation_and_fire_compartments(rule: dict, context: dict) -> dict:
    building = context_label(context, "building_type")
    role = context_label(context, "floor_role")
    count = count_value(context, "fire_compartment_count", minimum=1)
    room_names = context_flag(context, "has_room_names_or_codes")
    title = context_flag(context, "has_drawing_title_and_scale")
    room_areas = context_flag(context, "has_residential_room_and_balcony_areas")
    separate = context_flag(context, "fire_compartment_separate_sheet")
    boundary = context_flag(context, "has_fire_zone_dash_dot_boundary_and_area")
    if count is None:
        return verdict(Status.REVIEW, "MISSING_FIRE_COMPARTMENT_COUNT")
    gap = missing_evidence("MISSING_PLAN_LABEL_EVIDENCE", building_type=building, floor_role=role,
                           has_room_names_or_codes=room_names, has_drawing_title_and_scale=title)
    if gap:
        return gap
    if building == "residential" and room_areas is None:
        return verdict(Status.REVIEW, "MISSING_RESIDENTIAL_AREA_EVIDENCE")
    if count > 1 and separate is None:
        return verdict(Status.REVIEW, "MISSING_FIRE_ZONE_SHEET_STATUS")
    if count > 1 and not separate and boundary is None:
        return verdict(Status.REVIEW, "MISSING_FIRE_ZONE_BOUNDARY_EVIDENCE")
    base = "09J801@2009#4.3.4"
    return evaluate_checks(
        "SEPARATE_FIRE_ZONE_SHEET_OK" if count > 1 and separate else "PLAN_LABELS_AREAS_AND_TITLE_OK",
        check("MISSING_ROOM_NAMES_OR_CODES", "has_room_names_or_codes", room_names, "==", True, clause=base + "(1)"),
        check("MISSING_DRAWING_TITLE_OR_SCALE", "has_drawing_title_and_scale", title, "==", True, clause=base + "(19)"),
        check("MISSING_RESIDENTIAL_ROOM_AND_BALCONY_AREAS", "has_residential_room_and_balcony_areas",
              room_areas, "==", True, clause=base + "(15)") if building == "residential" else None,
        check("MISSING_MULTI_FIRE_ZONE_BOUNDARY", "has_fire_zone_dash_dot_boundary_and_area",
              boundary, "==", True, clause=base + "(14)") if count > 1 and not separate else None,
    )


def grade_family(grade: str | None) -> str | None:
    return "grade_1_2" if grade in {"grade_1", "grade_2"} else grade


def positive_area(context: dict, field: str) -> Decimal | None:
    area = decimal_value(context.get(field), field, unit="m²")
    if area == 0:
        raise ValueError(f"{field}: expected a positive area")
    return area


def civil_fire_compartment_area(rule: dict, context: dict) -> dict:
    building_class = context_label(context, "building_class") or context_label(context, "building_classes")
    grade = context_label(context, "fire_resistance_grade")
    sprinkler = context_flag(context, "has_full_auto_suppression")
    equipment = context_flag(context, "is_underground_equipment_room")
    podium = context_flag(context, "is_podium")
    separated = context_flag(context, "podium_separated_by_firewall")
    area = positive_area(context, "fire_compartment_area_m2")
    if sprinkler is None:
        return verdict(Status.REVIEW, "MISSING_AUTO_SUPPRESSION_STATUS")
    gap = missing_evidence("MISSING_FIRE_COMPARTMENT_EVIDENCE", building_class=building_class,
                           fire_resistance_grade=grade, fire_compartment_area_m2=area)
    if gap:
        return gap
    if building_class == "high_rise_civil" and podium and separated is None:
        return verdict(Status.REVIEW, "MISSING_PODIUM_FIREWALL_EVIDENCE")
    if building_class == "high_rise_civil" and separated:
        building_class = "single_multi_civil"
    if building_class == "underground_semi_underground":
        if equipment is None:
            return verdict(Status.REVIEW, "MISSING_UNDERGROUND_EQUIPMENT_ROOM_STATUS")
        use = "equipment_room" if equipment else "general"
        key = f"underground_{use}_{grade}"
    else:
        key = f"{building_class}_{grade_family(grade)}"
    base_limit = rule["measurement"]["base_limits_m2"].get(key)
    if base_limit is None:
        if grade not in {"grade_1", "grade_1_2", "grade_2", "grade_3", "grade_4"}:
            return verdict(Status.REVIEW, "UNVERIFIED_FIRE_RESISTANCE_GRADE")
        required = "grade_1" if building_class == "underground_semi_underground" else "grade_1_2"
        return evaluate_checks("FIRE_ZONE_AREA_WITHIN_LIMIT",
                               check("FIRE_ZONE_FIRE_RESISTANCE_GRADE_NOT_ALLOWED",
                                     "fire_resistance_grade", grade, "==", required))
    limit = base_limit * (2 if sprinkler else 1)
    if building_class == "underground_semi_underground" and equipment:
        passed = "UNDERGROUND_EQUIP_FIRE_ZONE_OK"
    else:
        passed = "FIRE_ZONE_AREA_WITHIN_SPRINKLER_LIMIT" if sprinkler else "FIRE_ZONE_AREA_WITHIN_LIMIT"
    return evaluate_checks(passed, check("FIRE_ZONE_AREA_EXCEEDS_LIMIT", "fire_compartment_area_m2", area, "<=", limit),
                           effective_limit_m2=limit)


def public_single_exit(context: dict) -> dict:
    clause = "18J811-1@2018#5.5.8"
    excluded = context_flag(context, "is_excluded_occupancy")
    nursery = context_flag(context, "is_nursery_or_kindergarten")
    ground = context_flag(context, "is_ground_floor_or_single_story")
    grade = context_label(context, "fire_resistance_grade")
    floors = count_value(context, "floors", minimum=1)
    max_floor = positive_area(context, "max_floor_area_m2")
    ground_area = positive_area(context, "ground_floor_area_m2")
    ground_people = count_value(context, "ground_floor_occupants")
    upper_people = count_value(context, "upper_floors_occupants")

    # Either exception can establish compliance. A failed exception alone cannot exclude the other.
    ground_possible = ground is True or (ground is None and floors == 1)
    if ground_possible:
        if nursery is None and excluded is False:
            nursery = False
        if ground_area is None and floors == 1:
            ground_area = max_floor
        if nursery is False and ground_area is not None and ground_people is not None:
            if ground_area <= 200 and ground_people <= 50:
                return verdict(Status.PASS, "PUBLIC_SINGLE_EXIT_GROUND_FLOOR_EXCEPTION_OK")

    table = {"grade_1_2": (3, 50), "grade_3": (3, 25), "grade_4": (2, 15)}
    band = table.get(grade_family(grade))
    table_evidence = band is not None and floors is not None and max_floor is not None and upper_people is not None
    if excluded is False and table_evidence:
        max_floors, max_people = band
        if floors <= max_floors and max_floor <= 200 and upper_people <= max_people:
            return verdict(Status.PASS, "PUBLIC_SINGLE_EXIT_TABLE_5_5_8_OK")
    table_ruled_out = excluded is True or (excluded is False and table_evidence)
    ground_ruled_out = (ground is False or nursery is True or
                        (ground_possible and ground_area is not None and ground_area > 200) or
                        (ground_possible and ground_people is not None and ground_people > 50))
    if not table_ruled_out or not ground_ruled_out:
        return verdict(Status.REVIEW, "MISSING_PUBLIC_SINGLE_EXIT_EXCEPTION_EVIDENCE")
    return evaluate_checks("PUBLIC_SINGLE_EXIT_TABLE_5_5_8_OK",
                           check("PUBLIC_SINGLE_EXIT_EXCEPTION_NOT_MET", "exit_count", 1, ">=", 2, clause=clause))


def civil_exit_count_and_spacing(rule: dict, context: dict) -> dict:
    subtype = context_label(context, "building_subtype") or context_label(context, "subtypes")
    count = count_value(context, "exit_count")
    distance, = distances(context, "min_adjacent_exit_edge_distance_mm")
    if count is None:
        return verdict(Status.REVIEW, "MISSING_EXIT_COUNT")
    if count == 0:
        return evaluate_checks("MULTI_EXIT_SPACING_OK", check("NO_SAFETY_EXIT", "exit_count", count, ">=", 1))
    if count >= 2:
        if distance is None:
            return verdict(Status.REVIEW, "MISSING_ADJACENT_EXIT_DISTANCE")
        return evaluate_checks("MULTI_EXIT_SPACING_OK",
                               check("ADJACENT_EXIT_DISTANCE_BELOW_5000",
                                     "min_adjacent_exit_edge_distance_mm", distance, ">=", 5000))
    if subtype == "public_building":
        return public_single_exit(context)
    clause = "18J811-1@2018#5.5.25"
    height, = distances(context, "building_height_mm")
    area = positive_area(context, "unit_floor_area_m2")
    distance = decimal_value(context.get("max_door_to_exit_m"), "max_door_to_exit_m", unit="m")
    roof_and_doors = context_flag(context, "satisfies_5_5_26_roof_and_fm_yi")
    if height is None:
        return verdict(Status.REVIEW, "MISSING_RES_SINGLE_EXIT_HEIGHT")
    if height > 54000:
        return evaluate_checks("RES_SINGLE_EXIT_OK",
                               check("RES_GT_54M_REQUIRES_MIN_2_EXITS", "exit_count", count, ">=", 2, clause=clause))
    if area is None or distance is None:
        return verdict(Status.REVIEW, "MISSING_RES_SINGLE_EXIT_EVIDENCE")
    upper_band = height > 27000
    if upper_band and roof_and_doors is None:
        return verdict(Status.REVIEW, "MISSING_5_5_26_COMPLIANCE_EVIDENCE")
    return evaluate_checks(
        "RES_SINGLE_EXIT_27_TO_54M_OK" if upper_band else "RES_SINGLE_EXIT_LE_27M_OK",
        check("RES_SINGLE_EXIT_FLOOR_AREA_EXCEEDS_650", "unit_floor_area_m2", area, "<=", 650, clause=clause),
        check("RES_SINGLE_EXIT_DOOR_DISTANCE_EXCEEDS_LIMIT", "max_door_to_exit_m", distance,
              "<=", 10 if upper_band else 15, clause=clause),
        check("RES_SINGLE_EXIT_5_5_26_REQUIREMENTS_NOT_MET", "satisfies_5_5_26_roof_and_fm_yi",
              roof_and_doors, "==", True, clause=clause) if upper_band else None,
    )


def residential_evacuation_stair(rule: dict, context: dict) -> dict:
    form = context_label(context, "stair_enclosure_form")
    height, short_side = distances(context, "building_height_mm", "anteroom_short_side_mm")
    adjacent = context_flag(context, "adjacent_to_elevator_shaft")
    rated = context_flag(context, "unit_doors_are_fm_yi")
    if height is None or form not in {"open", "enclosed", "smoke_proof"}:
        return verdict(Status.REVIEW, "MISSING_STAIR_FORM_EVIDENCE")
    if height > 33000 and form != "smoke_proof":
        return evaluate_checks("RES_STAIR_FORM_OK",
                               check("RES_GT_33M_REQUIRES_SMOKE_PROOF_STAIR",
                                     "stair_enclosure_form", form, "==", "smoke_proof"))
    if form == "open":
        if height <= 21000 and adjacent is None:
            return verdict(Status.REVIEW, "MISSING_ADJACENT_ELEVATOR_SHAFT_STATUS")
        if height > 21000 or adjacent:
            if rated is None:
                return verdict(Status.REVIEW, "MISSING_UNIT_DOOR_FIRE_RATING")
            return evaluate_checks("RES_STAIR_FORM_OPEN_WITH_FM_YI_OK",
                                   check("OPEN_STAIR_REQUIRES_FM_YI_UNIT_DOORS", "unit_doors_are_fm_yi", rated, "==", True))
    if form != "smoke_proof":
        return verdict(Status.PASS, "RES_STAIR_FORM_OK")

    room_type = context_label(context, "anteroom_type")
    area = positive_area(context, "anteroom_usable_area_m2")
    doors = count_value(context, "unit_doors_opening_to_anteroom_count")
    minimums = {
        "independent": (Decimal("4.5"), False, "ANTEROOM_BELOW_4_5M2", "6.4.3(3)"),
        "combined_with_fire_elevator": (6, True, "COMBINED_ANTEROOM_BELOW_6M2", "6.4.3(3)"),
        "scissor_shared_only": (6, False, "SCISSOR_SHARED_ANTEROOM_BELOW_6M2", "5.5.28"),
        "scissor_three_in_one": (12, True, "SCISSOR_THREE_IN_ONE_ANTEROOM_BELOW_12M2", "5.5.28"),
    }
    aliases = {"independent_anteroom": "independent",
               "scissor_three_in_one_with_fire_elevator": "scissor_three_in_one"}
    variant = minimums.get(aliases.get(room_type, room_type))
    if variant is None or area is None or doors is None:
        return verdict(Status.REVIEW, "MISSING_ANTEROOM_EVIDENCE")
    minimum, combined, reason, clause = variant
    if combined and short_side is None:
        return verdict(Status.REVIEW, "MISSING_ANTEROOM_SHORT_SIDE")
    if doors > 0 and rated is None:
        return verdict(Status.REVIEW, "MISSING_UNIT_DOOR_FIRE_RATING")
    clause = f"18J811-1@2018#{clause}"
    return evaluate_checks(
        "SMOKE_PROOF_STAIR_AND_ANTEROOM_OK",
        check(reason, "anteroom_usable_area_m2", area, ">=", minimum, clause=clause),
        check("ANTEROOM_SHORT_SIDE_BELOW_2400", "anteroom_short_side_mm", short_side, ">=", 2400,
              clause=clause) if combined else None,
        check("ANTEROOM_UNIT_DOORS_EXCEED_3", "unit_doors_opening_to_anteroom_count", doors, "<=", 3),
        check("ANTEROOM_UNIT_DOORS_NOT_FM_YI", "unit_doors_are_fm_yi", rated, "==", True) if doors else None,
    )


def residential_evacuation_distance(rule: dict, context: dict) -> dict:
    height_class = context_label(context, "residential_height_class")
    grade = context_label(context, "fire_resistance_grade")
    position = context_label(context, "corridor_position")
    sprinkler = context_flag(context, "has_full_sprinkler")
    exterior = context_flag(context, "is_open_exterior_corridor")
    open_stair = context_flag(context, "nearest_exit_is_open_stair")
    distance = decimal_value(context.get("measured_distance_m"), "measured_distance_m", unit="m")
    if sprinkler is None:
        return verdict(Status.REVIEW, "MISSING_SPRINKLER_STATUS")
    gap = missing_evidence("MISSING_EVAC_DISTANCE_EVIDENCE", residential_height_class=height_class,
                           fire_resistance_grade=grade, corridor_position=position, is_open_exterior_corridor=exterior,
                           nearest_exit_is_open_stair=open_stair, measured_distance_m=distance)
    if gap:
        return gap
    row = rule["measurement"]["base_table_m"].get(f"{height_class}_{position}")
    if row is None or grade not in {"grade_1", "grade_1_2", "grade_2", "grade_3", "grade_4"}:
        return verdict(Status.REVIEW, "UNVERIFIED_EVAC_DISTANCE_TABLE_CLASSIFICATION")
    base = row.get(grade_family(grade))
    if base is None:
        return evaluate_checks("EVAC_DISTANCE_WITHIN_LIMIT",
                               check("FIRE_RESISTANCE_GRADE_NOT_ALLOWED_FOR_DISTANCE_TABLE_ROW",
                                     "fire_resistance_grade", grade, "==", "grade_1_2"))
    limit = Decimal(base) * (Decimal("1.25") if sprinkler else 1)
    if exterior:
        limit += 5
    if open_stair:
        limit -= 5 if position == "between_two_exits" else 2
    passed = "EVAC_DISTANCE_WITHIN_MODIFIED_LIMIT" if sprinkler or exterior or open_stair else "EVAC_DISTANCE_WITHIN_LIMIT"
    reason = "EVAC_DISTANCE_EXCEEDS_OPEN_STAIR_DEDUCTED_LIMIT" if open_stair else "EVAC_DISTANCE_EXCEEDS_LIMIT"
    return evaluate_checks(passed, check(reason, "measured_distance_m", distance, "<=", limit),
                           effective_limit_m=json_number(limit))


def civil_firewall_or_spandrel(rule: dict, context: dict) -> dict:
    mode = context_label(context, "check_mode")
    if mode == "firewall_openings":
        sealed = context_flag(context, "firewall_sealed_to_slab_soffit_and_3h")
        corner = context_flag(context, "is_inner_corner")
        alternative = context_flag(context, "has_fm_fc_yi_protection")
        edge_gap, = distances(context, "opening_edge_gap_mm")
        if sealed is None:
            return verdict(Status.REVIEW, "MISSING_FIREWALL_SOFFIT_SEAL_EVIDENCE")
        if corner is None or alternative is None or (not alternative and edge_gap is None):
            return verdict(Status.REVIEW, "MISSING_FIREWALL_OPENING_PROTECTION_EVIDENCE")
        reason = "FIREWALL_CORNER_GAP_BELOW_4000" if corner else "FIREWALL_STRAIGHT_GAP_BELOW_2000"
        passed = "FIREWALL_FM_FC_YI_EXCEPTION_OK" if alternative else (
            "FIREWALL_CORNER_GAP_OK" if corner else "FIREWALL_STRAIGHT_GAP_OK")
        return evaluate_checks(
            passed, check("FIREWALL_NOT_SEALED_TO_SOFFIT_OR_BELOW_3H", "firewall_sealed_to_slab_soffit_and_3h",
                          sealed, "==", True),
            check(reason, "opening_edge_gap_mm", edge_gap, ">=", 4000 if corner else 2000,
                  clause="18J811-1@2018#6.1.4" if corner else "18J811-1@2018#6.1.3") if not alternative else None,
        )
    sprinkler = context_flag(context, "has_auto_sprinkler")
    alternative = context_flag(context, "has_fire_eave_ge_1000mm_or_valid_fire_glass")
    height, = distances(context, "spandrel_solid_wall_height_mm")
    if sprinkler is None or alternative is None or (not alternative and height is None):
        return verdict(Status.REVIEW, "MISSING_SPANDREL_PROTECTION_EVIDENCE")
    if alternative:
        return verdict(Status.PASS, "SPANDREL_APPROVED_ALTERNATIVE_OK")
    passed = "SPANDREL_HEIGHT_WITH_SPRINKLER_OK" if sprinkler else "SPANDREL_HEIGHT_OK"
    limit = 800 if sprinkler else 1200
    return evaluate_checks(passed, check(f"SPANDREL_HEIGHT_BELOW_{limit}", "spandrel_solid_wall_height_mm",
                                         height, ">=", limit, clause="18J811-1@2018#6.2.5"))


def civil_vertical_shafts(rule: dict, context: dict) -> dict:
    shaft = context_label(context, "shaft_type") or context_label(context, "shaft_types")
    separated = context_flag(context, "independently_separated")
    has_door = context_flag(context, "has_inspection_door")
    resistance = decimal_value(context.get("shaft_wall_fire_resistance_h"), "shaft_wall_fire_resistance_h", unit="h")
    rating = context_label(context, "inspection_door_fire_rating")
    sealed = context_flag(context, "sealed_at_every_floor_slab")
    threshold, = distances(context, "threshold_or_raised_floor_mm")
    gap = missing_evidence("MISSING_SHAFT_EVIDENCE", independently_separated=separated,
                           shaft_wall_fire_resistance_h=resistance, has_inspection_door=has_door)
    if gap:
        return gap
    if has_door and rating is None:
        return verdict(Status.REVIEW, "MISSING_INSPECTION_DOOR_RATING")
    needs_firestop = shaft in {"cable_shaft", "pipe_shaft"}
    needs_threshold = shaft == "pipe_shaft" and has_door
    if (needs_firestop and sealed is None) or (needs_threshold and threshold is None):
        return verdict(Status.REVIEW, "MISSING_FIRESTOP_AND_THRESHOLD_EVIDENCE")
    return evaluate_checks(
        "SMOKE_DUCT_SHAFT_OK" if shaft == "smoke_exhaust_duct" else "SHAFT_FIRESTOP_DOOR_THRESHOLD_OK",
        check("SHAFT_NOT_SEPARATE_OR_UNSEALED", "independently_separated", separated, "==", True),
        check("SHAFT_WALL_FIRE_RESISTANCE_BELOW_1H", "shaft_wall_fire_resistance_h", resistance, ">=", 1),
        check("INSPECTION_DOOR_NOT_FM_BING", "inspection_door_fire_rating", rating, "==", "FM丙")
        if has_door and rating not in {"FM丙", "FM乙", "FM甲"} else None,
        check("SHAFT_NOT_SEPARATE_OR_UNSEALED", "sealed_at_every_floor_slab", sealed,
              "==", True, clause="18J811-1@2018#6.2.9(3)") if needs_firestop else None,
        check("PIPE_SHAFT_THRESHOLD_BELOW_100MM", "threshold_or_raised_floor_mm", threshold,
              ">=", 100, clause="GB 50352-2019@2019#6.16.2(4)") if needs_threshold else None,
    )


def flag_evidence(context: dict, *fields: str) -> dict:
    return {field: context_flag(context, field) for field in fields}


def elevation_depth(rule: dict, context: dict) -> dict:
    required = {
        "has_end_axis_numbers": "MISSING_ELEVATION_END_AXES",
        "has_total_height_and_floor_elevations": "MISSING_ELEVATION_HEIGHT_OR_ELEVATIONS",
        "has_exterior_finish_materials": "MISSING_EXTERIOR_FINISH_LABELS",
        "has_drawing_title_and_scale": "MISSING_TITLE_OR_SCALE",
    }
    flags = flag_evidence(context, *required)
    unfolded = context_flag(context, "is_unfolded_complex_elevation")
    corners = context_flag(context, "has_corner_axis_numbers")
    outline = context_flag(context, "has_outline_and_components")
    if flags["has_total_height_and_floor_elevations"] is None:
        return verdict(Status.REVIEW, "MISSING_ELEVATION_HEIGHT_CHECK")
    gap = missing_evidence("MISSING_ELEVATION_CHECK_EVIDENCE", is_unfolded_complex_elevation=unfolded, **flags)
    if gap:
        return gap
    if unfolded and corners is None:
        return verdict(Status.REVIEW, "MISSING_UNFOLDED_ELEVATION_CORNER_AXIS_EVIDENCE")
    return evaluate_checks(
        "UNFOLDED_ELEVATION_DEPTH_OK" if unfolded else "ELEVATION_DEPTH_OK",
        *(check(reason, field, flags[field], "==", True) for field, reason in required.items()),
        check("UNFOLDED_ELEVATION_MISSING_CORNER_AXES", "has_corner_axis_numbers", corners, "==", True)
        if unfolded else None,
        check("MISSING_ELEVATION_OUTLINE_OR_COMPONENTS", "has_outline_and_components", outline, "==", True)
        if outline is not None else None,
    )


def section_depth(rule: dict, context: dict) -> dict:
    required = {
        "has_axes_and_numbers": "MISSING_SECTION_AXES",
        "has_vertical_three_line_dims": "MISSING_VERTICAL_THREE_LINE_DIMS",
        "has_key_elevations_incl_exterior_grade": "MISSING_SECTION_KEY_ELEVATIONS",
        "has_drawing_title_and_scale": "MISSING_TITLE_OR_SCALE",
    }
    flags = flag_evidence(context, *required)
    headroom = context_flag(context, "has_beam_or_stair_headroom_annotated")
    detail = context_flag(context, "stair_headroom_in_enlarged_detail")
    gap = missing_evidence("MISSING_SECTION_CHECK_EVIDENCE", has_beam_or_stair_headroom_annotated=headroom, **flags)
    if gap:
        return gap
    if not headroom and detail is None:
        return verdict(Status.REVIEW, "MISSING_ENLARGED_STAIR_DETAIL_CHECK")
    return evaluate_checks(
        "SECTION_DEPTH_OK" if headroom else "SECTION_HEADROOM_IN_ENLARGED_DETAIL_OK",
        *(check(reason, field, flags[field], "==", True) for field, reason in required.items()),
        check("MISSING_SECTION_OR_DETAIL_HEADROOM", "stair_headroom_in_enlarged_detail", detail,
              "==", True) if not headroom else None,
    )


def drawing_package_depth(rule: dict, context: dict) -> dict:
    required = {
        "cover_has_6_mandatory_items": ("MISSING_MANDATORY_COVER_ITEMS", "4.1.2"),
        "sheet_list_new_before_standard_and_starts_at_1": ("INVALID_SHEET_LIST_ORDER_OR_NUMBERING", "4.3.2"),
        "design_notes_has_core_modules": ("MISSING_CORE_DESIGN_NOTES", "4.3.3"),
    }
    flags = flag_evidence(context, *required)
    fitout = context_flag(context, "is_all_secondary_fitout")
    finishes = context_flag(context, "finish_schedule_present_and_complete")
    if flags["cover_has_6_mandatory_items"] is None:
        return verdict(Status.REVIEW, "MISSING_COVER_VERIFICATION")
    gap = missing_evidence("MISSING_SHEET_PACKAGE_EVIDENCE", is_all_secondary_fitout=fitout, **flags)
    if gap:
        return gap
    if not fitout and finishes is None:
        return verdict(Status.REVIEW, "MISSING_FINISH_SCHEDULE_EVIDENCE")
    return evaluate_checks(
        "SECONDARY_FITOUT_OMITS_FINISH_SCHEDULE_OK" if fitout else "SHEET_PACKAGE_DEPTH_OK",
        *(check(reason, field, flags[field], "==", True, clause=f"09J801@2009#{clause}")
          for field, (reason, clause) in required.items()),
        check("MISSING_FINISH_SCHEDULE", "finish_schedule_present_and_complete", finishes, "==", True,
              clause="09J801@2009#4.3.3") if not fitout else None,
    )


def drafting_paper_scale_and_text(rule: dict, context: dict) -> dict:
    scale = context_label(context, "scale_str")
    denominator = decimal_value(context.get("scale_denominator"), "scale_denominator", unit="ratio")
    base_width, text_size = distances(context, "basic_line_width_b_mm", "input_text_height")
    multiplied = context_flag(context, "line_width_multiplied_by_scale")
    object_class = context_label(context, "annotation_object_class")
    font = context_label(context, "font_kind")
    dimension_scale = decimal_value(context.get("dimscale"), "dimscale", unit="ratio")
    scale_bar = context_flag(context, "has_graphic_scale_bar")
    gap = missing_evidence("MISSING_DRAFTING_SCALE_OR_TEXT_EVIDENCE", scale_str=scale, scale_denominator=denominator,
                           basic_line_width_b_mm=base_width, input_text_height=text_size,
                           line_width_multiplied_by_scale=multiplied, annotation_object_class=object_class, font_kind=font)
    if gap:
        return gap
    ratio = re.fullmatch(r"([1-9][0-9]*):([1-9][0-9]*)", scale)
    if not ratio:
        raise ValueError("scale_str: expected a positive integer ratio, such as 1:100")
    numerator, divisor = map(int, ratio.groups())
    if denominator <= 0 or denominator * numerator != divisor:
        raise ValueError("scale_denominator: expected the paper-to-model scale factor matching scale_str")
    if object_class == "plain_mtext":
        paper_factor, paper_divisor = Decimal(1), denominator
    elif object_class == "autocad_dim":
        if dimension_scale is None:
            return verdict(Status.REVIEW, "MISSING_DIMSCALE_EVIDENCE")
        if dimension_scale == 0:
            return verdict(Status.REVIEW, "ANNOTATIVE_DIMENSION_PAPER_HEIGHT_UNVERIFIED")
        paper_factor, paper_divisor = dimension_scale, denominator
    elif object_class == "tianzheng_symbol":
        paper_factor, paper_divisor = Decimal(1), Decimal(1)
    else:
        return verdict(Status.REVIEW, "UNKNOWN_ANNOTATION_OBJECT_CLASS")
    minimum = {"cjk_vector": Decimal("3.5"), "truetype": Decimal("3.0"), "alphanumeric": Decimal("2.5")}.get(font)
    if minimum is None:
        return verdict(Status.REVIEW, "UNKNOWN_FONT_KIND")

    measurement = rule["measurement"]
    allowed_scales = measurement["allowed_scales"]
    custom = scale not in allowed_scales["common"] and scale not in allowed_scales["usable"]
    if custom and scale_bar is None:
        return verdict(Status.REVIEW, "MISSING_CUSTOM_SCALE_BAR_EVIDENCE")
    allowed_widths = {Decimal(str(value)) for value in measurement["line_width_basic_b_mm"]}
    prefix = "GB/T 50001-2017@2017#"
    paper_numerator = text_size * paper_factor
    effective = paper_numerator / paper_divisor
    checks = [
        check("CUSTOM_SCALE_MISSING_GRAPHIC_SCALE_BAR", "has_graphic_scale_bar", scale_bar, "==", True,
              clause=prefix + "6.0.6") if custom else None,
        check("LINE_WIDTH_MUST_NOT_SCALE", "line_width_multiplied_by_scale", multiplied, "==", False),
        check("BASIC_LINE_WIDTH_OUTSIDE_STANDARD_SERIES", "basic_line_width_b_mm",
              base_width, "==", min(allowed_widths, key=lambda width: (abs(width - base_width), width)))
        if base_width not in allowed_widths else None,
    ]
    if paper_numerator < minimum * paper_divisor:
        checks.append(check("EFFECTIVE_PAPER_TEXT_HEIGHT_BELOW_MINIMUM", "input_text_height", text_size,
                            ">=", minimum * paper_divisor / paper_factor, clause=prefix + "5.0.2"))
    elif paper_numerator > 20 * paper_divisor:
        checks.append(check("TEXT_HEIGHT_DOUBLE_SCALED_OVERFLOW", "input_text_height", text_size,
                            "<=", 20 * paper_divisor / paper_factor, clause=prefix + "5.0.2"))
    return evaluate_checks("CUSTOM_SCALE_WITH_BAR_OK" if custom else "DRAFTING_STD_SCALE_AND_TEXT_OK",
                           *checks, effective_paper_text_height_mm=json_number(effective))


def civil_window_clearance_and_guard(rule: dict, context: dict) -> dict:
    subtype = context_label(context, "building_subtype")
    if subtype is None:
        return verdict(Status.REVIEW, "MISSING_BUILDING_SUBTYPE")
    mode = context_label(context, "check_mode")
    prefix = "GB 50352-2019@2019#"
    if mode == "public_corridor_window":
        bottom, = distances(context, "corridor_sash_bottom_height_mm")
        obstruction = context_flag(context, "corridor_sash_obstructs_passage")
        if bottom is None or obstruction is None:
            return verdict(Status.REVIEW, "MISSING_CORRIDOR_WINDOW_CLEARANCE_EVIDENCE")
        return evaluate_checks(
            "CORRIDOR_WINDOW_CLEARANCE_OK",
            check("CORRIDOR_WINDOW_COLLISION_RISK", "corridor_sash_obstructs_passage", obstruction, "==", False,
                  clause=prefix + "6.11.6(2)"),
            check("CORRIDOR_WINDOW_COLLISION_RISK", "corridor_sash_bottom_height_mm", bottom, ">=", 2000,
                  clause=prefix + "6.11.6(2)"),
        )

    window_type = context_label(context, "window_type")
    sill, guard_height = distances(context, "sill_height_mm", "guard_height_mm")
    present = context_flag(context, "guard_present")
    if sill is None or window_type not in {"standard_window", "bay_window"}:
        return verdict(Status.REVIEW, "MISSING_WINDOW_SILL_EVIDENCE")
    living = subtype in {"dormitory", "non_residential_living"} or (
        context_label(context, "window_context") == "non_residential_living_open_drop_window")
    bay = window_type == "bay_window"
    limit = (900 if sill <= 450 else 600) if bay else (900 if living else 800)
    clause = prefix + ("6.11.7" if bay else ("6.11.6(4)" if living else "6.11.6(3)"))
    if not bay and sill >= limit:
        return verdict(Status.PASS, "LIVING_WINDOW_SILL_GE_900" if living else "PUBLIC_WINDOW_SILL_GE_800")
    if present is None:
        return verdict(Status.REVIEW, "MISSING_WINDOW_GUARD_STATUS")
    passed = "BAY_WINDOW_GUARD_OK" if bay else "PUBLIC_LOW_SILL_GUARD_OK"
    if present is False:
        reason = "BAY_WINDOW_NO_GUARD" if bay else "PUBLIC_LOW_SILL_NO_GUARD"
        return evaluate_checks(passed, check(reason, "guard_present", present, "==", True, clause=clause))
    if guard_height is None:
        return verdict(Status.REVIEW, "MISSING_GUARD_HEIGHT")
    return evaluate_checks(passed, check("WINDOW_GUARD_HEIGHT_BELOW_MINIMUM", "guard_height_mm", guard_height,
                                         ">=", limit, clause=clause))


def civil_door_joint_and_vestibule(rule: dict, context: dict) -> dict:
    crosses = context_flag(context, "door_swing_crosses_expansion_joint")
    vestibule = context_flag(context, "has_vestibule")
    special = context_flag(context, "is_revolving_or_electric_door")
    accessible = context_flag(context, "has_accessibility_requirement")
    evacuation = context_flag(context, "is_evacuation_door")
    width, = distances(context, "vestibule_open_leaves_gap_mm")
    gap = missing_evidence("MISSING_DOOR_OR_VESTIBULE_EVIDENCE", door_swing_crosses_expansion_joint=crosses,
                           has_vestibule=vestibule, is_revolving_or_electric_door=special)
    if gap:
        return gap
    if vestibule and (accessible is None or width is None):
        return verdict(Status.REVIEW, "MISSING_VESTIBULE_CLEARANCE_EVIDENCE")
    if special and evacuation is None:
        return verdict(Status.REVIEW, "MISSING_EVACUATION_DOOR_STATUS")
    clause = "GB 50352-2019@2019#6.11.9"
    checks = evaluate_checks(
        "DOOR_JOINT_AND_VESTIBULE_OK",
        check("DOOR_SWING_CROSSES_EXPANSION_JOINT", "door_swing_crosses_expansion_joint", crosses, "==", False),
        check("VESTIBULE_GAP_BELOW_800", "vestibule_open_leaves_gap_mm", width,
              ">=", rule["thresholds"]["vestibule_open_leaves_gap_min_mm"], clause=clause + "(8)")
        if vestibule and not accessible else None,
        check("REVOLVING_OR_ELECTRIC_DOOR_AS_EVAC_DOOR", "is_revolving_or_electric_door", special,
              "==", False, clause=clause + "(4)") if special and evacuation else None,
    )
    pending = []
    if vestibule and accessible:
        pending.append("PENDING_SOURCE_VERIFICATION_GB55019_VESTIBULE")
    if special and not evacuation:
        pending.append("PENDING_SOURCE_VERIFICATION_ADJACENT_SWING_DOOR")
    if pending:
        linked_rules = ["ACC-DOOR-001"] if vestibule and accessible else []
        if checks["status"] != Status.FAIL:
            return verdict(Status.REVIEW, pending[0], pending_checks=pending, linked_rule_ids=linked_rules)
        checks["pending_checks"] = pending
        if linked_rules:
            checks["linked_rule_ids"] = linked_rules
    return checks


def civil_stair_steps(rule: dict, context: dict) -> dict:
    category = context_label(context, "stair_category")
    count = count_value(context, "steps_per_flight")
    tread, riser, curved_tread = distances(context, "tread_width_mm", "riser_height_mm",
                                           "tread_width_at_250mm_from_inner_handrail_mm")
    curved = context_flag(context, "is_spiral_or_fan_step")
    table = rule["measurement"]["table_6_8_10_thresholds_mm"]
    if riser is None:
        return verdict(Status.REVIEW, "MISSING_RISER_HEIGHT")
    if category not in table or count is None:
        return verdict(Status.REVIEW, "MISSING_STAIR_CATEGORY_OR_STEP_COUNT")
    row = table[category]
    field = "tread_width_at_250mm_from_inner_handrail_mm" if curved else "tread_width_mm"
    width = curved_tread if curved else tread
    if width is None:
        return verdict(Status.REVIEW, "MISSING_CURVED_TREAD_AT_250MM" if curved else "MISSING_TREAD_WIDTH")
    return evaluate_checks(
        "STAIR_STEPS_AND_TREAD_RISER_OK",
        check("STEPS_PER_FLIGHT_OUT_OF_RANGE_3_18", "steps_per_flight", count,
              ">=", 3, clause="GB 50352-2019@2019#6.8.5"),
        check("STEPS_PER_FLIGHT_OUT_OF_RANGE_3_18", "steps_per_flight", count,
              "<=", 18, clause="GB 50352-2019@2019#6.8.5"),
        check("TREAD_OR_RISER_VIOLATES_TABLE_6_8_10", field, width, ">=", 220 if curved else row["min_tread"]),
        check("TREAD_OR_RISER_VIOLATES_TABLE_6_8_10", "riser_height_mm", riser, "<=", row["max_riser"]),
    )


def residential_drainage_and_ac(rule: dict, context: dict) -> dict:
    basic = flag_evidence(context, "kitchen_bathroom_stacks_separate", "drainage_pipe_crosses_bedroom",
                          "bathroom_adjacent_to_bedroom", "uses_split_ac")
    bath = flag_evidence(context, "stack_on_bedroom_shared_wall", "stack_acoustic_wrapping")
    ac_fields = {"ac_platform_accessible_same_life": 1,
                 "ac_not_in_poorly_ventilated_lightwell": 2, "ac_seated_anchored_anti_fall": 3}
    ac = flag_evidence(context, *ac_fields)
    noise = decimal_value(context.get("bedroom_drainage_noise_db"), "bedroom_drainage_noise_db", unit="dB")
    gap = missing_evidence("MISSING_DRAINAGE_AND_AC_SCOPE_EVIDENCE", **basic)
    if gap:
        return gap
    adjacent = basic["bathroom_adjacent_to_bedroom"]
    split = basic["uses_split_ac"]
    if adjacent:
        gap = missing_evidence("MISSING_DRAINAGE_ACOUSTIC_EVIDENCE", **bath, bedroom_drainage_noise_db=noise)
        if gap:
            return gap
    if split:
        gap = missing_evidence("MISSING_SPLIT_AC_PLATFORM_EVIDENCE", **ac)
        if gap:
            return gap

    prefix = "GB 55038-2025@2025#"
    checks = [
        check("KITCHEN_BATHROOM_STACKS_NOT_SEPARATE", "kitchen_bathroom_stacks_separate",
              basic["kitchen_bathroom_stacks_separate"], "==", True, clause=prefix + "7.1.5"),
        check("DRAINAGE_PIPE_CROSSES_BEDROOM", "drainage_pipe_crosses_bedroom",
              basic["drainage_pipe_crosses_bedroom"], "==", False, clause=prefix + "7.1.6"),
    ]
    if adjacent:
        checks.extend((
            check("BATHROOM_STACK_ON_BEDROOM_SHARED_WALL", "stack_on_bedroom_shared_wall",
                  bath["stack_on_bedroom_shared_wall"], "==", False),
            check("MISSING_STACK_ACOUSTIC_WRAPPING", "stack_acoustic_wrapping", bath["stack_acoustic_wrapping"], "==", True),
            check("BEDROOM_DRAINAGE_NOISE_EXCEEDS_33DB", "bedroom_drainage_noise_db", noise,
                  "<=", rule["thresholds"]["bedroom_drainage_noise_max_db"]),
        ))
    if split:
        checks.extend(check("SPLIT_AC_PLATFORM_OR_VENTILATION_FAIL", field, ac[field],
                            "==", True, clause=f"{prefix}4.2.12({number})") for field, number in ac_fields.items())
    return evaluate_checks("RES_DRAINAGE_AND_AC_PLATFORM_OK" if adjacent or split
                           else "RES_DRAINAGE_OK_NO_SPLIT_AC_OR_ADJ_BATH", *checks)


def civil_window_safety(rule: dict, context: dict) -> dict:
    mode = context_label(context, "check_mode") or context_label(context, "check_modes")
    if mode == "highrise_outward_sash_ban_check":
        count_value(context, "floor_number")
        context_label(context, "opening_type")
        return verdict(Status.REVIEW, "PENDING_SOURCE_VERIFICATION_OUTWARD_SASH_BAN")
    if mode == "firewall_window_opening":
        window = context_flag(context, "is_fire_rated_fixed_class_a_window")
        if window is None:
            return verdict(Status.REVIEW, "MISSING_FIREWALL_WINDOW_EVIDENCE")
        if window:
            return verdict(Status.REVIEW, "PENDING_SOURCE_VERIFICATION_FIREWALL_WINDOW")
        return evaluate_checks(
            "FIREWALL_WINDOW_COMPLIANT",
            check("FIREWALL_WINDOW_NOT_FIXED_CLASS_A", "is_fire_rated_fixed_class_a_window", window, "==", True,
                  clause="GB 50352-2019@2019#6.11.6(5)"),
        )
    if mode == "window_opening_maintenance_safety":
        safe = context_flag(context, "sash_opening_safe_and_maintainable")
        if safe is None:
            return verdict(Status.REVIEW, "MISSING_WINDOW_MAINTENANCE_SAFETY_EVIDENCE")
        return evaluate_checks("WINDOW_OPENING_SAFE_AND_MAINTAINABLE",
                               check("WINDOW_UNSAFE_OR_UNCLEANABLE", "sash_opening_safe_and_maintainable", safe, "==", True))

    fields = {
        "skylight_shatterproof_glazing": ("SKYLIGHT_SHATTERPROOF_OR_CONDENSATION_FAIL", 1),
        "skylight_condensation_drainage": ("SKYLIGHT_SHATTERPROOF_OR_CONDENSATION_FAIL", 2),
        "skylight_cleaning_access": ("SKYLIGHT_CLEANING_ACCESS_MISSING", 3),
    }
    flags = flag_evidence(context, *fields)
    heavy_snow = context_flag(context, "is_heavy_snow_region")
    snow_load = context_flag(context, "skylight_snow_load_considered")
    gap = missing_evidence("MISSING_SKYLIGHT_SAFETY_EVIDENCE", is_heavy_snow_region=heavy_snow, **flags)
    if gap:
        return gap
    if heavy_snow and snow_load is None:
        return verdict(Status.REVIEW, "MISSING_SKYLIGHT_SNOW_EVIDENCE")
    return evaluate_checks(
        "SKYLIGHT_SAFETY_AND_CLEANING_OK",
        *(check(reason, field, flags[field], "==", True, clause=f"GB 50352-2019@2019#6.11.8({item})")
          for field, (reason, item) in fields.items()),
        check("SKYLIGHT_SNOW_LOAD_NOT_CONSIDERED", "skylight_snow_load_considered", snow_load, "==", True,
              clause="GB 50352-2019@2019#6.11.8(2)") if heavy_snow else None,
    )


def civil_toilet_stall(rule: dict, context: dict) -> dict:
    kind = context_label(context, "stall_type")
    width, depth = distances(context, "stall_width_mm", "stall_depth_mm")
    dual_latch = context_flag(context, "latch_openable_both_sides")
    sizes = rule["measurement"]["stall_min_dims_mm"]
    if kind not in (sizes.keys() | {"accessible_outward", "shower_outward"}) or width is None or depth is None:
        return verdict(Status.REVIEW, "MISSING_STALL_DIMENSIONS_EVIDENCE")
    if kind == "hospital_patient_outward" and dual_latch is None:
        return verdict(Status.REVIEW, "MISSING_HOSPITAL_STALL_LATCH_EVIDENCE")
    accessible = kind in {"accessible_outward", "accessible_outward_min_floor", "accessible_outward_standard"}
    shower = kind in {"shower_outward", "shower_outward_option_a", "shower_outward_option_b"}
    if accessible:
        minimum_width, minimum_depth = sizes["accessible_outward_min_floor"]
        standard_width, standard_depth = sizes["accessible_outward_standard"]
        if width >= minimum_width and depth >= minimum_depth and (width < standard_width or depth < standard_depth):
            return verdict(Status.REVIEW, "PENDING_SOURCE_VERIFICATION_GB55019_ACCESSIBLE_STALL",
                           linked_rule_ids=["ACC-TOILET-001"])
    elif shower:
        options = [sizes["shower_outward_option_a"], sizes["shower_outward_option_b"]]
        # Advise the valid alternative requiring the least aggregate increase.
        minimum_width, minimum_depth = min(options, key=lambda size: (max(0, size[0] - width) + max(0, size[1] - depth)))
    else:
        minimum_width, minimum_depth = sizes[kind]
    return evaluate_checks(
        "STALL_DIMENSIONS_COMPLIANT",
        check("STALL_WIDTH_BELOW_MIN", "stall_width_mm", width, ">=", minimum_width),
        check("STALL_DEPTH_BELOW_MIN", "stall_depth_mm", depth, ">=", minimum_depth),
        check("HOSPITAL_STALL_LATCH_NOT_DUAL_OPENABLE", "latch_openable_both_sides", dual_latch,
              "==", True) if kind == "hospital_patient_outward" else None,
    )


def civil_toilet_layout(rule: dict, context: dict) -> dict:
    mode = context_label(context, "check_mode") or context_label(context, "check_modes")
    if mode == "toilet_door_min_clear_width_check":
        distances(context, "door_clear_width_mm")
        return verdict(Status.REVIEW, "PENDING_SOURCE_VERIFICATION_GB55019_DOOR_WIDTH",
                       linked_rule_ids=["ACC-TOILET-001"])
    if mode == "stall_plan_dimensions":
        return civil_toilet_stall(rule, context)
    if mode == "public_toilet_sightline_layout":
        screened = context_flag(context, "sightline_screened")
        if screened is None:
            return verdict(Status.REVIEW, "MISSING_TOILET_SIGHTLINE_EVIDENCE")
        return evaluate_checks("TOILET_SIGHTLINE_SCREENED",
                               check("TOILET_SIGHTLINE_NOT_SCREENED", "sightline_screened", screened, "==", True,
                                     clause="GB 50352-2019@2019#6.6.3(2)"))
    swing = context_label(context, "door_swing_direction")
    opposite = context_label(context, "opposite_element_type")
    distance, = distances(context, "aisle_clear_distance_mm")
    opposite_items = {
        "washbasin": (True, 6), "wash_trough": (True, 6),
        "wall": (False, 7), "opposite_wall": (False, 7), "opposite_stalls": (False, 7),
        "urinal": (False, 8), "opposite_urinal": (False, 8),
    }
    if swing not in {"inward", "outward"} or opposite not in opposite_items or distance is None:
        return verdict(Status.REVIEW, "MISSING_TOILET_AISLE_EVIDENCE")
    basin, item = opposite_items[opposite]
    group = "to_washbasin" if basin else "to_wall_or_stalls_or_urinal"
    limit = rule["measurement"]["exterior_aisle_min_clearance_mm"][f"{group}_{swing}"]
    return evaluate_checks("TOILET_AISLE_CLEARANCE_OK",
                           check("TOILET_AISLE_BELOW_MIN", "aisle_clear_distance_mm", distance, ">=", limit,
                                 clause=f"GB 50352-2019@2019#6.6.5({item})"))


def residential_balcony_detail(rule: dict, context: dict) -> dict:
    mode = context_label(context, "check_mode")
    pending = {"balcony_connecting_door_width": ("PENDING_SOURCE_VERIFICATION_BALCONY_DOOR_WIDTH", "door_clear_width_mm"),
               "balcony_waterstop_curb_height": ("PENDING_SOURCE_VERIFICATION_BALCONY_CURB", "curb_height_mm"),
               "cold_region_enclosure_mandate": ("PENDING_SOURCE_VERIFICATION_COLD_REGION_ENCLOSURE", None)}
    if mode in pending:
        reason, field = pending[mode]
        if field:
            distances(context, field)
        return verdict(Status.REVIEW, reason)
    if mode != "balcony_general":
        return verdict(Status.REVIEW, "MISSING_OR_UNVERIFIED_BALCONY_CHECK_MODE")
    kind = context_label(context, "balcony_type")
    washer = context_flag(context, "has_washing_machine")
    adjacent = context_flag(context, "is_adjacent_to_other_unit_balcony")
    planter = context_flag(context, "has_planter_or_shelf")
    drain = context_flag(context, "has_organized_drainage")
    waterproof = context_flag(context, "has_waterproofing")
    floor_layer = context_flag(context, "has_floor_waterproof_layer")
    slope = context_flag(context, "has_slope_transition")
    partition = context_flag(context, "has_inter_unit_partition")
    anti_drop = context_flag(context, "has_anti_drop_measure")
    difference, = distances(context, "enclosed_floor_diff_mm")
    if kind not in {"open", "enclosed"} or washer is None or adjacent is None or planter is None:
        return verdict(Status.REVIEW, "MISSING_BALCONY_APPLICABILITY_EVIDENCE")
    if washer and (drain is None or floor_layer is None):
        return verdict(Status.REVIEW, "MISSING_WASHER_BALCONY_WATERPROOF_EVIDENCE")
    if kind == "open" and (drain is None or waterproof is None):
        return verdict(Status.REVIEW, "MISSING_OPEN_BALCONY_WATERPROOF_EVIDENCE")
    if kind == "enclosed" and (difference is None or slope is None):
        return verdict(Status.REVIEW, "MISSING_ENCLOSED_BALCONY_STEP_EVIDENCE")
    if (adjacent and partition is None) or (planter and anti_drop is None):
        return verdict(Status.REVIEW, "MISSING_BALCONY_PARTITION_OR_ANTI_DROP_EVIDENCE")

    base = "GB 55038-2025@2025#4.1.15"
    checks = []
    if kind == "open":
        reason = "OPEN_BALCONY_DRAINAGE_OR_WATERPROOF_MISSING"
        checks.extend((check(reason, "has_organized_drainage", drain, "==", True),
                       check(reason, "has_waterproofing", waterproof, "==", True)))
    else:
        reason = "BALCONY_PARTITION_OR_STEP_FAIL"
        clause = "GB 55038-2025@2025#4.1.12"
        checks.extend((check(reason, "enclosed_floor_diff_mm", difference, "<=",
                             rule["measurement"]["enclosed_balcony_max_floor_diff_mm"], clause=clause),
                       check(reason, "has_slope_transition", slope, "==", True, clause=clause)))
    if washer:
        reason = "WASHER_BALCONY_DRAINAGE_OR_WATERPROOF_MISSING"
        if kind != "open":
            checks.append(check(reason, "has_organized_drainage", drain, "==", True, clause=base + "(4)"))
        checks.append(check(reason, "has_floor_waterproof_layer", floor_layer, "==", True, clause=base + "(4)"))
    if adjacent:
        checks.append(check("BALCONY_PARTITION_OR_STEP_FAIL", "has_inter_unit_partition", partition, "==", True,
                            clause=base + "(5)"))
    if planter:
        checks.append(check("BALCONY_PLANTER_OR_SHELF_ANTI_DROP_MISSING", "has_anti_drop_measure", anti_drop, "==", True,
                            clause=base + "(2)"))
    return evaluate_checks("ENCLOSED_BALCONY_STEP_OK" if kind == "enclosed" else "RES_BALCONY_COMPLIANT", *checks)


def civil_elevator_lobby(rule: dict, context: dict) -> dict:
    kind = context_label(context, "elevator_type") or context_label(context, "elevator_types")
    location = context_label(context, "arrangement")
    has_elevator = context_flag(context, "has_elevator")
    corner = context_flag(context, "corner_adjacent_layout")
    dispatch = context_flag(context, "has_destination_dispatch")
    car, opposite, depth = distances(context, "car_depth_b_mm", "opposite_car_depth_b_mm", "lobby_depth_mm")
    cars = count_value(context, "bank_elevator_count", minimum=1)
    if car is None:
        return verdict(Status.REVIEW, "MISSING_CAR_DEPTH_B")
    if car == 0 or opposite == 0:
        raise ValueError("car_depth_b_mm: expected positive car depths")
    if has_elevator is None or depth is None or corner is None or location not in {"single", "multi_single_side", "multi_double_side"}:
        return verdict(Status.REVIEW, "MISSING_ELEVATOR_LAYOUT_EVIDENCE")
    passed = "ELEVATOR_LOBBY_DEPTH_COMPLIANT"
    lower_reason = "ELEVATOR_LOBBY_BELOW_MINIMUM"
    upper = None
    bank_check = None
    if location == "multi_double_side":
        if opposite is None:
            return verdict(Status.REVIEW, "MISSING_OPPOSITE_CAR_DEPTH_B")
        minimum = car + opposite
        if kind == "residential":
            passed, upper = "RES_DOUBLE_SIDE_LOBBY_OK", 3500
        elif kind == "public":
            upper = 4500
    elif kind == "residential":
        minimum = max(car, 1500 if location == "single" else 1800)
    else:
        minimum = car * Decimal("1.5")
        if kind == "public":
            if location == "multi_single_side":
                if cars is None:
                    return verdict(Status.REVIEW, "MISSING_ELEVATOR_BANK_COUNT")
                if cars < 2:
                    raise ValueError("bank_elevator_count: a multiple-car arrangement needs at least two cars")
                if cars > 4:
                    if dispatch is None:
                        return verdict(Status.REVIEW, "MISSING_DESTINATION_DISPATCH_EVIDENCE")
                    bank_check = check("SINGLE_SIDE_ELEVATOR_BANK_EXCEEDS_4", "bank_elevator_count", cars, "<=", 4,
                                       clause="GB 50352-2019@2019#6.9.1(4)") if not dispatch else None
                minimum = max(minimum, 2400 if cars == 4 else 2000)
                if cars == 4:
                    lower_reason = "PUBLIC_4_CAR_LOBBY_BELOW_2400" if minimum == 2400 else lower_reason
            else:
                minimum = max(minimum, 1800)
    upper_reason = "RES_DOUBLE_SIDE_LOBBY_EXCEEDS_MAX" if kind == "residential" else "PUBLIC_DOUBLE_SIDE_LOBBY_EXCEEDS_MAX"
    return evaluate_checks(
        passed, check("ELEVATOR_CORNER_ADJACENT_FORBIDDEN", "corner_adjacent_layout", corner, "==", False,
                      clause="GB 50352-2019@2019#6.9.1(8)"),
        bank_check, check(lower_reason, "lobby_depth_mm", depth, ">=", minimum),
        check(upper_reason, "lobby_depth_mm", depth, "<", upper) if upper is not None else None,
    )


def civil_handrails_and_children_protection(rule: dict, context: dict) -> dict:
    measurement = rule["measurement"]
    flows = count_value(context, "crowd_flow_count", minimum=1)
    sides = count_value(context, "handrail_sides_count")
    middle = context_flag(context, "has_middle_handrail")
    children = context_flag(context, "is_children_venue")
    climb = context_flag(context, "anti_climb_design")
    protection = context_flag(context, "fall_protection_present")
    incline, length, horizontal, gap, well = distances(
        context, "inclined_handrail_height_mm", "horizontal_railing_length_mm", "horizontal_railing_height_mm",
        "vertical_bar_clear_gap_mm", "stairwell_clear_width_mm",
    )
    evidence = missing_evidence("MISSING_HANDRAIL_EVIDENCE", building_subtype=context_label(context, "building_subtype"),
                                crowd_flow_count=flows, handrail_sides_count=sides, inclined_handrail_height_mm=incline,
                                horizontal_railing_length_mm=length, is_children_venue=children)
    if evidence:
        return evidence
    if flows >= 4 and middle is None:
        return verdict(Status.REVIEW, "MISSING_MIDDLE_HANDRAIL_EVIDENCE")
    raised = length > measurement["horizontal_railing_trigger_length_mm"]
    if raised and horizontal is None:
        return verdict(Status.REVIEW, "MISSING_HORIZONTAL_RAILING_HEIGHT")
    if children and (climb is None or gap is None or well is None):
        return verdict(Status.REVIEW, "MISSING_CHILDREN_STAIR_PROTECTION_EVIDENCE")
    guard = children and well > measurement["children_stairwell_trigger_width_mm"]
    if guard and protection is None:
        return verdict(Status.REVIEW, "MISSING_CHILDREN_STAIRWELL_PROTECTION_EVIDENCE")
    base = "GB 50352-2019@2019#"
    child_reason = "CHILDREN_BALUSTER_OR_WELL_FAIL"
    return evaluate_checks(
        "CHILDREN_STAIR_PROTECTION_OK" if children else "STAIR_HANDRAIL_AND_GUARD_COMPLIANT",
        check("THREE_FLOW_MISSING_BOTH_HANDRAILS" if flows >= 3 else "MISSING_STAIR_SIDE_HANDRAIL",
              "handrail_sides_count", sides, ">=", 2 if flows >= 3 else 1, clause=base + "6.8.7"),
        check("FOUR_FLOW_MISSING_MIDDLE_HANDRAIL", "has_middle_handrail", middle, "==", True,
              clause=base + "6.8.7") if flows >= 4 else None,
        check("INCLINED_HANDRAIL_BELOW_900", "inclined_handrail_height_mm", incline, ">=",
              measurement["inclined_handrail_min_height_mm"]),
        check("HORIZONTAL_RAILING_BELOW_1050", "horizontal_railing_height_mm", horizontal, ">=",
              measurement["horizontal_railing_min_height_mm"]) if raised else None,
        check(child_reason, "anti_climb_design", climb, "==", True, clause=base + "6.8.9") if children else None,
        check(child_reason, "vertical_bar_clear_gap_mm", gap, "<=", measurement["children_baluster_max_clear_gap_mm"],
              clause=base + "6.8.9") if children else None,
        check(child_reason, "fall_protection_present", protection, "==", True, clause=base + "6.8.9") if guard else None,
    )


def civil_steps_and_ramp(rule: dict, context: dict) -> dict:
    kind = context_label(context, "element_type") or context_label(context, "element_types")
    location = context_label(context, "location")
    ramp = kind == "pedestrian_ramp"
    accessible = context_flag(context, "is_wheelchair_accessible") if ramp else False
    slope = area_ratio(context, "ramp_slope_ratio") if ramp else None
    rise, = distances(context, "total_height_mm")
    if ramp and accessible:
        return verdict(Status.REVIEW, "PENDING_SOURCE_VERIFICATION_GB55019_RAMP",
                       linked_rule_ids=["ACC-RAMP-001"])
    if ramp and accessible is None:
        return verdict(Status.REVIEW, "MISSING_WHEELCHAIR_APPLICABILITY")
    non_slip = context_flag(context, "has_anti_slip")
    exposed = context_flag(context, "has_open_drop_side")
    guard = context_flag(context, "has_open_drop_guard")
    if location not in {"indoor", "outdoor"} or non_slip is None or rise is None:
        return verdict(Status.REVIEW, "MISSING_STEP_OR_RAMP_EVIDENCE")
    indoor = location == "indoor"
    limits = rule["measurement"]
    needs_guard = rise > limits["open_drop_guard_trigger_height_mm"] and exposed is not False
    if needs_guard and guard is None:
        return verdict(Status.REVIEW, "MISSING_OPEN_DROP_GUARD_EVIDENCE")
    base = "GB 50352-2019@2019#6.7."
    core = base + ("2" if ramp else "1")
    checks = [
        check("MISSING_STEP_OR_RAMP_ANTI_SLIP", "has_anti_slip", non_slip, "==", True, clause=core + "(3)"),
        check("MISSING_OPEN_DROP_GUARD", "has_open_drop_guard", guard, "==", True,
              clause=core + "(4)") if needs_guard else None,
    ]
    if ramp:
        length, = distances(context, "ramp_horizontal_length_mm")
        landing = context_flag(context, "has_rest_landing")
        if slope is None or (indoor and length is None):
            return verdict(Status.REVIEW, "MISSING_RAMP_GEOMETRY")
        needs_landing = indoor and length > limits["indoor_ramp_landing_trigger_length_mm"]
        if needs_landing and landing is None:
            return verdict(Status.REVIEW, "MISSING_RAMP_LANDING_EVIDENCE")
        limit = limits["indoor_ramp_max_slope_ratio" if indoor else "outdoor_ramp_max_slope_ratio"]
        checks.extend((
            check("RAMP_SLOPE_AND_LANDING_FAIL", "ramp_slope_ratio", slope, "<=", Decimal(str(limit)), clause=core + "(1)"),
            check("RAMP_SLOPE_AND_LANDING_FAIL", "has_rest_landing", landing, "==", True,
                  clause=core + "(2)") if needs_landing else None,
        ))
        return evaluate_checks("RAMP_COMPLIANT", *checks)
    subtype = context_label(context, "building_subtype")
    public = context_flag(context, "is_public_building")
    if public is None:
        if subtype is None:
            return verdict(Status.REVIEW, "MISSING_STEP_BUILDING_SUBTYPE")
        public = subtype not in {"residential", "residential_in_unit"}
    count = count_value(context, "step_count")
    tread, riser = distances(context, "step_tread_mm", "step_riser_mm")
    if (indoor and count is None) or (public and (tread is None or riser is None)):
        return verdict(Status.REVIEW, "MISSING_STEP_GEOMETRY")
    if indoor:
        checks.append(check("INDOOR_SINGLE_STEP_FORBIDDEN", "step_count", count,
                            ">=", limits["indoor_step_min_count"], clause=core + "(2)"))
    if public:
        minimum, maximum = limits["public_step_riser_range_mm"]
        checks.extend((
            check("PUBLIC_STEP_TREAD_BELOW_300", "step_tread_mm", tread, ">=", limits["public_step_min_tread_mm"]),
            check("PUBLIC_STEP_RISER_OUTSIDE_100_TO_150", "step_riser_mm", riser, ">=", minimum),
            check("PUBLIC_STEP_RISER_OUTSIDE_100_TO_150", "step_riser_mm", riser, "<=", maximum),
        ))
    return evaluate_checks("STEP_COMPLIANT", *checks)


def stair_construction_detail(rule: dict, context: dict) -> dict:
    if context_label(context, "check_mode") == "glass_balustrade_thickness_check":
        return verdict(Status.REVIEW, "PENDING_SOURCE_VERIFICATION_GLASS_BALUSTRADE")
    subtype = context_label(context, "building_subtype")
    wall = context_flag(context, "has_wall_handrail")
    anchor = context_flag(context, "post_anchor_designed_per_gb55001")
    anti_slip = context_flag(context, "has_tread_anti_slip")
    vision = context_flag(context, "is_visually_impaired_primary_stair")
    metal = context_flag(context, "uses_metal_nosing_angle")
    has_bars = context_flag(context, "has_vertical_balusters")
    clearance, grip, protrusion, anchor_spacing, bar_gap = distances(
        context, "wall_handrail_clearance_mm", "handrail_grip_width_mm", "anti_slip_protrusion_mm",
        "nosing_anchor_spacing_mm", "vertical_bar_clear_gap_mm",
    )
    load = decimal_value(context.get("horizontal_design_load_kN_per_m"), "horizontal_design_load_kN_per_m", unit="kN/m")
    if anchor is None:
        return verdict(Status.REVIEW, "MISSING_POST_ANCHOR_EVIDENCE")
    gap = missing_evidence("MISSING_STAIR_CONSTRUCTION_EVIDENCE", building_subtype=subtype, has_wall_handrail=wall,
                           handrail_grip_width_mm=grip, horizontal_design_load_kN_per_m=load,
                           has_tread_anti_slip=anti_slip, is_visually_impaired_primary_stair=vision,
                           uses_metal_nosing_angle=metal)
    if gap:
        return gap
    if grip == 0:
        raise ValueError("handrail_grip_width_mm: expected a positive width")
    kindergarten = subtype in {"kindergarten", "nursery", "nursery_kindergarten"}
    requires_bars = has_bars is True or (kindergarten and has_bars is not False)
    conditional = (
        (wall, clearance, "MISSING_WALL_HANDRAIL_CLEARANCE"),
        (vision, protrusion, "MISSING_ACCESSIBLE_ANTI_SLIP_PROTRUSION"),
        (metal, anchor_spacing, "MISSING_NOSING_ANCHOR_SPACING"),
        (requires_bars, bar_gap, "MISSING_BALUSTER_CLEAR_GAP"),
    )
    for required, value, reason in conditional:
        if required and value is None:
            return verdict(Status.REVIEW, reason)
    m = rule["measurement"]
    elderly = subtype in {"elderly_care", "elderly_residential", "elderly_public"}
    school = (subtype in {"school", "primary_school", "secondary_school", "high_school", "college", "dormitory",
                          "school_or_dormitory"} or subtype.endswith("_dormitory"))
    grip_min, grip_max = m["elderly_handrail_grip_range_mm"] if elderly else (0, m["handrail_max_grip_width_mm"])
    load_min = m["min_horizontal_load_kN_per_m"]["school_or_dormitory" if school else "general"]
    name = "22J403-1@2022#"
    school_reason = "SCHOOL_LOAD_OR_NOSING_ANCHOR_FAIL" if school else "HORIZONTAL_LOAD_OR_NOSING_ANCHOR_FAIL"
    return evaluate_checks(
        "VISUALLY_IMPAIRED_FLUSH_ANTI_SLIP_OK" if vision else "STAIR_DETAIL_CONSTRUCTION_COMPLIANT",
        check("WALL_HANDRAIL_CLEARANCE_BELOW_40", "wall_handrail_clearance_mm", clearance, ">=",
              m["wall_handrail_min_clearance_mm"]) if wall else None,
        check("HANDRAIL_GRIP_OUTSIDE_LIMIT", "handrail_grip_width_mm", grip, ">=", grip_min),
        check("HANDRAIL_GRIP_OUTSIDE_LIMIT", "handrail_grip_width_mm", grip, "<=", grip_max),
        check(school_reason, "horizontal_design_load_kN_per_m", load, ">=", Decimal(str(load_min)), clause=name + "1-5(3.3)"),
        check("POST_ANCHOR_DESIGN_NOT_VERIFIED", "post_anchor_designed_per_gb55001", anchor, "==", True),
        check("MISSING_TREAD_ANTI_SLIP", "has_tread_anti_slip", anti_slip, "==", True, clause=name + "5-1(3.3)"),
        check("VISUALLY_IMPAIRED_ANTI_SLIP_PROTRUDING", "anti_slip_protrusion_mm", protrusion, "==",
              m["visually_impaired_max_strip_protrusion_mm"], clause=name + "5-7(注3)") if vision else None,
        check(school_reason, "nosing_anchor_spacing_mm", anchor_spacing, "<=",
              m["nosing_angle_anchor_max_spacing_mm"], clause=name + "5-1(3.3)") if metal else None,
        check("STAIR_BALUSTER_GAP_OUTSIDE_LIMIT", "vertical_bar_clear_gap_mm", bar_gap, ">=",
              m["baluster_min_gap_mm"], clause=name + "1-6") if bar_gap is not None else None,
        check("STAIR_BALUSTER_GAP_OUTSIDE_LIMIT", "vertical_bar_clear_gap_mm", bar_gap, "<=",
              m["baluster_max_gap_kindergarten_mm" if kindergarten else "baluster_max_gap_general_mm"],
              clause=name + "1-6") if bar_gap is not None else None,
    )


def metric_values(context: dict, unit: str, *fields: str) -> tuple:
    return tuple(decimal_value(context.get(field), field, unit=unit) for field in fields)


def fire_lane_geometry(rule: dict, context: dict) -> dict:
    kind = context_label(context, "lane_type") or context_label(context, "lane_types")
    width, height, wall, turn_x, turn_y = metric_values(
        context, "m", "clear_width_m", "clear_height_m", "distance_to_wall_m", "turnaround_side_x_m", "turnaround_side_y_m",
    )
    slope = decimal_value(context.get("slope_pct"), "slope_pct", unit="%")
    obstacle = context_flag(context, "has_obstacles_between_lane_and_wall")
    load = context_flag(context, "heavy_truck_load_bearing")
    connections = count_value(context, "loop_connection_count")
    turn_class = context_label(context, "turnaround_class")
    if load is None:
        return verdict(Status.REVIEW, "MISSING_HEAVY_TRUCK_LOAD_EVIDENCE")
    gap = missing_evidence("MISSING_FIRE_LANE_GEOMETRY", clear_width_m=width, clear_height_m=height,
                           has_obstacles_between_lane_and_wall=obstacle, slope_pct=slope)
    if gap:
        return gap
    portal = kind == "through_building_portal_lane"
    if not portal and wall is None:
        return verdict(Status.REVIEW, "MISSING_FIRE_LANE_EDGE_TO_WALL_DISTANCE")
    if kind == "loop_fire_lane" and connections is None:
        return verdict(Status.REVIEW, "MISSING_LOOP_CONNECTION_COUNT")
    m = rule["measurement"]
    base = "18J811-1@2018#7.1."
    passed = "FIRE_LANE_COMPLIANT"
    checks = [
        check("FIRE_LANE_CLEAR_WIDTH_BELOW_4M", "clear_width_m", width, ">=", m["min_clear_width_m"], clause=base + "8(1)"),
        check("FIRE_LANE_CLEAR_HEIGHT_BELOW_4M", "clear_height_m", height, ">=", m["min_clear_height_m"], clause=base + "8(1)"),
        check("FIRE_LANE_OBSTACLE_AND_SLOPE_FAIL", "has_obstacles_between_lane_and_wall", obstacle,
              "==", False, clause=base + "8(3)"),
        check("FIRE_LANE_OBSTACLE_AND_SLOPE_FAIL", "slope_pct", slope, "<=", m["recommended_max_slope_pct"], clause=base + "8(5)"),
        check("FIRE_LANE_LOAD_BEARING_INSUFFICIENT", "heavy_truck_load_bearing", load, "==", True, clause=base + "9"),
    ]
    if not portal:
        checks.append(check("FIRE_LANE_EDGE_DISTANCE_BELOW_5M", "distance_to_wall_m", wall, ">=",
                            m["recommended_min_distance_to_wall_m"], clause=base + "8(4)"))
    if kind == "loop_fire_lane":
        checks.append(check("FIRE_LANE_LOOP_CONNECTIONS_BELOW_2", "loop_connection_count", connections, ">=",
                            m["loop_min_connections"], clause=base + "9"))
    elif kind == "dead_end_fire_lane":
        limit = m["dead_end_turnaround_min_side_m"].get(turn_class)
        if limit is None or turn_x is None or turn_y is None:
            return verdict(Status.REVIEW, "MISSING_FIRE_LANE_TURNAROUND_EVIDENCE")
        names = {"high_rise": "HIGH_RISE", "heavy_fire_truck": "HEAVY_FIRE_TRUCK", "general": "GENERAL"}
        minimum = int(limit)
        reason = f"{names[turn_class]}_TURNAROUND_BELOW_{minimum}X{minimum}"
        passed = "DEAD_END_HIGH_RISE_TURNAROUND_OK" if turn_class == "high_rise" else "DEAD_END_TURNAROUND_OK"
        checks.extend((check(reason, "turnaround_side_x_m", turn_x, ">=", limit, clause=base + "9"),
                       check(reason, "turnaround_side_y_m", turn_y, ">=", limit, clause=base + "9")))
    return evaluate_checks(passed, *checks)


def fire_rescue_access(rule: dict, context: dict) -> dict:
    mode = context_label(context, "check_mode") or context_label(context, "check_modes")
    m = rule["measurement"]
    if mode == "fire_rescue_window":
        height, width, sill, spacing = metric_values(
            context, "m", "window_clear_height_m", "window_clear_width_m", "window_sill_height_m", "window_spacing_m",
        )
        count = count_value(context, "window_count_per_zone")
        marked = context_flag(context, "window_breakable_and_marked")
        if height is None or width is None:
            return verdict(Status.REVIEW, "MISSING_RESCUE_WINDOW_CLEAR_SIZE")
        if sill is None or spacing is None or count is None or marked is None:
            return verdict(Status.REVIEW, "MISSING_RESCUE_WINDOW_EVIDENCE")
        reason = "RESCUE_WINDOW_CLEAR_WIDTH_OR_SPACING_FAIL"
        return evaluate_checks(
            "FIRE_RESCUE_WINDOW_COMPLIANT",
            check(reason, "window_clear_height_m", height, ">=", m["rescue_window_min_clear_height_m"]),
            check(reason, "window_clear_width_m", width, ">=", m["rescue_window_min_clear_width_m"]),
            check("RESCUE_WINDOW_SILL_ABOVE_LIMIT", "window_sill_height_m", sill, "<=",
                  Decimal(str(m["rescue_window_max_sill_m"]))),
            check(reason, "window_spacing_m", spacing, "<=", m["rescue_window_max_spacing_m"]),
            check("RESCUE_WINDOW_COUNT_BELOW_MINIMUM", "window_count_per_zone", count, ">=", m["rescue_window_min_count_per_zone"]),
            check("RESCUE_WINDOW_NOT_BREAKABLE_OR_MARKED", "window_breakable_and_marked", marked, "==", True),
        )

    high_rise = context_flag(context, "is_high_rise")
    building_height, length, width, podium, distance, segment_gap = metric_values(
        context, "m", "building_height_m", "pad_length_m", "pad_width_m", "podium_depth_m",
        "pad_distance_to_wall_m", "segment_gap_m",
    )
    slope = decimal_value(context.get("pad_slope_pct"), "pad_slope_pct", unit="%")
    obstacle = context_flag(context, "has_obstacles_or_garage_exit_between_pad_and_wall")
    segmented = context_flag(context, "is_segmented")
    if high_rise is False:
        return verdict(Status.NA, "NON_HIGH_RISE_NO_LADDER_PAD_REQUIRED")
    gap = missing_evidence("MISSING_LADDER_PAD_EVIDENCE", is_high_rise=high_rise, building_height_m=building_height,
                           pad_length_m=length, pad_width_m=width, podium_depth_m=podium,
                           pad_distance_to_wall_m=distance, pad_slope_pct=slope,
                           has_obstacles_or_garage_exit_between_pad_and_wall=obstacle, is_segmented=segmented)
    if gap:
        return gap
    over_50 = building_height > 50
    difficult = context_flag(context, "continuous_pad_layout_difficult")
    length_verified = context_flag(context, "total_pad_length_meets_required_frontage")
    if segmented and not over_50 and (segment_gap is None or difficult is None or length_verified is None):
        return verdict(Status.REVIEW, "MISSING_SEGMENTED_LADDER_PAD_EVIDENCE")
    clause = "18J811-1@2018#7.2."
    length_limit = m["pad_min_length_m"]["height_gt_50m" if over_50 else "height_le_50m"]
    low, high = m["pad_distance_to_wall_range_m"]
    reason = "PAD_LENGTH_AND_DISTANCE_FAIL"
    checks = [
        check(reason, "pad_length_m", length, ">=", length_limit, clause=clause + "2(2)"),
        check(reason, "pad_distance_to_wall_m", distance, ">=", low, clause=clause + "2(4)"),
        check(reason, "pad_distance_to_wall_m", distance, "<=", high, clause=clause + "2(4)"),
        check("PAD_WIDTH_BELOW_10M", "pad_width_m", width, ">=", m["pad_min_width_m"], clause=clause + "2(2)"),
        check("PAD_PODIUM_DEPTH_EXCEEDS_4M", "podium_depth_m", podium, "<=", m["podium_max_depth_m"], clause=clause + "1"),
        check("PAD_SLOPE_EXCEEDS_3_PERCENT", "pad_slope_pct", slope, "<=", m["pad_max_slope_pct"], clause=clause + "2(4)"),
        check("PAD_OBSTACLE_OR_GARAGE_EXIT_FORBIDDEN", "has_obstacles_or_garage_exit_between_pad_and_wall",
              obstacle, "==", False, clause=clause + "2(1)"),
    ]
    if over_50:
        checks.append(check("PAD_SEGMENTED_ABOVE_50M", "is_segmented", segmented, "==", False, clause=clause + "1"))
    elif segmented:
        checks.extend((
            check("PAD_SEGMENT_GAP_EXCEEDS_30M", "segment_gap_m", segment_gap, "<=", m["segmented_pad_max_gap_m"],
                  clause=clause + "1"),
            check("PAD_SEGMENTATION_JUSTIFICATION_MISSING", "continuous_pad_layout_difficult", difficult, "==", True,
                  clause=clause + "1"),
            check("PAD_SEGMENTED_FRONTAGE_INSUFFICIENT", "total_pad_length_meets_required_frontage", length_verified,
                  "==", True, clause=clause + "1"),
        ))
    return evaluate_checks("LADDER_TRUCK_PAD_COMPLIANT", *checks)


def fire_elevator_required(rule: dict, context: dict, kind: str) -> bool | None:
    height, depth = metric_values(context, "m", "building_height_m", "underground_depth_m")
    parent_trigger = context_flag(context, "has_underground_trigger")
    limits = rule["measurement"]["trigger_thresholds"]
    if parent_trigger or kind == "public_class_1":
        return True
    if kind == "residential":
        return None if height is None else height > limits["residential_height_gt_m"]
    if kind == "public_class_2":
        return None if height is None else height > limits["public_class_2_height_gt_m"]
    area = positive_area(context, "total_area_m2")
    if kind == "elderly_care":
        floor_count = count_value(context, "floors", minimum=1)
        minimum, minimum_area = limits["elderly_care_floors_ge_and_area_gt_m2"]
        return None if floor_count is None or area is None else floor_count >= minimum and area > minimum_area
    minimum_depth, minimum_area = limits["other_underground_depth_gt_m_and_area_gt_m2"]
    return None if depth is None or area is None else depth > minimum_depth and area > minimum_area


def fire_elevator_design(rule: dict, context: dict) -> dict:
    kind = context_label(context, "building_type") or context_label(context, "building_types")
    required = fire_elevator_required(rule, context, kind)
    if required is None:
        return verdict(Status.REVIEW, "MISSING_FIRE_ELEVATOR_TRIGGER_EVIDENCE")
    if required is False:
        return verdict(Status.NA, "BELOW_FIRE_ELEVATOR_HEIGHT_THRESHOLD" if kind in {"residential", "public_class_2"}
                       else "FIRE_ELEVATOR_TRIGGER_NOT_MET")
    present = context_flag(context, "has_fire_elevator_per_zone")
    if present is None:
        return verdict(Status.REVIEW, "MISSING_FIRE_ELEVATOR_PER_ZONE_EVIDENCE")
    if present is False:
        return evaluate_checks("FIRE_ELEVATOR_COMPLIANT",
                               check("MISSING_REQUIRED_FIRE_ELEVATOR", "has_fire_elevator_per_zone", present, "==", True))
    stops = context_flag(context, "stops_every_floor")
    fittings = context_flag(context, "waterproof_firefighter_switch_noncombustible_intercom_ok")
    load = decimal_value(context.get("rated_load_kg"), "rated_load_kg", unit="kg")
    runtime = decimal_value(context.get("run_time_1f_to_top_s"), "run_time_1f_to_top_s", unit="s")
    gap = missing_evidence("MISSING_ELEVATOR_PERFORMANCE_SPECS", rated_load_kg=load, run_time_1f_to_top_s=runtime,
                           stops_every_floor=stops, waterproof_firefighter_switch_noncombustible_intercom_ok=fittings)
    if gap:
        return gap
    m = rule["measurement"]
    base = "18J811-1@2018#7.3."
    special_location = context_label(context, "fire_elevator_location")
    exempt = special_location in {"warehouse_corridor", "cold_storage_passage", "grain_silo_work_tower"}
    checks = []
    if not exempt:
        room = context_label(context, "anteroom_type")
        door = context_label(context, "anteroom_door_type")
        area = positive_area(context, "anteroom_usable_area_m2")
        side, corridor = metric_values(context, "m", "anteroom_short_side_m", "ground_floor_corridor_length_m")
        direct = context_flag(context, "ground_floor_direct_to_outdoors")
        minimum = m["anteroom_min_usable_area_m2"].get(room)
        if minimum is None or area is None or side is None or door is None or (direct is False and corridor is None):
            return verdict(Status.REVIEW, "MISSING_FIRE_ELEVATOR_ANTEROOM_EVIDENCE")
        reason = ("SCISSOR_SHARED_ANTEROOM_BELOW_12M2" if room == "shared_residential_scissor_stair"
                  else "FIRE_ELEVATOR_ANTEROOM_AREA_BELOW_MINIMUM")
        checks.extend((
            check(reason, "anteroom_usable_area_m2", area, ">=", minimum, clause=base + "5"),
            check("ANTEROOM_SHORT_SIDE_AND_SHUTTER_FAIL", "anteroom_short_side_m", side, ">=",
                  Decimal(str(m["anteroom_min_short_side_m"])), clause=base + "5"),
            check("ANTEROOM_SHORT_SIDE_AND_SHUTTER_FAIL", "anteroom_door_type", door, "==", "FM_yi",
                  clause=base + "5") if door not in {"FM_yi", "FM乙"} else None,
            check("FIRE_ELEVATOR_L0_OUTDOOR_CORRIDOR_ABOVE_30M", "ground_floor_corridor_length_m", corridor, "<=",
                  m["ground_floor_corridor_max_length_m"], clause=base + "5") if direct is False else None,
        ))
    passed = "ELDERLY_CARE_FIRE_ELEVATOR_OK" if kind == "elderly_care" else "FIRE_ELEVATOR_COMPLIANT"
    return evaluate_checks(
        passed, *checks,
        check("FIRE_ELEVATOR_MUST_STOP_EVERY_FLOOR", "stops_every_floor", stops, "==", True, clause=base + "8"),
        check("FIRE_ELEVATOR_LOAD_OR_TIME_FAIL", "rated_load_kg", load, ">=", m["min_rated_load_kg"], clause=base + "8"),
        check("FIRE_ELEVATOR_LOAD_OR_TIME_FAIL", "run_time_1f_to_top_s", runtime, "<=", m["max_run_time_s"], clause=base + "8"),
        check("FIRE_ELEVATOR_REQUIRED_FITTINGS_MISSING", "waterproof_firefighter_switch_noncombustible_intercom_ok",
              fittings, "==", True, clause=base + "8"),
    )


def residential_sunlight(context: dict) -> dict:
    redevelopment = context_flag(context, "is_redevelopment")
    zone = context_label(context, "climate_zone")
    day = context_label(context, "standard_day")
    people, = metric_values(context, "10,000 people", "population_10k")
    hours, = metric_values(context, "h", "sunlight_hours")
    if redevelopment is None:
        return verdict(Status.REVIEW, "MISSING_REDEVELOPMENT_STATUS")
    if redevelopment:
        required_day, minimum = "dahan", 1
    else:
        zones = {"Ⅰ": "I", "Ⅱ": "II", "Ⅲ": "III", "Ⅳ": "IV", "Ⅴ": "V", "Ⅵ": "VI", "Ⅶ": "VII"}
        zone = zones.get(zone, zone)
        if zone in {"V", "VI"}:
            required_day, minimum = "winter_solstice", 1
        elif zone in {"I", "II", "III", "IV", "VII"}:
            if people is None:
                return verdict(Status.REVIEW, "MISSING_POPULATION_SCALE_FOR_SUNLIGHT")
            if zone == "IV" and people < 50:
                required_day, minimum = "winter_solstice", 1
            else:
                required_day, minimum = "dahan", 3 if zone == "IV" or people < 50 else 2
        else:
            return verdict(Status.REVIEW, "MISSING_OR_UNVERIFIED_SUNLIGHT_CLIMATE_ZONE")
    if day is None or hours is None:
        return verdict(Status.REVIEW, "MISSING_SUNLIGHT_MEASUREMENT")
    day = {"大寒日": "dahan", "冬至日": "winter_solstice", "dongzhi": "winter_solstice"}.get(day, day)
    if day != required_day:
        return verdict(Status.REVIEW, "SUNLIGHT_STANDARD_DAY_MISMATCH", expected_standard_day=required_day)
    return evaluate_checks("SUNLIGHT_STANDARD_MET", check("SUNLIGHT_HOURS_BELOW_STANDARD", "sunlight_hours", hours,
                                                          ">=", minimum, clause="GB 55038-2025@2025#3.1.2"))


def residential_site_controls(rule: dict, context: dict) -> dict:
    mode = context_label(context, "check_mode") or context_label(context, "check_modes")
    height, = metric_values(context, "m", "building_height_m")
    if mode == "sunlight_standard":
        return residential_sunlight(context)
    m = rule["measurement"]
    base = "GB 55038-2025@2025#"
    if mode == "height_control":
        density = context_label(context, "layout_density")
        story = context_label(context, "story_class")
        tables = {"standard": m["height_max_m_standard"], "high_density": m["height_max_m_high_density"]}
        maximum = tables.get(density, {}).get(story)
        if maximum is None or height is None:
            return verdict(Status.REVIEW, "MISSING_HEIGHT_CONTROL_CLASSIFICATION_OR_EVIDENCE")
        return evaluate_checks("RES_HEIGHT_WITHIN_CONTROL_LIMIT",
                               check(f"RES_HEIGHT_EXCEEDS_{int(maximum)}M_LIMIT", "building_height_m", height,
                                     "<=", maximum, clause=base + "3.1.1"))
    if mode == "road_setback":
        setback, = metric_values(context, "m", "setback_m")
        road = context_label(context, "road_type")
        wall = context_label(context, "wall_relation")
        if height is None:
            return verdict(Status.REVIEW, "MISSING_BUILDING_HEIGHT_FOR_SETBACK")
        if height <= 10:
            return verdict(Status.NA, "HEIGHT_LE_10M_SETBACK_NA")
        limit = m["road_setback_min_m"].get(road, {}).get(wall)
        if limit is None or setback is None:
            return verdict(Status.REVIEW, "MISSING_ROAD_SETBACK_EVIDENCE")
        datum = context_label(context, "setback_measurement_basis")
        expected = "urban_road_redline" if road == "urban_road" else "internal_road_edge"
        if datum is not None and datum != expected:
            return verdict(Status.REVIEW, "UNVERIFIED_ROAD_SETBACK_MEASUREMENT_BASIS", expected_measurement_basis=expected)
        return evaluate_checks("ROAD_SETBACK_COMPLIANT",
                               check("ROAD_SETBACK_BELOW_MINIMUM", "setback_m", setback, ">=", Decimal(str(limit)),
                                     clause=base + "3.2.6"))

    area, = metric_values(context, "m²/person", "green_per_capita_m2")
    width, = metric_values(context, "m", "green_width_m")
    shadow = area_ratio(context, "outside_shadow_ratio")
    redevelopment = context_flag(context, "is_redevelopment")
    activity = context_flag(context, "has_elderly_and_children_activity_area")
    gap = missing_evidence("MISSING_CENTRALIZED_GREEN_EVIDENCE", is_redevelopment=redevelopment,
                           green_per_capita_m2=area, green_width_m=width, outside_shadow_ratio=shadow,
                           has_elderly_and_children_activity_area=activity)
    if gap:
        return gap
    limits = m["centralized_green_min"]
    limit = Decimal(str(limits["redevelopment_per_capita_m2" if redevelopment else "new_area_per_capita_m2"]))
    reason = "CENTRALIZED_GREEN_BELOW_MIN"
    clause = base + "3.2.2"
    return evaluate_checks(
        "CENTRALIZED_GREEN_COMPLIANT",
        check(reason, "green_per_capita_m2", area, ">=", limit, clause=clause),
        check(reason, "green_width_m", width, ">=", limits["min_width_m"], clause=clause),
        check(reason, "outside_shadow_ratio", shadow, ">=", Decimal(str(1 / 3)), clause=clause),
        check(reason, "has_elderly_and_children_activity_area", activity, "==", True, clause=clause),
    )


def detail_drawing_completeness(rule: dict, context: dict) -> dict:
    kind = context_label(context, "detail_type") or context_label(context, "detail_types")
    context_label(context, "scale")
    if kind == "wall_section":
        fields = ("has_construction_layers_and_thickness", "has_energy_saving_details_and_materials", "has_key_envelope_nodes")
        passed, reason, missing, clause = ("WALL_SECTION_DETAIL_COMPLETE", "WALL_SECTION_DETAIL_INCOMPLETE",
                                          "MISSING_WALL_SECTION_DETAIL_EVIDENCE", "4.4.2")
    elif kind == "stair_detail":
        fields = ("uses_finished_surface_dimensions", "has_axis_and_wall_thickness",
                  "has_flights_landings_steps_elevations", "has_up_down_and_finish_indices")
        passed, reason, missing, clause = ("STAIR_DETAIL_COMPLETE", "STAIR_DETAIL_MISSING_FINISHED_DIMS_OR_STEPS",
                                          "MISSING_STAIR_DETAIL_EVIDENCE", "4.4.3")
    else:
        fire = context_flag(context, "is_fire_elevator")
        if fire is None:
            return verdict(Status.REVIEW, "MISSING_ELEVATOR_DETAIL_EVIDENCE", missing_fields=["is_fire_elevator"])
        fields = ("has_shaft_and_machineroom_plan_openings", "has_hall_door_elevation_and_opening",
                  "has_pit_and_floor_height_section", "has_hoist_hook_load_and_rail_embeds",
                  "has_final_vendor_confirmation_note")
        if fire:
            fields += ("has_fire_pit_drainage_and_sump",)
        passed = "FIRE_ELEVATOR_DETAIL_COMPLETE" if fire else "ELEVATOR_DETAIL_COMPLETE"
        reason, missing, clause = "ELEVATOR_DETAIL_MISSING_HOOK_SUMP_OR_NOTE", "MISSING_ELEVATOR_DETAIL_EVIDENCE", "4.4.4"
    flags = flag_evidence(context, *fields)
    gap = missing_evidence(missing, **flags)
    if gap:
        return gap
    return evaluate_checks(passed, *(check(reason, field, value, "==", True, clause=f"09J801@2009#{clause}")
                                     for field, value in flags.items()))


def site_drawing_completeness(rule: dict, context: dict) -> dict:
    mode = context_label(context, "check_mode")
    if mode == "numeric_fire_separation_distance":
        metric_values(context, "m", "measured_distance_m")
        return verdict(Status.REVIEW, "PENDING_SOURCE_VERIFICATION_FIRE_SEPARATION")
    if mode != "site_cd_completeness" and not (
        mode is None and context_label(context, "drawing_type") == "site_plan_and_vertical_grading"
    ):
        return verdict(Status.REVIEW, "MISSING_OR_UNVERIFIED_SITE_DRAWING_CHECK_MODE")
    fields = {
        "has_survey_grid_xy_and_3dec_redline_coords": ("MISSING_COORDS_OR_ABSOLUTE_ELEVATION", "3.2.2"),
        "has_building_axis_intersection_coords_and_spacing_check": ("MISSING_COORDS_OR_ABSOLUTE_ELEVATION", "4.2.4"),
        "has_datum_system_and_zero_absolute_elevation": ("MISSING_COORDS_OR_ABSOLUTE_ELEVATION", "3.2.3"),
        "uses_absolute_elevation_or_has_conversion_note": ("MISSING_COORDS_OR_ABSOLUTE_ELEVATION", "3.3.9"),
        "has_road_key_elevations_slope_length_and_curb": ("MISSING_ROAD_SLOPE_OR_FIRE_LANE_LABEL", "4.2.5"),
        "has_fire_lane_and_rescue_pad_labeled_if_applicable": ("MISSING_ROAD_SLOPE_OR_FIRE_LANE_LABEL", "4.2.4"),
    }
    flags = flag_evidence(context, *fields)
    adjacent = context_flag(context, "involves_adjacent_fire_spacing_or_sunlight")
    elevations = context_flag(context, "has_adjacent_building_height_and_elevations_if_involved")
    gap = missing_evidence("MISSING_SITE_CD_EVIDENCE", involves_adjacent_fire_spacing_or_sunlight=adjacent, **flags)
    if gap:
        return gap
    if adjacent and elevations is None:
        return verdict(Status.REVIEW, "MISSING_ADJACENT_BLDG_ELEVATION_EVIDENCE")
    return evaluate_checks(
        "SITE_CD_DEPTH_COMPLETE",
        *(check(reason, field, flags[field], "==", True, clause=f"24J804@2024#{clause}")
          for field, (reason, clause) in fields.items()),
        check("MISSING_ADJACENT_BLDG_ELEVATIONS", "has_adjacent_building_height_and_elevations_if_involved",
              elevations, "==", True, clause="24J804@2024#4.2.4") if adjacent else None,
    )


def mechanical_coordination(rule: dict, context: dict) -> dict:
    phase = context_label(context, "coordination_phase") or context_label(context, "coordination_stage")
    fields = {
        "loads_thickness_and_struct_elevations_synced": "LOAD_THICKNESS_OR_STRUCT_ELEVATION_MISMATCH",
        "openings_and_sealing_synced": "MISSING_OPENINGS_SEALING_OR_SHAFT_COORD",
        "mep_shafts_and_fire_req_synced": "MISSING_OPENINGS_SEALING_OR_SHAFT_COORD",
        "waterproofing_and_slab_drop_diff_synced": "WATERPROOFING_OR_SLAB_DROP_MISMATCH",
    }
    flags = flag_evidence(context, *fields)
    direct = context_flag(context, "mep_loads_sent_directly_to_structure")
    if flags["loads_thickness_and_struct_elevations_synced"] is None:
        return verdict(Status.REVIEW, "MISSING_STRUCT_SLAB_ELEVATION_FEEDBACK")
    gap = missing_evidence("MISSING_INTERDISCIPLINE_COORD_EVIDENCE", **flags)
    if gap:
        return gap
    return evaluate_checks(
        "THIRD_PHASE_DETAIL_COORD_OK" if phase == "third_phase" else "INTERDISCIPLINE_COORD_COMPLETE",
        *(check(reason, field, flags[field], "==", True) for field, reason in fields.items()),
        check("MEP_LOADS_NOT_DIRECTLY_SENT_TO_STRUCTURE", "mep_loads_sent_directly_to_structure", direct, "==", True,
              clause="05SJ806@2005#4-12(表4.5)") if direct is not None else None,
    )


def audit_evacuation_door(rule: dict, context: dict) -> dict:
    outward = context_flag(context, "is_swing_door_outward")
    auto_only = context_flag(context, "is_auto_or_revolving_only")
    assembly = context_flag(context, "is_assembly_exit")
    joint = context_flag(context, "near_deformation_joint")
    taller = context_flag(context, "fire_door_on_taller_side")
    crosses = context_flag(context, "door_leaf_crosses_joint")
    setback, = distances(context, "no_step_zone_mm")
    if (outward is None or auto_only is None or assembly is None or joint is None
            or (assembly and setback is None) or (joint and (taller is None or crosses is None))):
        return verdict(Status.REVIEW, "MISSING_EVAC_DOOR_AUDIT_EVIDENCE")
    exception = False
    if not outward and not auto_only and not is_class_ab_workshop(context):
        occupants = count_value(context, "room_occupant_count")
        average = decimal_value(context.get("avg_occupants_per_door"), "avg_occupants_per_door", unit="persons/door")
        if occupants is None or average is None:
            return verdict(Status.REVIEW, "MISSING_EVAC_DOOR_SWING_EXCEPTION_EVIDENCE", linked_rule_ids=["FIRE-DOOR-001"])
        exception = occupants <= 60 and average <= 30
    return evaluate_checks(
        "EVAC_DOOR_AND_JOINT_AUDIT_PASS",
        check("EVAC_DOOR_AUTO_ONLY_AND_JOINT_CROSSING", "is_auto_or_revolving_only", auto_only, "==", False,
              clause="GB 50352-2019@2019#6.11.9(4)"),
        check("EVAC_DOOR_INCORRECT_SWING", "is_swing_door_outward", outward, "==", True) if not exception else None,
        check("ASSEMBLY_EXIT_NO_STEP_SETBACK_INSUFFICIENT", "no_step_zone_mm", setback,
              ">=", rule["measurement"]["assembly_exit_no_step_setback_mm"]) if assembly else None,
        check("EVAC_DOOR_FIRE_DOOR_ON_WRONG_SIDE_OF_JOINT", "fire_door_on_taller_side", taller, "==", True)
        if joint else None,
        check("EVAC_DOOR_LEAF_CROSSES_JOINT", "door_leaf_crosses_joint", crosses, "==", False,
              clause="GB 50352-2019@2019#6.11.9(7)") if joint else None,
        linked_rule_ids=["FIRE-DOOR-001", "CIV-DOOR-001"],
    )


def audit_door_swing_collision(context: dict) -> dict:
    sweep = context.get("door_swing_geometry")
    linked = ["FIRE-DOOR-001"]
    if sweep is None:
        return verdict(Status.REVIEW, "MISSING_DOOR_SWING_COLLISION_GEOMETRY", linked_rule_ids=linked)
    if not isinstance(sweep, dict) or not sweep:
        raise ValueError("door_swing_geometry: expected a non-empty object")
    verified = context_flag(sweep, "sweep_verified")
    collision = context_flag(sweep, "collision_detected")
    if verified is not True or collision is None:
        return verdict(Status.REVIEW, "MISSING_DOOR_SWING_COLLISION_GEOMETRY", linked_rule_ids=linked)
    if not collision and context_flag(context, "opens_into_stair_or_evac_corridor") is not False:
        remaining, required = distances(context, "remaining_effective_width_mm_when_fully_open", "required_effective_width_mm")
        if remaining is None or required is None:
            return verdict(Status.REVIEW, "MISSING_DOOR_SWING_CLEARANCE_EVIDENCE", linked_rule_ids=linked)
        return evaluate_checks(
            "DOOR_SWING_COLLISION_CROSS_CHECK_OK",
            check("DOOR_SWING_REDUCES_REQUIRED_CLEARANCE", "remaining_effective_width_mm_when_fully_open",
                  remaining, ">=", required, clause="GB 50352-2019@2019#6.11.9(5)"),
            linked_rule_ids=linked,
        )
    return evaluate_checks("DOOR_SWING_COLLISION_CROSS_CHECK_OK",
                           check("DOOR_SWING_COLLISION_DETECTED", "door_swing_geometry.collision_detected",
                                 collision, "==", False), linked_rule_ids=linked)


def historical_drawing_error_audit(rule: dict, context: dict) -> dict:
    mode = context_label(context, "audit_mode") or context_label(context, "audit_modes")
    m = rule["measurement"]
    if mode == "vertical_elevation_completeness":
        flags = flag_evidence(context, "has_zero_absolute_basis", "has_surrounding_and_building_ground_elevations",
                              "has_garage_and_civil_defense_exit_elevations", "has_drainage_slope_arrows")
        gap = missing_evidence("MISSING_VERTICAL_ELEVATION_AUDIT_EVIDENCE", **flags)
        if gap:
            return gap
        return evaluate_checks("VERTICAL_ELEVATION_AUDIT_PASS",
                               *(check("VERTICAL_ELEVATION_OMISSION_ERROR", field, value, "==", True)
                                 for field, value in flags.items()))
    if mode == "stair_headroom_and_unsectioned_flight_trap":
        basis = flag_evidence(context, "measured_from_finished_surface", "includes_300mm_nosing_extension",
                              "unsectioned_flight_checked")
        landing, flight = distances(context, "landing_headroom_mm", "flight_headroom_mm")
        if basis["unsectioned_flight_checked"] is not True:
            return verdict(Status.REVIEW, "UNSECTIONED_FLIGHT_HEADROOM_UNVERIFIED", linked_rule_ids=["CIV-STAIR-001"])
        if not all(basis.values()) or landing is None or flight is None:
            return verdict(Status.REVIEW, "MISSING_FINISHED_SURFACE_HEADROOM_EVIDENCE", linked_rule_ids=["CIV-STAIR-001"])
        clause = "GB 50352-2019@2019#6.8.6"
        return evaluate_checks(
            "STAIR_HEADROOM_AUDIT_PASS",
            check("STAIR_LANDING_HEADROOM_BELOW_2000", "landing_headroom_mm", landing, ">=",
                  m["stair_landing_min_headroom_mm"], clause=clause),
            check("STAIR_FLIGHT_HEADROOM_BELOW_2200", "flight_headroom_mm", flight, ">=",
                  m["stair_flight_min_headroom_mm"], clause=clause),
            linked_rule_ids=["CIV-STAIR-001"],
        )
    if mode == "indoor_step_split_level_transition":
        count = count_value(context, "indoor_step_count")
        ramp = context_flag(context, "uses_ramp_instead")
        if ramp is None or (not ramp and count is None):
            return verdict(Status.REVIEW, "MISSING_STEP_TRANSITION_EVIDENCE")
        if ramp:
            return verdict(Status.PASS, "INDOOR_STEP_REPLACED_WITH_RAMP", linked_rule_ids=["CIV-RAMP-001"])
        return evaluate_checks("INDOOR_STEP_AUDIT_PASS",
                               check("INDOOR_SINGLE_STEP_ERROR", "indoor_step_count", count, ">=", m["indoor_min_step_count"],
                                     clause="GB 50352-2019@2019#6.7.1(2)") if count else None,
                               linked_rule_ids=["CIV-RAMP-001"])
    if mode == "evac_door_swing_setback_and_deformation_joint":
        return audit_evacuation_door(rule, context)
    return audit_door_swing_collision(context)


def wheelchair_ramp(rule: dict, context: dict) -> dict:
    m = rule["measurement"]
    cross, slope = metric_values(context, "ratio", "cross_slope_ratio", "longitudinal_slope_ratio")
    rise, width, landing = distances(context, "segment_rise_mm", "clear_width_mm", "landing_length_mm")
    obstructed = context_flag(context, "landing_obstructed_by_door_or_object")
    constrained = context_flag(context, "is_site_constrained")
    gap = missing_evidence("MISSING_RAMP_GEOMETRY_EVIDENCE", cross_slope_ratio=cross,
                           longitudinal_slope_ratio=slope, segment_rise_mm=rise, clear_width_mm=width,
                           landing_length_mm=landing, landing_obstructed_by_door_or_object=obstructed)
    if gap:
        return gap
    standard_slope = Decimal(str(m["max_longitudinal_slope_standard"]))
    if rise <= 150 and slope > standard_slope and constrained is None:
        return verdict(Status.REVIEW, "MISSING_RAMP_SITE_CONSTRAINT_EVIDENCE", missing_fields=["is_site_constrained"])
    exception = constrained is True and rise <= 150
    max_slope = Decimal(str(m["max_longitudinal_slope_constrained_rise_le_150mm"])) if exception else standard_slope
    required_rails = rise > m["handrail_trigger_rise_mm"] and slope > Decimal(str(m["handrail_trigger_slope"]))
    rails, barrier = (context_flag(context, field) for field in
                      ("has_both_side_continuous_handrails", "has_dropoff_safety_barrier"))
    height, extension, lower, end_return, wall_gap = distances(
        context, "handrail_height_mm", "handrail_horizontal_extension_mm", "handrail_lower_height_mm",
        "handrail_end_return_mm", "handrail_wall_clearance_mm",
    )
    rail_checks = []
    if required_rails or rails is True:
        gap = missing_evidence("MISSING_RAMP_HANDRAIL_OR_BARRIER_EVIDENCE",
                               has_both_side_continuous_handrails=rails, has_dropoff_safety_barrier=barrier,
                               handrail_height_mm=height, handrail_horizontal_extension_mm=extension)
        if gap:
            return gap
        low, high = m["handrail_height_range_mm"]
        lower_min, lower_max = m["handrail_lower_height_range_mm"]
        rail_reason = "RAMP_HANDRAIL_HEIGHT_OR_EXTENSION_FAIL"
        rail_checks = [
            check("RAMP_HANDRAILS_MISSING_OR_DISCONTINUOUS", "has_both_side_continuous_handrails", rails,
                  "==", True, clause="GB 55019-2021@2021#2.3.4"),
            check(rail_reason, "handrail_height_mm", height, ">=", low, clause="GB 55019-2021@2021#2.8.1"),
            check(rail_reason, "handrail_height_mm", height, "<=", high, clause="GB 55019-2021@2021#2.8.1"),
            check(rail_reason, "handrail_horizontal_extension_mm", extension, ">=",
                  m["handrail_min_horizontal_extension_mm"], clause="GB 55019-2021@2021#2.8.3"),
            check("RAMP_DROPOFF_BARRIER_MISSING", "has_dropoff_safety_barrier", barrier,
                  "==", True, clause="GB 55019-2021@2021#2.3.5"),
            check(rail_reason, "handrail_lower_height_mm", lower, ">=", lower_min, clause="GB 55019-2021@2021#2.8.1")
            if lower is not None else None,
            check(rail_reason, "handrail_lower_height_mm", lower, "<=", lower_max, clause="GB 55019-2021@2021#2.8.1")
            if lower is not None else None,
            check("RAMP_HANDRAIL_END_RETURN_BELOW_100", "handrail_end_return_mm", end_return, ">=",
                  m["handrail_min_end_return_mm"], clause="GB 55019-2021@2021#2.8.3") if end_return is not None else None,
            check("RAMP_HANDRAIL_WALL_CLEARANCE_BELOW_40", "handrail_wall_clearance_mm", wall_gap, ">=",
                  m["handrail_min_wall_clearance_mm"], clause="GB 55019-2021@2021#2.8.4") if wall_gap is not None else None,
        ]
    ramp_reason = "RAMP_RISE_GT_750_OR_LANDING_OBSTRUCTED"
    return evaluate_checks(
        "CONSTRAINED_LOW_RISE_1_10_ALLOWED" if exception and slope > standard_slope else "WHEELCHAIR_RAMP_COMPLIANT",
        check("RAMP_CROSS_SLOPE_EXCEEDS_1_50", "cross_slope_ratio", cross, "<=",
              Decimal(str(m["max_cross_slope"]))),
        check("RAMP_SLOPE_EXCEEDS_1_10" if exception else "RAMP_SLOPE_EXCEEDS_1_12",
              "longitudinal_slope_ratio", slope, "<=", max_slope),
        check(ramp_reason, "segment_rise_mm", rise, "<=", m["max_rise_per_segment_mm"]),
        check("RAMP_CLEAR_WIDTH_BELOW_1200", "clear_width_mm", width, ">=",
              m["min_clear_width_mm"], clause="GB 55019-2021@2021#2.3.2"),
        check("RAMP_LANDING_LENGTH_BELOW_1500", "landing_length_mm", landing, ">=",
              m["min_landing_length_mm"], clause="GB 55019-2021@2021#2.3.3"),
        check(ramp_reason, "landing_obstructed_by_door_or_object", obstructed, "==", False,
              clause="GB 55019-2021@2021#2.3.3"),
        *rail_checks,
    )


def accessibility_project_type(context: dict) -> str | None:
    project = context_label(context, "project_type")
    if project in {"new", "new_build", "expand", "extension", "new_or_expand"}:
        return "new_or_expand"
    if project in {"retrofit", "existing_renovation", "renovation", "alteration"}:
        return "retrofit"
    return None


def accessible_entrance_and_door(rule: dict, context: dict) -> dict:
    m = rule["measurement"]
    door = context_label(context, "door_type")
    project = accessibility_project_type(context)
    width, diff = distances(context, "door_clear_width_mm", "level_diff_mm")
    threshold, entrance, consecutive = (context_flag(context, field) for field in
                                        ("has_threshold_or_stop", "is_entrance", "has_consecutive_doors"))
    gap = missing_evidence("MISSING_ACCESSIBLE_DOOR_EVIDENCE", door_type=door, project_type=project,
                           door_clear_width_mm=width, level_diff_mm=diff, has_threshold_or_stop=threshold,
                           is_entrance=entrance, has_consecutive_doors=consecutive)
    if gap:
        return gap

    bevel = decimal_value(context.get("bevel_slope_ratio"), "bevel_slope_ratio", unit="ratio")
    if diff > 0 and bevel is None:
        return verdict(Status.REVIEW, "MISSING_THRESHOLD_BEVEL_SLOPE", missing_fields=["bevel_slope_ratio"])
    entrance_checks = []
    form = None
    canopy_reason = "MISSING_CANOPY_OR_THRESHOLD_FORBIDDEN"
    if entrance:
        form = context_label(context, "entrance_form")
        canopy = context_flag(context, "has_canopy")
        gap = missing_evidence("MISSING_ACCESSIBLE_ENTRANCE_EVIDENCE", entrance_form=form, has_canopy=canopy)
        if gap:
            return gap
        entrance_checks.append(check(canopy_reason, "has_canopy", canopy, "==", True,
                                     clause="GB 55019-2021@2021#2.4.2"))
        if form in {"flat_slope", "level_slope_entrance"}:
            slope = decimal_value(context.get("flat_slope_ratio"), "flat_slope_ratio", unit="ratio")
            if slope is None:
                return verdict(Status.REVIEW, "MISSING_FLAT_ENTRANCE_SLOPE", missing_fields=["flat_slope_ratio"])
            entrance_checks.append(check("FLAT_ENTRANCE_SLOPE_EXCEEDS_1_20", "flat_slope_ratio", slope,
                                         "<=", Decimal(str(m["flat_entrance_max_slope"]))))
        elif form in {"steps_and_ramp", "steps_and_lift", "steps_and_lift_platform"}:
            depth = distance_mm(context.get("platform_clear_depth_excl_swing_mm"), "platform_clear_depth_excl_swing_mm")
            if depth is None:
                return verdict(Status.REVIEW, "MISSING_ENTRANCE_NET_PLATFORM_DEPTH_EXCL_SWING",
                               missing_fields=["platform_clear_depth_excl_swing_mm"])
            entrance_checks.append(check("ACCESSIBLE_PLATFORM_DEPTH_BELOW_1500", "platform_clear_depth_excl_swing_mm",
                                         depth, ">=", m["non_flat_entrance_min_platform_depth_mm"],
                                         clause="GB 55019-2021@2021#2.4.2"))
        else:
            return verdict(Status.REVIEW, "UNRECOGNIZED_ACCESSIBLE_ENTRANCE_FORM", actual=form)
    vestibule = distance_mm(context.get("vestibule_clear_spacing_excl_swing_mm"), "vestibule_clear_spacing_excl_swing_mm")
    if consecutive and vestibule is None:
        return verdict(Status.REVIEW, "MISSING_VESTIBULE_NET_SPACING_EXCL_SWING",
                       missing_fields=["vestibule_clear_spacing_excl_swing_mm"])
    if door == "revolving":
        return evaluate_checks("ACCESSIBLE_ENTRANCE_AND_DOOR_COMPLIANT",
                               check("REVOLVING_DOOR_FORBIDDEN_ON_ACCESSIBLE_ROUTE", "door_type", door, "==",
                                     "accessible_non_revolving_door", clause="GB 55019-2021@2021#2.5.2"))
    if door in {"manual", "manual_hinged", "manual_sliding"}:
        minimum = m["manual_door_min_clear_width_mm"][project]
        width_reason = ("NEW_MANUAL_DOOR_LT_900_OR_VESTIBULE_LT_1500" if project == "new_or_expand"
                        else "RETROFIT_MANUAL_DOOR_LT_800")
        width_clause = "GB 55019-2021@2021#2.5.4(1)"
    elif door == "automatic":
        minimum, width_reason, width_clause = (
            m["auto_door_min_clear_width_mm"], "AUTO_ACCESSIBLE_DOOR_LT_1000", "GB 55019-2021@2021#2.5.5(1)"
        )
    elif door in {"gate", "turnstile"}:
        minimum, width_reason, width_clause = (
            m["gate_min_clear_width_mm"], "ACCESSIBLE_GATE_LT_900", "GB 55019-2021@2021#2.4.3"
        )
    else:
        return verdict(Status.REVIEW, "UNRECOGNIZED_ACCESSIBLE_DOOR_TYPE", actual=door)
    force = decimal_value(context.get("opening_force_n"), "opening_force_n", unit="N")
    fire_door = context_flag(context, "is_fire_door")
    if door in {"manual", "manual_hinged", "manual_sliding"} and force is not None and force > 25 and fire_door is None:
        return verdict(Status.REVIEW, "MISSING_DOOR_OPENING_FORCE_EXEMPTION_EVIDENCE", missing_fields=["is_fire_door"])
    return evaluate_checks(
        "FLAT_SLOPE_AUTO_DOOR_ENTRANCE_OK" if door == "automatic" and form in {"flat_slope", "level_slope_entrance"}
        else "ACCESSIBLE_ENTRANCE_AND_DOOR_COMPLIANT",
        check(width_reason, "door_clear_width_mm", width, ">=", minimum, clause=width_clause),
        check(canopy_reason, "has_threshold_or_stop", threshold, "==", False, clause="GB 55019-2021@2021#2.5.3"),
        check("ACCESSIBLE_THRESHOLD_DIFF_ABOVE_15", "level_diff_mm", diff, "<=", m["max_threshold_diff_mm"],
              clause="GB 55019-2021@2021#2.5.3"),
        check("ACCESSIBLE_THRESHOLD_BEVEL_EXCEEDS_1_10", "bevel_slope_ratio", bevel,
              "<=", Decimal(str(m["max_threshold_bevel_slope"])), clause="GB 55019-2021@2021#2.5.3")
        if diff > 0 else None,
        *entrance_checks,
        check("VESTIBULE_NET_SPACING_LT_1500", "vestibule_clear_spacing_excl_swing_mm", vestibule,
              ">=", m["vestibule_min_clear_spacing_excl_swing_mm"], clause="GB 55019-2021@2021#2.5.7")
        if consecutive else None,
        check("MANUAL_DOOR_OPENING_FORCE_ABOVE_25N", "opening_force_n", force,
              "<=", 25, clause="GB 55019-2021@2021#2.5.4(3)")
        if door in {"manual", "manual_hinged", "manual_sliding"} and force is not None and fire_door is not True else None,
    )


def accessible_toilet(rule: dict, context: dict) -> dict:
    m = rule["measurement"]
    facility = context_label(context, "facility_type") or context_label(context, "facility_types")
    project = accessibility_project_type(context)
    door = context_label(context, "door_open_type")
    width, circle, diameter, gap_mm = distances(context, "door_clear_width_mm", "turning_circle_diameter_mm",
                                                "grab_bar_diameter_mm", "grab_bar_wall_clearance_mm")
    flags = flag_evidence(context, "door_emergency_openable_from_outside", "grab_bars_both_sides_compliant",
                          "has_emergency_call_reachable_seated_and_floor")
    gap = missing_evidence("MISSING_ACCESSIBLE_TOILET_EVIDENCE", project_type=project, door_open_type=door,
                           door_clear_width_mm=width, turning_circle_diameter_mm=circle, **flags)
    if gap:
        return gap
    gap = missing_evidence("MISSING_GRAB_BAR_DETAIL_SPECS", grab_bar_diameter_mm=diameter,
                           grab_bar_wall_clearance_mm=gap_mm)
    if gap:
        return gap
    independent = facility == "independent_accessible_toilet"
    acceptable_types = {"outward_hinged", "horizontal_sliding", "inward_hinged"}
    if door not in acceptable_types:
        return verdict(Status.REVIEW, "UNRECOGNIZED_ACCESSIBLE_TOILET_DOOR_TYPE", actual=door)
    if independent:
        area = positive_area(context, "area_m2")
        if area is None:
            return verdict(Status.REVIEW, "MISSING_INDEPENDENT_TOILET_AREA", missing_fields=["area_m2"])
        space_reason = "INDEPENDENT_TOILET_AREA_OR_INWARD_DOOR_FAIL"
        space_checks = [
            check(space_reason, "area_m2", area, ">=", m["independent_toilet_min_area_m2"],
                  clause="GB 55019-2021@2021#3.2.3(1)"),
            check(space_reason, "door_open_type", door, "==", "outward_hinged_or_horizontal_sliding",
                  clause="GB 55019-2021@2021#3.2.3(3)") if door == "inward_hinged" else None,
        ]
    else:
        length, stall_width = distances(context, "stall_length_mm", "stall_width_mm")
        gap = missing_evidence("MISSING_ACCESSIBLE_STALL_DIMENSIONS", stall_length_mm=length, stall_width_mm=stall_width)
        if gap:
            return gap
        long_min, short_min = m["accessible_stall_min_dims_mm"]
        if door == "inward_hinged":
            field = "turning_circle_diameter_mm_with_door_open"
            circle = distance_mm(context.get(field), field)
            if circle is None:
                return verdict(Status.REVIEW, "MISSING_STALL_TURNING_SPACE_WITH_DOOR_OPEN", missing_fields=[field])
        clause = "GB 55019-2021@2021#3.2.2(1)"
        long_field, short_field = ("stall_length_mm", "stall_width_mm") if length >= stall_width else (
            "stall_width_mm", "stall_length_mm"
        )
        space_checks = [
            check("ACCESSIBLE_STALL_DIMENSIONS_INSUFFICIENT", long_field, max(length, stall_width),
                  ">=", long_min, clause=clause),
            check("ACCESSIBLE_STALL_DIMENSIONS_INSUFFICIENT", short_field, min(length, stall_width),
                  ">=", short_min, clause=clause),
        ]
    bar_min, bar_max = m["grab_bar_diameter_range_mm"]
    width_reason = "NEW_ACCESSIBLE_TOILET_DOOR_LT_900" if project == "new_or_expand" else "RETROFIT_TOILET_DOOR_LT_800"
    pass_reason = ("INDEPENDENT_ACCESSIBLE_TOILET_COMPLIANT" if independent
                   else "RETROFIT_ACCESSIBLE_STALL_OK" if project == "retrofit" else "ACCESSIBLE_STALL_COMPLIANT")
    bar_reason = "GRAB_BAR_CLEARANCE_OR_EMERGENCY_CALL_FAIL"
    return evaluate_checks(
        pass_reason,
        check(width_reason, "door_clear_width_mm", width, ">=", m["door_min_clear_width_mm"][project],
              clause="GB 55019-2021@2021#2.5.4(1)"),
        check("TOILET_DOOR_NOT_EMERGENCY_OPENABLE", "door_emergency_openable_from_outside",
              flags["door_emergency_openable_from_outside"], "==", True, clause="GB 55019-2021@2021#3.1.3"),
        check("TOILET_TURNING_CIRCLE_BELOW_1500", "turning_circle_diameter_mm", circle, ">=",
              m["turning_circle_min_diameter_mm"],
              clause="GB 55019-2021@2021#3.2.3(1)" if independent else "GB 55019-2021@2021#3.2.2(2)"),
        *space_checks,
        check(bar_reason, "grab_bars_both_sides_compliant", flags["grab_bars_both_sides_compliant"],
              "==", True, clause="GB 55019-2021@2021#3.1.8(1)"),
        check(bar_reason, "grab_bar_diameter_mm", diameter, ">=", bar_min, clause="GB 55019-2021@2021#3.1.7(2)"),
        check(bar_reason, "grab_bar_diameter_mm", diameter, "<=", bar_max, clause="GB 55019-2021@2021#3.1.7(2)"),
        check(bar_reason, "grab_bar_wall_clearance_mm", gap_mm, ">=", m["grab_bar_min_wall_clearance_mm"],
              clause="GB 55019-2021@2021#3.1.7(2)"),
        check(bar_reason, "has_emergency_call_reachable_seated_and_floor",
              flags["has_emergency_call_reachable_seated_and_floor"], "==", True, clause="GB 55019-2021@2021#3.1.8(6)"),
    )


def mandatory_evacuation_door(rule: dict, context: dict) -> dict:
    m = rule["measurement"]
    role = context_label(context, "door_role")
    door = context_label(context, "door_type")
    width, height = distances(context, "clear_width_mm", "clear_height_mm")
    outward, swings, manual, reduces, controlled, unit, protected = (
        context_flag(context, field) for field in (
            "requires_outward_swing_by_6_cases", "swings_in_evac_direction",
            "manual_open_both_sides_after_close", "reduces_landing_or_corridor_width",
            "has_access_control_or_turnstile", "is_residential_unit_door", "is_dead_end_protected_public_room",
        )
    )
    gap = missing_evidence("MISSING_EVACUATION_DOOR_EVIDENCE", door_role=role, door_type=door,
                           clear_width_mm=width, clear_height_mm=height, requires_outward_swing_by_6_cases=outward,
                           manual_open_both_sides_after_close=manual, reduces_landing_or_corridor_width=reduces,
                           has_access_control_or_turnstile=controlled, is_dead_end_protected_public_room=protected)
    if gap:
        return gap
    exterior = role == "first_floor_exterior_evac_door"
    if exterior and unit is True:
        raise ValueError("is_residential_unit_door conflicts with first_floor_exterior_evac_door")
    if role not in {"first_floor_exterior_evac_door", "room_evac_door", "evac_exit_door", "evacuation_exit_door",
                    "stair_evac_door", "direct_ground_res_unit_door", "residential_unit_door",
                    "evac_exit_door_or_direct_ground_res_unit_door"}:
        return verdict(Status.REVIEW, "UNRECOGNIZED_EVACUATION_DOOR_ROLE", actual=role)
    if (role in {"direct_ground_res_unit_door", "residential_unit_door"} and unit is False
            or role in {"room_evac_door", "stair_evac_door"} and unit is True):
        raise ValueError("is_residential_unit_door conflicts with door_role")
    if outward and swings is None:
        return verdict(Status.REVIEW, "MISSING_EVAC_DOOR_SWING_DIRECTION", missing_fields=["swings_in_evac_direction"])
    release = context_flag(context, "fire_auto_release_toolfree_and_inside_sign")
    if controlled and not exterior and unit is None:
        return verdict(Status.REVIEW, "MISSING_ACCESS_CONTROL_EXEMPTION_EVIDENCE",
                       missing_fields=["is_residential_unit_door"])
    if controlled and unit is not True and release is None:
        return verdict(Status.REVIEW, "MISSING_ACCESS_CONTROL_FIRE_RELEASE_EVIDENCE",
                       missing_fields=["fire_auto_release_toolfree_and_inside_sign"])
    count = count_value(context, "room_evac_door_count")
    if protected and count is None:
        return verdict(Status.REVIEW, "MISSING_PROTECTED_ROOM_EVAC_DOOR_COUNT", missing_fields=["room_evac_door_count"])
    allowed_doors = {"hinged", "fire_breakout_swing", "cde_warehouse_ground_exterior_exempt"}
    width_kind = "first_floor_exterior_evac_door" if exterior else "evac_exit_door_or_direct_ground_res_unit_door"
    return evaluate_checks(
        "FIRE_BREAKOUT_SWING_DOOR_ALLOWED" if door == "fire_breakout_swing" else "FIRE_GEN_EXIT_DOOR_COMPLIANT",
        check("EVAC_EXIT_CLEAR_WIDTH_INSUFFICIENT", "clear_width_mm", width, ">=", m["min_clear_width_mm"][width_kind]),
        check("EVAC_EXIT_CLEAR_HEIGHT_BELOW_2100", "clear_height_mm", height, ">=", m["min_clear_height_mm"],
              clause="GB 55037-2022@2022#7.1.5"),
        check("EVACUATION_DOOR_TYPE_FORBIDDEN", "door_type", door, "==", "hinged_or_documented_exception",
              clause="GB 55037-2022@2022#7.1.6") if door not in allowed_doors else None,
        check("EVAC_DOOR_MUST_SWING_IN_EVAC_DIRECTION", "swings_in_evac_direction", swings,
              "==", True, clause="GB 55037-2022@2022#7.1.6") if outward else None,
        check("EVAC_DOOR_NOT_MANUALLY_OPENABLE_FROM_BOTH_SIDES", "manual_open_both_sides_after_close",
              manual, "==", True, clause="GB 55037-2022@2022#7.1.7"),
        check("EVAC_DOOR_REDUCES_EFFECTIVE_WIDTH", "reduces_landing_or_corridor_width",
              reduces, "==", False, clause="GB 55037-2022@2022#7.1.7"),
        check("ACCESS_CONTROL_MISSING_FIRE_AUTO_RELEASE", "fire_auto_release_toolfree_and_inside_sign",
              release, "==", True, clause="GB 55037-2022@2022#7.1.7") if controlled and unit is not True else None,
        check("DEAD_END_MEDICAL_OR_TEACHING_ROOM_SINGLE_DOOR", "room_evac_door_count", count,
              ">=", 2, clause="GB 55037-2022@2022#7.4.2") if protected else None,
    )


def mandatory_stair_anteroom(rule: dict, context: dict) -> dict:
    category = context_label(context, "building_category")
    kind = context_label(context, "anteroom_type")
    area = positive_area(context, "anteroom_usable_area_m2")
    shutter = context_flag(context, "uses_fire_shutter")
    elevator = context_flag(context, "has_non_fire_elevator_in_anteroom")
    performance = context_flag(context, "non_fire_elev_matches_fire_elev_perf")
    gap = missing_evidence("MISSING_STAIR_ANTEROOM_EVIDENCE", building_category=category, anteroom_type=kind,
                           anteroom_usable_area_m2=area, uses_fire_shutter=shutter,
                           has_non_fire_elevator_in_anteroom=elevator)
    if gap:
        return gap
    if elevator and performance is None:
        return verdict(Status.REVIEW, "MISSING_ANTEROOM_NON_FIRE_ELEVATOR_PERFORMANCE_EVIDENCE",
                       missing_fields=["non_fire_elev_matches_fire_elev_perf"])
    if category == "residential":
        group = "residential"
    elif category in {"public", "public_building", "underground", "civil_defense_underground",
                      "high_rise_factory", "high_rise_warehouse", "public_or_underground"}:
        group = "public_or_underground"
    else:
        return verdict(Status.REVIEW, "UNRECOGNIZED_STAIR_ANTEROOM_BUILDING_CATEGORY", actual=category)
    if kind not in {"standalone", "shared_with_fire_elev"}:
        return verdict(Status.REVIEW, "UNRECOGNIZED_STAIR_ANTEROOM_TYPE", actual=kind)
    return evaluate_checks(
        "STAIR_ANTEROOM_COMPLIANT",
        check("ANTEROOM_USABLE_AREA_INSUFFICIENT", "anteroom_usable_area_m2", area,
              ">=", rule["measurement"]["anteroom_min_area_m2"][f"{group}_{kind}"],
              clause="GB 55037-2022@2022#7.1.8(7)"),
        check("STAIR_ANTEROOM_FIRE_SHUTTER_FORBIDDEN", "uses_fire_shutter", shutter,
              "==", False, clause="GB 55037-2022@2022#7.1.8(4)"),
        check("ANTEROOM_NON_FIRE_ELEVATOR_PERF_INSUFFICIENT", "non_fire_elev_matches_fire_elev_perf",
              performance, "==", True, clause="GB 55037-2022@2022#7.1.13") if elevator else None,
    )


def mandatory_underground_stair(rule: dict, context: dict) -> dict:
    in_unit = context_flag(context, "is_in_unit_stair")
    if in_unit is True:
        return verdict(Status.NA, "EXEMPT_RESIDENTIAL_IN_UNIT_STAIR")
    m = rule["measurement"]
    floors = count_value(context, "underground_floors", minimum=1)
    openings = count_value(context, "separation_wall_opening_count")
    depth = decimal_value(context.get("underground_depth_m"), "underground_depth_m", unit="m")
    rating = decimal_value(context.get("separation_wall_fire_rating_h"), "separation_wall_fire_rating_h", unit="h")
    stair = context_label(context, "stairwell_type")
    gap = missing_evidence("MISSING_UNDERGROUND_STAIR_SEPARATION_EVIDENCE", is_in_unit_stair=in_unit,
                           underground_floors=floors, underground_depth_m=depth, stairwell_type=stair,
                           separation_wall_fire_rating_h=rating, separation_wall_opening_count=openings)
    if gap:
        return gap
    smokeproof = depth > 10 or floors >= 3
    target_stair = "smokeproof" if smokeproof else "enclosed"
    return evaluate_checks(
        "UNDERGROUND_STAIR_SEPARATION_COMPLIANT",
        check("UNDERGROUND_STAIRWELL_TYPE_INSUFFICIENT", "stairwell_type", stair, "==", target_stair,
              clause="GB 55037-2022@2022#7.1.10(2)" if smokeproof else "GB 55037-2022@2022#7.1.10(1)")
        if stair != "smokeproof" else None,
        check("UNDERGROUND_STAIR_WALL_RATING_BELOW_2H", "separation_wall_fire_rating_h", rating,
              ">=", m["underground_stair_wall_min_fire_rating_h"], clause="GB 55037-2022@2022#7.1.10(3)"),
        check("UNDERGROUND_STAIR_WALL_MUST_HAVE_ZERO_OPENINGS", "separation_wall_opening_count", openings,
              "==", m["underground_stair_wall_max_openings"], clause="GB 55037-2022@2022#7.1.10(3)"),
    )


def mandatory_refuge_floor(rule: dict, context: dict) -> dict:
    m = rule["measurement"]
    height, first = metric_values(context, "m", "building_height_m", "first_refuge_height_m")
    if height is None:
        return verdict(Status.REVIEW, "MISSING_REFUGE_TRIGGER_BUILDING_HEIGHT", missing_fields=["building_height_m"])
    if height <= m["refuge_floor_trigger_height_gt_m"]:
        return verdict(Status.NA, "BUILDING_HEIGHT_NOT_GT_100M")
    present = context_flag(context, "has_refuge_floor")
    if present is None:
        return verdict(Status.REVIEW, "MISSING_REFUGE_FLOOR_EVIDENCE", missing_fields=["has_refuge_floor"])
    if not present:
        return evaluate_checks("REFUGE_FLOOR_COMPLIANT",
                               check("REFUGE_FLOOR_REQUIRED", "has_refuge_floor", present, "==", True,
                                     clause="GB 55037-2022@2022#7.1.14"))
    vestibule, amenities, aligned = (context_flag(context, field) for field in (
        "equipment_separated_via_fire_vestibule_class_a", "has_operable_windows_and_extinguishers_and_lit_signs",
        "has_one_side_aligned_with_ladder_pad",
    ))
    gap = missing_evidence("MISSING_REFUGE_PAD_ALIGNMENT_EVIDENCE", has_one_side_aligned_with_ladder_pad=aligned)
    if gap:
        return gap
    gap = missing_evidence("MISSING_REFUGE_FLOOR_EVIDENCE", first_refuge_height_m=first,
                           equipment_separated_via_fire_vestibule_class_a=vestibule,
                           has_operable_windows_and_extinguishers_and_lit_signs=amenities)
    if gap:
        return gap
    return evaluate_checks(
        "REFUGE_FLOOR_COMPLIANT",
        check("FIRST_REFUGE_FLOOR_ABOVE_50M", "first_refuge_height_m", first,
              "<=", m["first_refuge_floor_max_height_m"], clause="GB 55037-2022@2022#7.1.14"),
        check("REFUGE_EQUIPMENT_MISSING_FIRE_VESTIBULE", "equipment_separated_via_fire_vestibule_class_a",
              vestibule, "==", True, clause="GB 55037-2022@2022#7.1.15"),
        check("REFUGE_FLOOR_WINDOW_OR_EQUIPMENT_MISSING", "has_operable_windows_and_extinguishers_and_lit_signs",
              amenities, "==", True, clause="GB 55037-2022@2022#7.1.15"),
        check("REFUGE_FLOOR_MISALIGNED_WITH_LADDER_PAD", "has_one_side_aligned_with_ladder_pad",
              aligned, "==", True, clause="GB 55037-2022@2022#7.1.15"),
    )


def mandatory_stair_and_refuge(rule: dict, context: dict) -> dict:
    mode = context_label(context, "check_mode") or context_label(context, "check_modes")
    evaluators = {
        "stairwell_and_anteroom": mandatory_stair_anteroom,
        "underground_stair_separation": mandatory_underground_stair,
        "refuge_floor_gt_100m": mandatory_refuge_floor,
    }
    return evaluators[mode](rule, context)


def mandatory_fire_lane_and_pad(rule: dict, context: dict) -> dict:
    m = rule["measurement"]
    slope = decimal_value(context.get("lane_slope_pct"), "lane_slope_pct", unit="%")
    length, podium = metric_values(context, "m", "dead_end_length_m", "podium_depth_m")
    dead, turn, obstacles = (context_flag(context, field) for field in
                            ("is_dead_end", "has_turnaround", "has_obstacles_or_hv_lines"))
    gap = missing_evidence("MISSING_FIRE_LANE_OR_PAD_GEOMETRY", lane_slope_pct=slope, is_dead_end=dead,
                           podium_depth_m=podium, has_obstacles_or_hv_lines=obstacles)
    if gap:
        return gap
    if dead and length is None:
        return verdict(Status.REVIEW, "MISSING_DEAD_END_LENGTH", missing_fields=["dead_end_length_m"])
    needs_turn = dead and length > m["dead_end_turnaround_trigger_length_m"]
    if needs_turn and turn is None:
        return verdict(Status.REVIEW, "MISSING_FIRE_LANE_TURNAROUND_EVIDENCE", missing_fields=["has_turnaround"])
    lane_reason = "FIRE_LANE_SLOPE_GT_10_OR_DEAD_END_GT_40M"
    return evaluate_checks(
        "FIRE_LANE_AND_PAD_GEN_COMPLIANT",
        check(lane_reason, "lane_slope_pct", slope, "<=", m["fire_lane_max_slope_pct"],
              clause="GB 55037-2022@2022#3.4.5"),
        check(lane_reason, "has_turnaround", turn, "==", True, clause="GB 55037-2022@2022#3.4.5(6)")
        if needs_turn else None,
        check("PAD_PODIUM_DEPTH_ABOVE_4M", "podium_depth_m", podium, "<=", m["ladder_pad_max_podium_depth_m"],
              clause="GB 55037-2022@2022#3.4.7"),
        check("FIRE_LANE_OR_PAD_OBSTRUCTED", "has_obstacles_or_hv_lines", obstacles, "==", False,
              clause="GB 55037-2022@2022#3.4.5"),
    )


def mandatory_rescue_opening(rule: dict, context: dict) -> dict:
    exempt = context_flag(context, "is_exempt_class_a_or_special")
    if exempt is True:
        return verdict(Status.NA, "CLASS_A_OR_SPECIAL_RESCUE_OPENING_EXEMPT")
    windows = context_flag(context, "has_ext_windows")
    floor = count_value(context, "floor_number", minimum=1)
    gap = missing_evidence("MISSING_RESCUE_OPENING_SCOPE_EVIDENCE", is_exempt_class_a_or_special=exempt,
                           has_ext_windows=windows, floor_number=floor)
    if gap:
        return gap
    if windows and floor < 3:
        return verdict(Status.NA, "EXT_WINDOW_BLDG_FLOOR_LT_3_EXEMPT")
    m = rule["measurement"]
    count = count_value(context, "count_per_zone")
    width, height = metric_values(context, "m", "clear_width_m", "clear_height_m")
    door, glass, sign = (context_flag(context, field) for field in
                         ("uses_door", "uses_safety_glass_if_window", "has_permanent_indoor_outdoor_sign"))
    gap = missing_evidence("MISSING_RESCUE_OPENING_DETAIL_EVIDENCE", count_per_zone=count, uses_door=door,
                           clear_width_m=width, clear_height_m=height, has_permanent_indoor_outdoor_sign=sign)
    if gap:
        return gap
    if not door and glass is None:
        return verdict(Status.REVIEW, "MISSING_RESCUE_WINDOW_SAFETY_GLASS_EVIDENCE",
                       missing_fields=["uses_safety_glass_if_window"])
    window_width, window_height = m["rescue_opening_min_window_m"]
    min_width = m["rescue_opening_min_door_width_m"] if door else window_width
    return evaluate_checks(
        "RESCUE_OPENING_DOOR_0_8M_COMPLIANT" if door else "RESCUE_OPENING_WINDOW_COMPLIANT",
        check("RESCUE_OPENING_COUNT_PER_ZONE_BELOW_2", "count_per_zone", count, ">=", m["rescue_opening_min_per_zone"],
              clause="GB 55037-2022@2022#2.2.3(1)"),
        check("RESCUE_OPENING_CLEAR_HEIGHT_BELOW_1M", "clear_height_m", height, ">=", window_height,
              clause="GB 55037-2022@2022#2.2.3(3)"),
        check("RESCUE_OPENING_CLEAR_WIDTH_INSUFFICIENT", "clear_width_m", width, ">=", Decimal(str(min_width)),
              clause="GB 55037-2022@2022#2.2.3(3)"),
        check("RESCUE_WINDOW_SAFETY_GLASS_MISSING", "uses_safety_glass_if_window", glass, "==", True,
              clause="GB 55037-2022@2022#2.2.3(4)") if not door else None,
        check("RESCUE_OPENING_PERMANENT_SIGN_MISSING", "has_permanent_indoor_outdoor_sign", sign,
              "==", True, clause="GB 55037-2022@2022#2.2.3(5)"),
    )


def mandatory_fire_elevator(rule: dict, context: dict) -> dict:
    exempt = context_flag(context, "is_exempt_tunnel_or_unmanned_garage")
    if exempt is True:
        return verdict(Status.NA, "TUNNEL_OR_UNMANNED_GARAGE_ELEVATOR_EXEMPT")
    m = rule["measurement"]
    openings = count_value(context, "shaft_wall_opening_count")
    rating, sump, pump, load = (decimal_value(context.get(field), field, unit=unit) for field, unit in (
        ("shaft_wall_rating_h", "h"), ("sump_m3", "m³"), ("pump_Ls", "L/s"), ("rated_load_kg", "kg"),
    ))
    ipx, interior, systems = (context_flag(context, field) for field in
                              ("waterproof_ipx5_ok", "interior_grade_a", "has_first_floor_sign_switch_and_cab_intercom_cctv"))
    gap = missing_evidence("MISSING_FIRE_ELEV_IPX5_EVIDENCE", waterproof_ipx5_ok=ipx)
    if gap:
        return gap
    gap = missing_evidence("MISSING_FIRE_ELEVATOR_EVIDENCE", is_exempt_tunnel_or_unmanned_garage=exempt,
                           shaft_wall_opening_count=openings, shaft_wall_rating_h=rating, sump_m3=sump, pump_Ls=pump,
                           rated_load_kg=load, interior_grade_a=interior,
                           has_first_floor_sign_switch_and_cab_intercom_cctv=systems)
    if gap:
        return gap
    systems_reason = "FIRE_ELEV_IPX5_OR_CCTV_MISSING"
    return evaluate_checks(
        "FIRE_ELEVATOR_GEN_COMPLIANT",
        check("FIRE_ELEV_SHAFT_WALL_MUST_HAVE_NO_OPENINGS", "shaft_wall_opening_count", openings,
              "==", m["fire_elev_shaft_wall_max_openings"], clause="GB 55037-2022@2022#2.2.9"),
        check("FIRE_ELEV_SHAFT_WALL_RATING_BELOW_2H", "shaft_wall_rating_h", rating,
              ">=", m["fire_elev_shaft_wall_min_h"], clause="GB 55037-2022@2022#2.2.9"),
        check("FIRE_ELEV_SUMP_BELOW_2M3", "sump_m3", sump, ">=", m["fire_elev_min_sump_m3"],
              clause="GB 55037-2022@2022#2.2.9"),
        check("FIRE_ELEV_PUMP_BELOW_10_LS", "pump_Ls", pump, ">=", m["fire_elev_min_pump_Ls"],
              clause="GB 55037-2022@2022#2.2.9"),
        check("FIRE_ELEV_LOAD_BELOW_800KG", "rated_load_kg", load, ">=", m["fire_elev_min_load_kg"],
              clause="GB 55037-2022@2022#2.2.10"),
        check(systems_reason, "waterproof_ipx5_ok", ipx, "==", True, clause="GB 55037-2022@2022#2.2.10"),
        check("FIRE_ELEV_INTERIOR_NOT_GRADE_A", "interior_grade_a", interior, "==", True,
              clause="GB 55037-2022@2022#2.2.10"),
        check(systems_reason, "has_first_floor_sign_switch_and_cab_intercom_cctv", systems,
              "==", True, clause="GB 55037-2022@2022#2.2.10"),
    )


def mandatory_fire_rescue(rule: dict, context: dict) -> dict:
    mode = context_label(context, "check_mode") or context_label(context, "check_modes")
    evaluators = {
        "fire_lane_and_pad_general": mandatory_fire_lane_and_pad,
        "fire_rescue_opening_2_2_3": mandatory_rescue_opening,
        "fire_elevator_2_2_6_to_10": mandatory_fire_elevator,
    }
    return evaluators[mode](rule, context)


EVALUATORS = {
    "ACC-DOOR-001": accessible_entrance_and_door,
    "ACC-RAMP-001": wheelchair_ramp,
    "ACC-TOILET-001": accessible_toilet,
    "AUDIT-ERR-001": historical_drawing_error_audit,
    "CIV-DOOR-001": civil_door_joint_and_vestibule,
    "CIV-DOOR-002": civil_toilet_layout,
    "CIV-ELEV-001": civil_elevator_lobby,
    "CIV-RAMP-001": civil_steps_and_ramp,
    "CIV-STAIR-001": civil_landing_and_headroom,
    "CIV-STAIR-002": civil_stair_steps,
    "CIV-STAIR-003": civil_handrails_and_children_protection,
    "CIV-WIN-001": civil_window_clearance_and_guard,
    "CIV-WIN-002": civil_window_safety,
    "CONST-STAIR-001": stair_construction_detail,
    "COORD-MECH-001": mechanical_coordination,
    "DEPTH-DETAIL-001": detail_drawing_completeness,
    "DEPTH-ELEV-001": elevation_depth,
    "DEPTH-PLAN-001": plan_dimension_chains,
    "DEPTH-PLAN-002": plan_floor_checklist,
    "DEPTH-PLAN-003": plan_opening_schedule,
    "DEPTH-PLAN-004": plan_annotation_and_fire_compartments,
    "DEPTH-SECT-001": section_depth,
    "DEPTH-SHEET-001": drawing_package_depth,
    "DEPTH-SITE-001": site_drawing_completeness,
    "DRAFT-STD-001": drafting_paper_scale_and_text,
    "FIRE-DOOR-001": fire_evacuation_door,
    "FIRE-DIST-001": residential_evacuation_distance,
    "FIRE-ELEV-001": fire_elevator_design,
    "FIRE-EXIT-001": civil_exit_count_and_spacing,
    "FIRE-GEN-001": mandatory_evacuation_door,
    "FIRE-GEN-002": mandatory_stair_and_refuge,
    "FIRE-GEN-003": mandatory_fire_rescue,
    "FIRE-LANE-001": fire_lane_geometry,
    "FIRE-RESCUE-001": fire_rescue_access,
    "FIRE-SHAFT-001": civil_vertical_shafts,
    "FIRE-STAIR-001": residential_evacuation_stair,
    "FIRE-WALL-001": civil_firewall_or_spandrel,
    "FIRE-ZONE-001": civil_fire_compartment_area,
    "RES-BALC-001": residential_balcony_detail,
    "RES-DOOR-001": residential_door_width,
    "RES-DOOR-002": residential_floor_transition,
    "RES-ENTRANCE-002": residential_exterior_width,
    "RES-ENTRANCE-003": ResidentialEntranceDepth().evaluate,
    "RES-ENTRANCE-004": residential_canopy_and_guardrail,
    "RES-ENV-001": residential_drainage_and_ac,
    "RES-SITE-001": residential_site_controls,
    "RES-SPACE-001": residential_story_height,
    "RES-SPACE-002": residential_room_clear_height,
    "RES-SPACE-003": residential_public_corridor,
    "RES-SPACE-004": residential_elevators,
    "RES-SPACE-005": residential_open_edge_railing,
    "RES-SPACE-006": residential_window_guard,
    "RES-SPACE-007": residential_ventilation,
    "RES-SPACE-008": residential_slab_and_acoustics,
    "RES-STAIR-001": residential_flight_width,
    "RES-STAIR-002": residential_stair_safety,
}


def evaluate_rule(rule: dict, context: dict) -> dict:
    result = {
        "rule_id": rule.get("rule_id"),
        "rule_status": rule.get("status"),
    }
    try:
        if "cross_standard_verification" in rule:
            result["cross_standard_verification"] = rule["cross_standard_verification"]
        result.update(rule_provenance(rule))
        if not isinstance(context, dict):
            raise ValueError("component context: expected an object")
        scope = rule_scope(rule, context)
        if scope["status"] != "applicable":
            return {**result, **scope}
        result["scope_status"] = scope["status"]
        evaluator = EVALUATORS.get(rule["rule_id"])
        if evaluator is None:
            status = Status.REVIEW if rule["status"] == DRAFT_STATUS else Status.ERROR
            return {**result, **verdict(status, "MISSING_EVALUATOR")}
        return {**result, **evaluator(rule, context)}
    except Exception as error:
        return {**result, **verdict(Status.ERROR, "EVALUATION_ERROR", detail=str(error))}
