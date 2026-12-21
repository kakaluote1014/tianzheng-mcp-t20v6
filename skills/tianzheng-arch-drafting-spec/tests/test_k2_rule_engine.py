"""Offline acceptance tests and compact-output benchmarks for K2."""

from __future__ import annotations

import copy
import json
import math
import statistics
import subprocess
import sys
import tempfile
import time
import unittest
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from scripts.drawing_audit import adapt_entrance_clearance, audit_drawing
from scripts.recipe_guard import guard_recipe
from scripts.rule_engine import EVALUATORS, evaluate_rule
from scripts.rule_match import DRAFT_STATUS, load_rules, load_source_catalog, match_rules

RESIDENTIAL = "GB 55038-2025@2025#4.2.7"
FIRE = "18J811-1@2018#4.2.7"
D_V2 = {
    "door_swing_direction": "outward",
    "door_swing_farthest_point_from_wall_mm": 1020,
    "platform_edge_from_wall_mm": 1200,
    "edge_identifiable": True,
    "platform_margin_mm": 180.0,
    "encroaches_step": False,
}
LABELS = {"building": "residential", "entrance": "public", "entrance_type": "stepped_platform"}
RECIPES = ROOT / "tests" / "fixtures"
RECIPE_BEFORE = RECIPES / "residential_recipe_before.json"
RECIPE_AFTER = RECIPES / "residential_recipe_after.json"
PILOT_RULE_IDS = {
    "CIV-STAIR-001", "FIRE-DOOR-001", "RES-DOOR-001", "RES-DOOR-002", "RES-ENTRANCE-002",
    "RES-ENTRANCE-003", "RES-ENTRANCE-004", "RES-STAIR-001", "RES-STAIR-002",
}
BATCH3_RULE_IDS = ({f"RES-SPACE-{number:03}" for number in range(1, 9)}
                   | {f"DEPTH-PLAN-{number:03}" for number in range(1, 5)})
BATCH4_RULE_IDS = {
    "FIRE-ZONE-001", "FIRE-EXIT-001", "FIRE-STAIR-001", "FIRE-DIST-001", "FIRE-WALL-001", "FIRE-SHAFT-001",
    "DEPTH-ELEV-001", "DEPTH-SECT-001", "DEPTH-SHEET-001", "DRAFT-STD-001",
    "CIV-WIN-001", "CIV-DOOR-001", "CIV-STAIR-002", "RES-ENV-001",
}
BATCH5_RULE_IDS = {
    "CIV-WIN-002", "CIV-DOOR-002", "RES-BALC-001", "CIV-ELEV-001", "CIV-STAIR-003", "CIV-RAMP-001",
    "CONST-STAIR-001", "FIRE-LANE-001", "FIRE-RESCUE-001", "FIRE-ELEV-001", "RES-SITE-001",
    "DEPTH-DETAIL-001", "DEPTH-SITE-001", "COORD-MECH-001", "AUDIT-ERR-001",
}
BATCH6_RULE_IDS = {
    "ACC-DOOR-001", "ACC-RAMP-001", "ACC-TOILET-001", "FIRE-GEN-001", "FIRE-GEN-002", "FIRE-GEN-003",
}
TARGET_RULE_IDS = PILOT_RULE_IDS | BATCH3_RULE_IDS | BATCH4_RULE_IDS | BATCH5_RULE_IDS | BATCH6_RULE_IDS
BOUNDARY = ROOT / "tests" / "boundary"
PENDING_CODES = {"GB 55031-2022"}
RECONCILED_CODES = {"GB 55037-2022": 66, "GB 55019-2021": 20}


class K2RuleEngineTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        path = BOUNDARY / "RES-ENTRANCE-003.cases.json"
        cls.fixture = json.loads(path.read_text(encoding="utf-8"))
        cls.rules_by_id = {rule["rule_id"]: rule for rule in load_rules()}
        cls.rule = cls.rules_by_id[cls.fixture["rule_id"]]
        cls.catalog = load_source_catalog()

    def cli(self, script, *args, exit_code=0):
        command = [sys.executable, "-X", "utf8", str(ROOT / "scripts" / script), *map(str, args)]
        result = subprocess.run(command, cwd=ROOT, capture_output=True, encoding="utf-8", timeout=10)
        self.assertEqual(result.returncode, exit_code, result.stdout + result.stderr)
        return result.stdout

    def assert_verdict(self, context, status, reason=None):
        result = evaluate_rule(self.rule, context)
        self.assertEqual(result["status"], status, result)
        if reason:
            self.assertEqual(result["reason_code"], reason)
        return result

    def test_all_checkpoint_boundary_cases(self):
        self.assertEqual(len(TARGET_RULE_IDS), 56)
        self.assertEqual(set(self.rules_by_id), TARGET_RULE_IDS)
        self.assertEqual(set(EVALUATORS), TARGET_RULE_IDS)
        self.assertEqual({rule["status"] for rule in self.rules_by_id.values()}, {"approved"})
        clause_files = sorted((ROOT / "data" / "clauses").glob("*.json"))
        self.assertEqual(len(clause_files), 54)
        self.assertEqual({json.loads(path.read_text(encoding="utf-8"))["status"] for path in clause_files}, {"approved"})
        boundary_files = sorted(BOUNDARY.glob("*.cases.json"))
        self.assertEqual(len(boundary_files), 56)
        self.assertEqual({json.loads(path.read_text(encoding="utf-8"))["status"] for path in boundary_files}, {"approved"})
        self.assertEqual(self.catalog["status"], "approved")
        drift = self.rule["non_normative_guard"]["legacy_skill_drift_register"]
        self.assertEqual(drift["action_taken"], "corrected_in_skill_md_20261214")
        counts, pending = self.assert_boundary_results(self.rules_by_id)
        self.assertEqual(sum(counts.values()), 392)
        self.assertEqual(sum(counts[rule_id] for rule_id in PILOT_RULE_IDS), 71)
        self.assertEqual(pending, PENDING_CODES | {"GB 55030-2022_waterproofing"})
        self.assertTrue(pending.isdisjoint(RECONCILED_CODES))
        print("BOUNDARY production " + " ".join(f"{rule_id}={count}" for rule_id, count in counts.items())
              + f" rules={len(counts)} cases={sum(counts.values())}", flush=True)

    def test_source_catalog_and_reconciled_rule_provenance(self):
        local = self.catalog["local_sources"]
        self.assertEqual(len(local), 21)
        self.assertEqual([source["standard_code"] for source in self.catalog["missing_sources"]], sorted(PENDING_CODES))
        self.assertEqual({source["standard_code"]: source["file"]["pdf_pages"] for source in local
                          if source["standard_code"] in RECONCILED_CODES and source["status"] == "local_verified"},
                         RECONCILED_CODES)
        verification = {rule["rule_id"]: rule["cross_standard_verification"] for rule in load_rules()}
        self.assertEqual(Counter(entry["status"] for entry in verification.values()), {
            "pending_source_verification": 36,
            "verified_against_current_mandatory_codes": 11,
            "verified_mandatory_national_code": 7,
            "verified_depth_atlas": 1,
            "not_applicable_local_standard_complete": 1,
        })
        for rule_id, entry in verification.items():
            with self.subTest(rule_id=rule_id):
                pending = set(entry["missing_local_sources"])
                self.assertTrue(pending.isdisjoint(RECONCILED_CODES))
                if entry["status"] == "pending_source_verification":
                    self.assertEqual(pending & PENDING_CODES, PENDING_CODES)
                else:
                    self.assertFalse(pending)
                if rule_id in BATCH6_RULE_IDS:
                    self.assertEqual(entry["status"], "verified_mandatory_national_code")

    def assert_boundary_results(self, rules: dict[str, dict]) -> tuple[dict[str, int], set[str]]:
        case_ids, pending_codes, counts = set(), set(), {}
        for path in sorted(BOUNDARY.glob("*.cases.json")):
            rule_id = path.name.removesuffix(".cases.json")
            if rule_id not in rules or rule_id not in EVALUATORS:
                continue
            fixture = json.loads(path.read_text(encoding="utf-8"))
            self.assertEqual(fixture["rule_id"], rule_id)
            rule = rules[rule_id]
            self.assertEqual(fixture["status"], rule["status"])
            self.assertEqual(fixture["canonical_clause_id"], rule["canonical_clause_id"])
            verification = rule["cross_standard_verification"]
            pending_codes.update(verification["missing_local_sources"])
            counts[rule_id] = len(fixture["cases"])
            for case in fixture["cases"]:
                self.assertNotIn(case["case_id"], case_ids)
                case_ids.add(case["case_id"])
                with self.subTest(case=case["case_id"]):
                    result = evaluate_rule(rule, case["input"])
                    self.assertEqual((result["status"], result["reason_code"]),
                                     (case["expected_verdict"], case["expected_reason_code"]), result)
                    self.assertEqual(result["cross_standard_verification"], rule["cross_standard_verification"])
        self.assertEqual(set(counts), rules.keys() & EVALUATORS.keys())
        return counts, pending_codes

    def test_all_registered_boundaries_with_drafts(self):
        enabled = {rule["rule_id"]: rule for rule in load_rules(include_drafts=True)}
        self.assertEqual(len(TARGET_RULE_IDS), 56)
        self.assertEqual(set(enabled), TARGET_RULE_IDS)
        self.assertEqual(set(EVALUATORS), TARGET_RULE_IDS)
        self.assertEqual({path.name.removesuffix(".cases.json") for path in BOUNDARY.glob("*.cases.json")}, TARGET_RULE_IDS)
        self.assertEqual({rule_id for rule_id, rule in enabled.items() if rule["status"] == DRAFT_STATUS}, set())
        self.assertEqual(enabled, self.rules_by_id)
        counts, _ = self.assert_boundary_results(enabled)
        self.assertEqual(sum(counts.values()), 392)
        print("BOUNDARY include-drafts " + " ".join(f"{rule_id}={count}" for rule_id, count in counts.items())
              + f" rules={len(counts)} cases={sum(counts.values())}", flush=True)

    def test_scope_exception_and_unknown_entrance_type(self):
        base = self.fixture["cases"][0]["input"]
        self.assert_verdict({**base, "building": "office"}, "N/A", "OUT_OF_SCOPE_NOT_RESIDENTIAL")
        for unknown in ("unknown", "", None):
            with self.subTest(unknown=unknown):
                self.assert_verdict({**base, "entrance_type": unknown}, "REVIEW", "MISSING_ENTRANCE_TYPE")
        self.assert_verdict({**base, "entrance": None}, "REVIEW", "MISSING_SCOPE_CONTEXT")

    def test_measured_depth_requires_both_geometries(self):
        base = self.fixture["cases"][0]["input"]
        for field, value, reason in (
            ("door_swing_geometry", None, "MISSING_DOOR_SWING_GEOMETRY"),
            ("door_swing_geometry", {"swing_direction": "outward"}, "MISSING_DOOR_SWING_GEOMETRY"),
            ("door_swing_geometry", {"swing_direction": "unknown", "farthest_point_from_wall_mm": 100},
             "MISSING_DOOR_SWING_GEOMETRY"),
            ("platform_geometry", {}, "MISSING_PLATFORM_GEOMETRY"),
            ("platform_geometry", {"edge_identifiable": False}, "MISSING_PLATFORM_GEOMETRY"),
        ):
            with self.subTest(field=field, value=value):
                self.assert_verdict({**base, field: value, "measured_net_depth_mm": 2000}, "REVIEW", reason)

    def test_invalid_types_and_negative_distances_are_errors(self):
        base = self.fixture["cases"][0]["input"]
        for field, value in (
            ("building", 10), ("entrance_type", []), ("door_swing_geometry", "geometry"),
            ("door_swing_geometry", {"swing_direction": "outward", "farthest_point_from_wall_mm": -1}),
            ("platform_geometry", {"edge_identifiable": 1, "platform_edge_from_wall_mm": 2600}),
            ("platform_geometry", {"edge_identifiable": True, "platform_edge_from_wall_mm": -10}),
            ("measured_net_depth_mm", -10), ("measured_net_depth_mm", "1500"),
            ("measured_net_depth_mm", True), ("measured_net_depth_mm", math.nan),
            ("measured_net_depth_mm", math.inf),
        ):
            with self.subTest(field=field, value=value):
                self.assert_verdict({**base, field: value}, "ERROR", "EVALUATION_ERROR")

    def test_geometry_has_priority_over_supplied_net_depth(self):
        base = copy.deepcopy(self.fixture["cases"][1]["input"])
        result = self.assert_verdict({**base, "measured_net_depth_mm": 1600}, "REVIEW",
                                     "NET_DEPTH_MEASUREMENT_MISMATCH")
        self.assertEqual(result["geometry_net_depth_mm"], 1499)
        base.pop("measured_net_depth_mm")
        self.assertEqual(self.assert_verdict(base, "FAIL")["net_depth_mm"], 1499)
        base["platform_geometry"]["platform_edge_from_wall_mm"] = 900
        self.assertEqual(self.assert_verdict(base, "FAIL")["net_depth_mm"], -200)
        base["platform_geometry"].pop("platform_edge_from_wall_mm")
        self.assert_verdict(base, "REVIEW", "MISSING_NET_DEPTH")
        self.assert_verdict({**base, "measured_net_depth_mm": 1500}, "PASS")

    def test_production_only_enables_approved_rules(self):
        production_rules = load_rules()
        production_ids = {rule["rule_id"] for rule in production_rules}
        self.assertEqual(TARGET_RULE_IDS, production_ids)
        self.assertEqual({rule["status"] for rule in production_rules}, {"approved"})
        workspace_drafts = {rule["rule_id"] for rule in load_rules(include_drafts=True)
                            if rule["status"] == DRAFT_STATUS}
        self.assertEqual(workspace_drafts, set())
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "approved.json"
            approved = self.rule
            path.write_text(json.dumps(approved, ensure_ascii=False), encoding="utf-8")
            draft = {**approved, "rule_id": "DRAFT-ONLY", "status": DRAFT_STATUS}
            path.with_name("draft.json").write_text(json.dumps(draft), encoding="utf-8")
            path.with_name("rejected.json").write_text(
                json.dumps({**approved, "rule_id": "REJECTED", "status": "rejected"}), encoding="utf-8")
            self.assertEqual(load_rules(rules_dir=path.parent), [approved])
            enabled = load_rules(include_drafts=True, rules_dir=path.parent)
            self.assertEqual(enabled, [approved, draft])
            deferred = evaluate_rule(enabled[1], self.fixture["cases"][0]["input"])
            self.assertEqual((deferred["status"], deferred["reason_code"]), ("REVIEW", "MISSING_EVALUATOR"))
        args = ("--building", "residential", "--entrance", "public", "--project-type", "new_build",
                "--component-type", "entrance", "--entrance-type", "stepped_platform", "--json")
        production = json.loads(self.cli("rule_match.py", *args))
        self.assertIn(self.rule["rule_id"], {entry["rule_id"] for entry in production["applicable"]})
        self.assertTrue(PENDING_CODES.issubset(
            entry["standard_code"] for entry in production["pending_source_verification"]))

    def test_full_library_production_and_draft_gate_isolation(self):
        production_ids = {rule["rule_id"] for rule in load_rules()}
        workspace_drafts = {rule["rule_id"] for rule in load_rules(include_drafts=True) if rule["status"] == DRAFT_STATUS}
        self.assertEqual(production_ids, TARGET_RULE_IDS)
        self.assertEqual(workspace_drafts, set())
        self.assertEqual(len(production_ids), 56)
        self.assertTrue(production_ids.issubset(EVALUATORS))
        with tempfile.TemporaryDirectory() as directory:
            temp_rules = Path(directory)
            for source_path in sorted((ROOT / "data" / "rules").glob("*.json")):
                (temp_rules / source_path.name).write_bytes(source_path.read_bytes())
            injected_drafts = {"DRAFT-GATE-001", "DRAFT-GATE-002"}
            for draft_id in sorted(injected_drafts):
                (temp_rules / f"{draft_id}.json").write_text(
                    json.dumps({**self.rule, "rule_id": draft_id, "status": DRAFT_STATUS}, ensure_ascii=False),
                    encoding="utf-8",
                )
            (temp_rules / "REJECTED-GATE-001.json").write_text(
                json.dumps({**self.rule, "rule_id": "REJECTED-GATE-001", "status": "rejected"}, ensure_ascii=False),
                encoding="utf-8",
            )
            default_loaded = {rule["rule_id"] for rule in load_rules(rules_dir=temp_rules)}
            opt_in_loaded = {rule["rule_id"] for rule in load_rules(include_drafts=True, rules_dir=temp_rules)}
            self.assertEqual(default_loaded, TARGET_RULE_IDS)
            self.assertTrue(default_loaded.isdisjoint(injected_drafts | {"REJECTED-GATE-001"}))
            self.assertEqual(opt_in_loaded, TARGET_RULE_IDS | injected_drafts)
            self.assertNotIn("REJECTED-GATE-001", opt_in_loaded)
        print(f"DRAFT_GATE production={len(production_ids)} workspace_drafts=0 "
              f"injected_drafts={len(injected_drafts)} leaked=0", flush=True)

    def test_matcher_accepts_json_and_reports_non_applicability(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "context.json"
            path.write_text(json.dumps({**LABELS, "building": "office"}), encoding="utf-8")
            result = json.loads(self.cli("rule_match.py", "--input", path, "--json"))
        pilot = next(entry for entry in result["not_applicable"] if entry["rule_id"] == self.rule["rule_id"])
        self.assertEqual(pilot["scope"]["reason_code"], "OUT_OF_SCOPE_NOT_RESIDENTIAL")
        self.assertIn("GB 55031-2022", {entry["standard_code"] for entry in result["pending_source_verification"]})

    def test_canonical_lookup_keeps_standard_and_version_exact(self):
        residential = json.loads(self.cli("code_lookup.py", "--canonical", RESIDENTIAL + "(3)", "--json"))
        self.assertEqual(residential["kind"], "clause_card")
        self.assertEqual(residential["status"], "approved")
        self.assertEqual(residential["source"]["source_id"], "gb55038_2025")
        self.assertEqual(residential["pdf_pages"], [15, 16])
        self.assertEqual(residential["printed_pages"], [12, 13])
        self.assertIn("1.50m", residential["text"])
        self.assertNotIn("储罐", residential["text"])
        whole = json.loads(self.cli("code_lookup.py", "--canonical", RESIDENTIAL, "--json"))
        self.assertEqual(len(whole["subclauses"]), 5)
        fire = json.loads(self.cli("code_lookup.py", "--canonical", FIRE, "--json"))
        self.assertEqual(fire["source"]["source_id"], "atlas_18j811_1")
        self.assertEqual(fire["kind"], "legacy_table")
        self.assertEqual(fire["pdf_pages"], [60])
        self.assertIn("储罐", fire["related_tables"][0]["title"])
        self.assertNotIn("公共出入口", json.dumps(fire, ensure_ascii=False))
        for identifier in (FIRE + "(3)", RESIDENTIAL + "(9)", RESIDENTIAL.replace("@2025", "@2024"),
                           "GB 50016-2014@2018#4.2.7"):
            with self.subTest(identifier=identifier):
                miss = json.loads(self.cli("code_lookup.py", "--canonical", identifier, "--json", exit_code=1))
                self.assertEqual(miss["status"], "not_found")
        for identifier, source_id in (("GB 50352-2019@2019#6.8.4", "gb50352_2019"),
                                      ("09J801@2009#4.3.4", "atlas_09j801_hd")):
            with self.subTest(identifier=identifier):
                hit = json.loads(self.cli("code_lookup.py", "--canonical", identifier, "--json"))
                self.assertEqual(hit["source"]["source_id"], source_id)
        atlas = json.loads(self.cli("code_lookup.py", "--canonical", "09J801@2009#4.4.7(1)", "--json"))
        self.assertEqual(atlas["kind"], "clause_card")
        self.assertEqual(atlas["pdf_pages"], [45])
        self.assertEqual(atlas["printed_pages"], ["45"])
        self.assertIn("由外向内", atlas["text"])
        self.assertNotIn("编制方法", atlas["text"])
        standard = json.loads(self.cli("code_lookup.py", "--canonical", "GB/T 50001-2017@2017#5.0.2", "--json"))
        self.assertEqual(standard["source"]["source_id"], "gbt50001_2017")
        self.assertEqual(standard["kind"], "clause_card")
        self.assertIn("字高", standard["text"])
        missing = json.loads(self.cli("code_lookup.py", "--canonical", "GB 55031-2022@2022#4.2.7",
                                      "--json", exit_code=1))
        self.assertEqual(missing["status"], "pending_source_verification")

    def test_clause_ambiguity_and_legacy_output(self):
        result = json.loads(self.cli("code_lookup.py", "--clause", "4.2.7", "--json"))
        self.assertIs(result["ambiguous"], True)
        self.assertEqual(set(result["canonical_ids"]), {RESIDENTIAL, FIRE})
        self.assertEqual({item["standard_id"] for item in result["results"]}, {"gb55038", "18j811"})
        text = self.cli("code_lookup.py", "--clause", "4.2.7")
        self.assertIn("跨规范歧义", text.splitlines()[0])
        self.assertEqual(set(text.splitlines()[1:3]), {f"- {FIRE}", f"- {RESIDENTIAL}"})
        legacy = json.loads(self.cli("code_lookup.py", "--std", "gb55038", "--clause", "4.2.7", "--json"))
        self.assertNotIn("ambiguous", legacy)
        self.assertEqual(legacy["std_filter"], ["gb55038"])
        self.assertEqual(legacy["results"][0]["clauses"][0]["clause"], "4.2.7")

    def test_rule_lookup_reports_provenance_and_gate(self):
        result = json.loads(self.cli("code_lookup.py", "--rule", self.rule["rule_id"], "--json"))
        self.assertEqual(result["status"], "approved")
        self.assertEqual(result["canonical_clause_id"], RESIDENTIAL + "(3)")
        self.assertEqual(result["pdf_pages"], [15, 16])
        self.assertEqual(result["printed_pages"], [12, 13])
        self.assertEqual(result["threshold"], 1500)
        self.assertEqual(result["evidence_required"], self.rule["evidence_required"])

    def test_new_general_codes_canonical_lookup(self):
        for identifier, source_id, token in (
            ("GB 55019-2021@2021#2.3.1", "gb55019_2021", "150mm"),
            ("GB 55019-2021@2021#2.5.4(1)", "gb55019_2021", "900mm"),
            ("GB 55019-2021@2021#3.1.7(2)", "gb55019_2021", "30mm"),
            ("GB 55037-2022@2022#7.1.4(3)", "gb55037_2022", "1.1m"),
            ("GB 55037-2022@2022#7.1.8(7)", "gb55037_2022", "4.5m²"),
            ("GB 55037-2022@2022#2.2.9", "gb55037_2022", "10L/s"),
        ):
            with self.subTest(identifier=identifier):
                result = json.loads(self.cli("code_lookup.py", "--canonical", identifier, "--json"))
                self.assertEqual(result["canonical_id"], identifier)
                self.assertEqual(result["source"]["source_id"], source_id)
                self.assertEqual(result["source"]["status"], "local_verified")
                self.assertIn(token, result["text"])
                self.assertTrue(result["pdf_pages"] and result["printed_pages"])
                if "(" in identifier:
                    self.assertEqual(result["text_scope"], "numbered_item")
        group = json.loads(self.cli("code_lookup.py", "--canonical", "GB 55037-2022@2022#7.1.15", "--json"))
        self.assertEqual(group["text_scope"], "group_summary")
        self.assertEqual(group["verified_clause_group"], ["7.1.14", "7.1.15"])
        lane = json.loads(self.cli("code_lookup.py", "--canonical", "GB 55037-2022@2022#3.4.5", "--json"))
        self.assertEqual(lane["text_scope"], "clause_summary")
        self.assertNotIn("3.4.6", lane["text"])
        pad = json.loads(self.cli("code_lookup.py", "--canonical", "GB 55037-2022@2022#3.4.7", "--json"))
        self.assertEqual(pad["verified_clause_group"], ["3.4.6", "3.4.7"])
        reference = json.loads(self.cli("code_lookup.py", "--canonical", "GB 55037-2022@2022#7.4.1", "--json"))
        self.assertEqual(reference["text_scope"], "reference_only")
        self.assertNotIn("text", reference)
        for identifier in ("GB 55037-2022@2021#2.2.9", "GB 55019-2021@2021#2.2.9", "GB 55037-2022@2022#7.1.8(6)"):
            result = json.loads(self.cli("code_lookup.py", "--canonical", identifier, "--json", exit_code=1))
            self.assertEqual(result["status"], "not_found")

    def test_rule_lookup_covers_all_enabled_and_draft_cards(self):
        rules = load_rules()
        self.assertEqual(len(rules), 56)
        for rule in rules:
            rule_id = rule["rule_id"]
            with self.subTest(rule_id=rule_id):
                result = json.loads(self.cli("code_lookup.py", "--rule", rule_id, "--json"))
                self.assertEqual(result["status"], "approved")
                for field in ("rule_id", "status", "canonical_clause_id", "cross_standard_verification",
                              "evidence_required"):
                    self.assertEqual(result[field], rule[field])
                self.assertTrue(result["pdf_pages"] and result["printed_pages"])
                if rule_id in BATCH6_RULE_IDS:
                    self.assertTrue(result["threshold"])

    def test_d_v2_geometry_adapter_requires_labels_and_geometry(self):
        context = adapt_entrance_clearance(D_V2, {"building": "residential"})
        self.assert_verdict(context, "REVIEW", "MISSING_SCOPE_CONTEXT")
        self.assert_verdict({**context, "entrance": "public"}, "REVIEW", "MISSING_ENTRANCE_TYPE")
        self.assertEqual(context["software_geometry_margin_mm"], 180)
        self.assertIs(context["encroaches_step"], False)
        labeled = adapt_entrance_clearance(D_V2, LABELS)
        result = self.assert_verdict(labeled, "FAIL", "NET_DEPTH_BELOW_THRESHOLD")
        self.assertEqual(result["net_depth_mm"], 180)
        self.assertEqual(result["measurement_source"], "platform_edge_minus_door_swing")
        self.assert_verdict(adapt_entrance_clearance(
            {"platform_margin_mm": 180.0, "encroaches_step": False}, LABELS), "REVIEW")

    def test_audit_cli_production_summary_and_detail(self):
        drawing = {"project": {"building": "residential"}, "components": [
            {"component_id": "A", "readback": {"analyze_entrance_clearance": D_V2}},
            {"component_id": "B", "analyze_entrance_clearance": D_V2, **LABELS},
        ]}
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / "drawing.json"
            detail = source.with_name("detail.json")
            source.write_text(json.dumps(drawing), encoding="utf-8")
            options = ("--input", source, "--rule", self.rule["rule_id"], "--json")
            production = json.loads(self.cli("drawing_audit.py", *options, "--detail-out", detail))
            report = json.loads(detail.read_text(encoding="utf-8"))
        self.assertEqual(production["summary"], {"applicable": 2, "PASS": 0, "FAIL": 1, "REVIEW": 1, "N/A": 0, "ERROR": 0})
        self.assertEqual([(issue["component_id"], issue["status"]) for issue in production["issues"]],
                         [("A", "REVIEW"), ("B", "FAIL")])
        self.assertNotIn("components", production)
        self.assertEqual(report["components"][1]["results"][0]["canonical_clause_id"], RESIDENTIAL + "(3)")
        self.assertEqual(report["components"][1]["context"]["software_geometry_margin_mm"], 180.0)
        self.assertEqual(report["components"][1]["results"][0]["source"]["pdf_pages"], [15, 16])
        self.assertEqual(report["components"][1]["results"][0]["rule_status"], "approved")

    def test_audit_preserves_program_error_and_other_components(self):
        base = self.fixture["cases"][0]["input"]
        report = audit_drawing([None, {**base, "measured_net_depth_mm": -10}, base], [self.rule], self.catalog)
        self.assertEqual(report["summary"]["ERROR"], 2)
        self.assertEqual(report["summary"]["PASS"], 1)
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / "invalid.json"
            source.write_text(json.dumps({**base, "measured_net_depth_mm": -10}), encoding="utf-8")
            result = json.loads(self.cli("drawing_audit.py", "--input", source,
                                         "--rule", self.rule["rule_id"], "--json", exit_code=2))
        self.assertEqual(result["summary"]["ERROR"], 1)
        self.assertEqual(result["summary"]["PASS"], 0)

    def test_unregistered_evaluator_and_list_scope_are_explicit(self):
        rule = {**self.rule, "rule_id": "UNIMPLEMENTED", "status": DRAFT_STATUS,
                "scope": {"building": "residential", "component_type": ["door", "window"],
                          "is_evacuation_door": True}}
        context = {"building": "residential", "component_type": "door", "is_evacuation_door": True}
        pending = evaluate_rule(rule, context)
        self.assertEqual((pending["status"], pending["reason_code"]), ("REVIEW", "MISSING_EVALUATOR"))
        self.assertEqual(evaluate_rule({**rule, "status": "approved"}, context)["status"], "ERROR")
        self.assertEqual(evaluate_rule(rule, {**context, "component_type": "wall"})["status"], "N/A")
        self.assertEqual(evaluate_rule(rule, {**context, "is_evacuation_door": False})["status"], "N/A")
        self.assertEqual(evaluate_rule(rule, {**context, "is_evacuation_door": 1})["status"], "ERROR")

    def test_all_evaluators_reject_malformed_required_inputs(self):
        fields = {
            "CIV-STAIR-001": "landing_clear_width_mm",
            "FIRE-DOOR-001": "remaining_effective_width_mm_when_fully_open",
            "RES-DOOR-001": "clear_opening_width_mm",
            "RES-DOOR-002": "threshold_height_mm",
            "RES-ENTRANCE-002": "total_clear_width_mm",
            "RES-ENTRANCE-003": "measured_net_depth_mm",
            "RES-ENTRANCE-004": "canopy_projection_mm",
            "RES-STAIR-001": "flight_clear_width_mm",
            "RES-STAIR-002": "tread_width_mm",
            "RES-SPACE-001": "story_height_mm",
            "RES-SPACE-002": "clear_height_mm",
            "RES-SPACE-003": "corridor_clear_width_mm",
            "RES-SPACE-004": "elevator_count_per_unit",
            "RES-SPACE-005": "railing_clear_height_mm",
            "RES-SPACE-006": "sill_height_mm",
            "RES-SPACE-007": "room_floor_area_m2",
            "RES-SPACE-008": "airborne_dn_tw_plus_c_db",
            "DEPTH-PLAN-001": "dim_chain_closed",
            "DEPTH-PLAN-002": "has_ground_000_elevation",
            "DEPTH-PLAN-003": "schedule_present",
            "DEPTH-PLAN-004": "fire_compartment_count",
            "FIRE-ZONE-001": "fire_compartment_area_m2",
            "FIRE-EXIT-001": "exit_count",
            "FIRE-STAIR-001": "building_height_mm",
            "FIRE-DIST-001": "measured_distance_m",
            "FIRE-WALL-001": "opening_edge_gap_mm",
            "FIRE-SHAFT-001": "shaft_wall_fire_resistance_h",
            "DEPTH-ELEV-001": "has_end_axis_numbers",
            "DEPTH-SECT-001": "has_vertical_three_line_dims",
            "DEPTH-SHEET-001": "cover_has_6_mandatory_items",
            "DRAFT-STD-001": "input_text_height",
            "CIV-WIN-001": "sill_height_mm",
            "CIV-DOOR-001": "vestibule_open_leaves_gap_mm",
            "CIV-STAIR-002": "steps_per_flight",
            "RES-ENV-001": "bedroom_drainage_noise_db",
            "CIV-WIN-002": "sash_opening_safe_and_maintainable",
            "CIV-DOOR-002": "stall_width_mm",
            "RES-BALC-001": "has_organized_drainage",
            "CIV-ELEV-001": "car_depth_b_mm",
            "CIV-STAIR-003": "crowd_flow_count",
            "CIV-RAMP-001": "step_tread_mm",
            "CONST-STAIR-001": "wall_handrail_clearance_mm",
            "FIRE-LANE-001": "clear_width_m",
            "FIRE-RESCUE-001": "pad_length_m",
            "FIRE-ELEV-001": "rated_load_kg",
            "RES-SITE-001": "building_height_m",
            "DEPTH-DETAIL-001": "has_key_envelope_nodes",
            "DEPTH-SITE-001": "has_survey_grid_xy_and_3dec_redline_coords",
            "COORD-MECH-001": "mep_shafts_and_fire_req_synced",
            "AUDIT-ERR-001": "landing_headroom_mm",
            "ACC-DOOR-001": "door_clear_width_mm",
            "ACC-RAMP-001": "longitudinal_slope_ratio",
            "ACC-TOILET-001": "grab_bar_diameter_mm",
            "FIRE-GEN-001": "clear_height_mm",
            "FIRE-GEN-002": "underground_depth_m",
            "FIRE-GEN-003": "lane_slope_pct",
        }
        enabled = {rule["rule_id"]: rule for rule in load_rules()}
        for rule_id, field in fields.items():
            data = json.loads((BOUNDARY / f"{rule_id}.cases.json").read_text(encoding="utf-8"))
            base = next(case["input"] for case in data["cases"] if case["expected_verdict"] == "PASS")
            wrong_type = 1 if type(base[field]) is bool else True
            for invalid in (wrong_type, "1500", -1, math.inf):
                with self.subTest(rule_id=rule_id, field=field, invalid=invalid):
                    result = evaluate_rule(enabled[rule_id], {**base, field: invalid})
                    self.assertEqual(result["status"], "ERROR", result)

    def test_required_evidence_precedes_thresholds_and_source_guards(self):
        for rule_id, context, reason in (
            ("RES-ENTRANCE-002",
             {**LABELS, "door_role": "exterior_door", "leaf_count": 2,
              "clear_width_source_type": "verified_clear_width", "total_clear_width_mm": 900},
             "MISSING_SINGLE_LEAF_CLEAR_WIDTH"),
            ("RES-DOOR-001",
             {"building": "residential", "door_location": "bathroom_door",
              "clear_width_source_type": "verified_clear_width", "clear_opening_width_mm": 600},
             "MISSING_ACCESSIBILITY_RETROFIT_EVIDENCE"),
            ("RES-DOOR-001",
             {"building": "residential", "door_location": "unit_entry_door", "project_type": "new_build",
              "clear_width_source_type": "nominal_opening_width_only", "clear_opening_width_mm": 1100},
             "MISSING_VERIFIED_CLEAR_WIDTH"),
            ("RES-STAIR-001",
             {"building": "residential", "stair_type": "public_stair", "max_entry_floor_height_mm": 15001,
              "software_stair_width_limit_mm": 1230},
             "MISSING_FLIGHT_CLEAR_WIDTH"),
        ):
            with self.subTest(rule_id=rule_id, reason=reason):
                result = evaluate_rule(self.rules_by_id[rule_id], context)
                self.assertEqual((result["status"], result["reason_code"]), ("REVIEW", reason))

    def test_batch3_conditional_evidence_and_exact_boundaries(self):
        enabled = {rule["rule_id"]: rule for rule in load_rules()}
        for case_rule, case_suffix, update, expected in (
            ("RES-SPACE-002", "B01", {"below_2600_area_ratio": 1 / 3}, "PASS"),
            ("RES-SPACE-002", "B01", {"below_2600_area_ratio": 0.33334}, "FAIL"),
            ("RES-SPACE-003", "N01", {"corridor_clear_width_mm": 900, "operable_window_provided": None}, "REVIEW"),
            ("RES-SPACE-004", "P01", {"compliant_car": {}}, "ERROR"),
            ("RES-SPACE-004", "P01", {"compliant_car": {"car_type": "wide"}}, "REVIEW"),
            ("RES-SPACE-005", "P01", {"anti_fall_object_measures_provided": None, "railing_clear_height_mm": 800}, "REVIEW"),
            ("RES-SPACE-007", "B01", {"vent_opening_area_m2": 0.99}, "FAIL"),
            ("RES-SPACE-008", "P01", {"check_impact_sound": None}, "REVIEW"),
            ("DEPTH-PLAN-003", "P01", {"elevation_present": None}, "REVIEW"),
            ("DEPTH-PLAN-004", "P02", {"has_fire_zone_dash_dot_boundary_and_area": None, "has_room_names_or_codes": False}, "REVIEW"),
        ):
            case_path = BOUNDARY / f"{case_rule}.cases.json"
            cases = json.loads(case_path.read_bytes())["cases"]
            original = next(case["input"] for case in cases if case["case_id"].endswith(f"-{case_suffix}"))
            with self.subTest(rule_id=case_rule, update=update):
                verdict = evaluate_rule(enabled[case_rule], {**original, **update})
                self.assertEqual(verdict["status"], expected, verdict)

    def test_batch4_evidence_precedes_exceptions_and_preserves_source_gaps(self):
        enabled = {rule["rule_id"]: rule for rule in load_rules()}
        cases = (
            ("FIRE-ZONE-001", "B01", {"is_podium": True}, "REVIEW", "MISSING_PODIUM_FIREWALL_EVIDENCE"),
            ("FIRE-ZONE-001", "B01", {"is_podium": True, "podium_separated_by_firewall": True,
                                     "fire_compartment_area_m2": 2500}, "PASS", "FIRE_ZONE_AREA_WITHIN_LIMIT"),
            ("FIRE-EXIT-001", "B02", {"floors": 3, "is_ground_floor_or_single_story": False},
             "FAIL", "PUBLIC_SINGLE_EXIT_EXCEPTION_NOT_MET"),
            ("FIRE-EXIT-001", "B02", {"is_ground_floor_or_single_story": True, "is_nursery_or_kindergarten": False,
                                     "ground_floor_area_m2": 200, "ground_floor_occupants": 50},
             "PASS", "PUBLIC_SINGLE_EXIT_GROUND_FLOOR_EXCEPTION_OK"),
            ("FIRE-STAIR-001", "N01", {"anteroom_short_side_mm": None},
             "REVIEW", "MISSING_ANTEROOM_SHORT_SIDE"),
            ("FIRE-SHAFT-001", "N01", {"sealed_at_every_floor_slab": None},
             "REVIEW", "MISSING_FIRESTOP_AND_THRESHOLD_EVIDENCE"),
            ("CIV-DOOR-001", "R01", {"adjacent_swing_door_present": True},
             "REVIEW", "PENDING_SOURCE_VERIFICATION_ADJACENT_SWING_DOOR"),
            ("CIV-DOOR-001", "R02", {"vestibule_open_leaves_gap_mm": 2000},
             "REVIEW", "PENDING_SOURCE_VERIFICATION_GB55019_VESTIBULE"),
            ("CIV-STAIR-002", "B01", {"is_spiral_or_fan_step": True, "tread_width_mm": 220},
             "REVIEW", "MISSING_CURVED_TREAD_AT_250MM"),
            ("CIV-STAIR-002", "B01", {"is_spiral_or_fan_step": True,
                                      "tread_width_at_250mm_from_inner_handrail_mm": 220},
             "PASS", "STAIR_STEPS_AND_TREAD_RISER_OK"),
            ("DRAFT-STD-001", "P01", {"scale_denominator": 50}, "ERROR", "EVALUATION_ERROR"),
        )
        for rule_id, suffix, update, status, reason in cases:
            with self.subTest(rule=rule_id, case=suffix, update=update):
                data = json.loads((BOUNDARY / f"{rule_id}.cases.json").read_bytes())
                original = next(case["input"] for case in data["cases"] if case["case_id"].endswith(f"-{suffix}"))
                result = evaluate_rule(enabled[rule_id], {**original, **update})
                self.assertEqual((result["status"], result["reason_code"]), (status, reason), result)
                self.assertEqual(result["cross_standard_verification"], enabled[rule_id]["cross_standard_verification"])

    def test_batch5_keeps_source_gaps_and_requires_branch_evidence(self):
        enabled = {rule["rule_id"]: rule for rule in load_rules()}
        cases = (
            ("CIV-WIN-002", "R01", {"floor_number": 100}, "REVIEW", "PENDING_SOURCE_VERIFICATION_OUTWARD_SASH_BAN"),
            ("CIV-WIN-002", "P01", {"check_mode": "firewall_window_opening", "is_fire_rated_fixed_class_a_window": True},
             "REVIEW", "PENDING_SOURCE_VERIFICATION_FIREWALL_WINDOW"),
            ("CIV-DOOR-002", "R01", {"door_clear_width_mm": 1200}, "REVIEW", "PENDING_SOURCE_VERIFICATION_GB55019_DOOR_WIDTH"),
            ("CIV-DOOR-002", "B01", {"stall_type": "accessible_outward", "stall_width_mm": 1000, "stall_depth_mm": 1800},
             "REVIEW", "PENDING_SOURCE_VERIFICATION_GB55019_ACCESSIBLE_STALL"),
            ("CIV-DOOR-002", "B01", {"stall_type": "shower_outward", "stall_width_mm": 1100, "stall_depth_mm": 1100},
             "PASS", "STALL_DIMENSIONS_COMPLIANT"),
            ("RES-BALC-001", "R01", {"check_mode": "cold_region_enclosure_mandate"},
             "REVIEW", "PENDING_SOURCE_VERIFICATION_COLD_REGION_ENCLOSURE"),
            ("CIV-RAMP-001", "R01", {"ramp_slope_ratio": 0.01}, "REVIEW", "PENDING_SOURCE_VERIFICATION_GB55019_RAMP"),
            ("COORD-MECH-001", "P02", {"mep_loads_sent_directly_to_structure": False},
             "FAIL", "MEP_LOADS_NOT_DIRECTLY_SENT_TO_STRUCTURE"),
            ("RES-SITE-001", "R01", {"population_10k": 40, "standard_day": "dongzhi", "sunlight_hours": 1},
             "PASS", "SUNLIGHT_STANDARD_MET"),
            ("AUDIT-ERR-001", "P01", {"audit_mode": "door_swing_collision_cross_check"},
             "REVIEW", "MISSING_DOOR_SWING_COLLISION_GEOMETRY"),
            ("AUDIT-ERR-001", "P01", {"audit_mode": "door_swing_collision_cross_check", "door_swing_geometry": {}},
             "ERROR", "EVALUATION_ERROR"),
            ("FIRE-RESCUE-001", "B01", {"building_height_m": 45, "is_segmented": True, "segment_gap_m": 20},
             "REVIEW", "MISSING_SEGMENTED_LADDER_PAD_EVIDENCE"),
        )
        for rule_id, suffix, update, status, reason in cases:
            with self.subTest(rule=rule_id, case=suffix, update=update):
                data = json.loads((BOUNDARY / f"{rule_id}.cases.json").read_bytes())
                original = next(case["input"] for case in data["cases"] if case["case_id"].endswith(f"-{suffix}"))
                result = evaluate_rule(enabled[rule_id], {**original, **update})
                self.assertEqual((result["status"], result["reason_code"]), (status, reason), result)
                self.assertEqual(result["cross_standard_verification"], enabled[rule_id]["cross_standard_verification"])

    def test_fire_class_ab_workshops_and_access_control(self):
        rule = self.rules_by_id["FIRE-DOOR-001"]
        small = {"building_category": "civil", "is_evacuation_door": True, "door_type": "side_hinged_swing_door",
                 "room_occupant_count": 60, "avg_occupants_per_door": 30,
                 "swing_direction_matches_evacuation": False, "opens_into_stair_or_evac_corridor": False}
        self.assertEqual(evaluate_rule(rule, small)["reason_code"], "SMALL_ROOM_SWING_EXCEPTION_OK")
        for category in ("class_a_workshop", "class_b_workshop"):
            with self.subTest(category=category):
                result = evaluate_rule(rule, {**small, "building_category": category})
                self.assertEqual((result["status"], result["reason_code"]),
                                 ("FAIL", "SWING_DIRECTION_NOT_TOWARD_EVACUATION"))
        exterior = {"building": "residential", "door_role": "exterior_door", "is_evacuation_door": False,
                    "access_controlled": True, "emergency_openable_from_inside_without_tools": False}
        self.assertEqual(evaluate_rule(rule, exterior)["status"], "REVIEW")
        result = evaluate_rule(rule, {**exterior, "emergency_opening_signage_visible": False})
        self.assertEqual(result["status"], "FAIL")
        self.assertEqual({issue["reason_code"] for issue in result["violations"]},
                         {"EMERGENCY_OPENING_REQUIRES_TOOLS", "MISSING_EMERGENCY_OPENING_SIGNAGE"})
        self.assertTrue(all(issue["canonical_clause_id"] == "18J811-1@2018#6.4.11(4)" for issue in result["violations"]))
        self.assertEqual(evaluate_rule(rule, {**exterior, "emergency_openable_from_inside_without_tools": True,
                                             "emergency_opening_signage_visible": True})["status"], "PASS")

    def test_recipe_guard_blocks_and_corrected_plan_passes(self):
        before = ("--input", RECIPE_BEFORE, "--json")
        with tempfile.TemporaryDirectory() as directory:
            detail = Path(directory) / "guard.json"
            blocked = json.loads(self.cli("recipe_guard.py", *before, "--detail-out", detail, exit_code=1))
            full = json.loads(detail.read_text(encoding="utf-8"))
        self.assertTrue(blocked["blocked"])
        self.assertEqual(blocked["status"], "BLOCKED")
        self.assertEqual(blocked["summary"]["FAIL"], 11)
        self.assertEqual(len(blocked["blockers"]), 16)
        self.assertEqual(len(full["components"]), 5)
        blockers = {issue["reason_code"]: issue for issue in blocked["blockers"]}
        depth = blockers["NET_DEPTH_BELOW_THRESHOLD"]
        self.assertEqual(depth["canonical_clause_id"], RESIDENTIAL + "(3)")
        self.assertEqual(depth["recommendation"], {
            "parameter": "platform_geometry.platform_edge_from_wall_mm", "operator": ">=", "target": 2600,
        })
        rail = blockers["STEP_GUARDRAIL_BELOW_1200"]
        self.assertEqual((rail["canonical_clause_id"], rail["pdf_pages"], rail["printed_pages"]),
                         (RESIDENTIAL + "(5)", [16], [13]))
        fire = blockers["MISSING_EMERGENCY_OPENING_SIGNAGE"]
        self.assertEqual((fire["canonical_clause_id"], fire["pdf_pages"]), ("18J811-1@2018#6.4.11(4)", [185]))
        self.assertEqual(fire["cross_standard_verification"]["status"], "pending_source_verification")
        self.assertEqual(json.loads(self.cli("recipe_guard.py", *before, "--no-fail-exit")), blocked)
        allowed = json.loads(self.cli("recipe_guard.py", "--input", RECIPE_AFTER, "--json"))
        self.assertFalse(allowed["blocked"])
        self.assertEqual(allowed["status"], "REVIEW")
        self.assertEqual(allowed["blockers"], [])
        self.assertEqual(allowed["summary"], {"applicable": 232, "PASS": 11, "FAIL": 0, "REVIEW": 221, "N/A": 48, "ERROR": 0})
        self.assertTrue(PILOT_RULE_IDS.isdisjoint({issue["rule_id"] for issue in allowed["warnings"]}))
        self.assertEqual({source["standard_code"] for source in allowed["pending_source_verification"]}, PENDING_CODES)
        pilot_allowed = guard_recipe(
            json.loads(RECIPE_AFTER.read_text(encoding="utf-8")),
            [self.rules_by_id[rule_id] for rule_id in sorted(PILOT_RULE_IDS)],
            self.catalog,
        )
        self.assertEqual((pilot_allowed["status"], pilot_allowed["blocked"]), ("ALLOW", False))
        self.assertEqual(pilot_allowed["summary"],
                         {"applicable": 11, "PASS": 11, "FAIL": 0, "REVIEW": 0, "N/A": 34, "ERROR": 0})

    def test_recipe_errors_block_and_incomplete_evidence_warns(self):
        payload = json.loads(RECIPE_AFTER.read_text(encoding="utf-8"))
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / "guard-input.json"
            options = ("--input", source, "--json")
            payload["components"][0]["total_clear_width_mm"] = "1300"
            source.write_text(json.dumps(payload), encoding="utf-8")
            error = json.loads(self.cli("recipe_guard.py", *options, exit_code=2))
            self.assertEqual(error["summary"]["ERROR"], 1)
            self.assertEqual(error["blockers"][0]["canonical_clause_id"], RESIDENTIAL + "(2)")
            self.assertIn("total_clear_width_mm", error["blockers"][0]["detail"])
            self.assertEqual(error["blockers"][0]["recommendation"]["parameter"], "total_clear_width_mm")
            self.assertTrue(json.loads(self.cli("recipe_guard.py", *options, "--no-fail-exit"))["blocked"])
            payload["components"][0].pop("total_clear_width_mm")
            source.write_text(json.dumps(payload), encoding="utf-8")
            warning = json.loads(self.cli("recipe_guard.py", *options))
        self.assertEqual((warning["status"], warning["blocked"]), ("REVIEW", False))
        entrance_warnings = [item for item in warning["warnings"]
                             if item["component_id"] == "E-01" and item["rule_id"] == "RES-ENTRANCE-002"]
        self.assertEqual([item["reason_code"] for item in entrance_warnings], ["MISSING_VERIFIED_CLEAR_WIDTH"])

    def test_drawing_audit_evaluates_all_rules_on_mixed_components(self):
        with tempfile.TemporaryDirectory() as directory:
            detail = Path(directory) / "audit.json"
            result = json.loads(self.cli("drawing_audit.py", "--input", RECIPE_AFTER,
                                         "--detail-out", detail, "--json"))
            full = json.loads(detail.read_text(encoding="utf-8"))
        self.assertEqual(result["summary"], {"applicable": 232, "PASS": 11, "FAIL": 0, "REVIEW": 221, "N/A": 48, "ERROR": 0})
        self.assertTrue(all(len(component["results"]) == 56 for component in full["components"]))
        passed = {entry["rule_id"]: entry for component in full["components"] for entry in component["results"]
                  if entry["status"] == "PASS"}
        self.assertEqual(set(passed), PILOT_RULE_IDS)
        for rule_id, entry in passed.items():
            self.assertEqual(entry["cross_standard_verification"], self.rules_by_id[rule_id]["cross_standard_verification"])

    def test_audit_and_guard_only_report_missing_sources_for_matched_rules(self):
        enabled = {rule["rule_id"]: rule for rule in load_rules()}
        ramp_cases = json.loads((BOUNDARY / "ACC-RAMP-001.cases.json").read_bytes())["cases"]
        ramp = {"component_id": "ramp", **ramp_cases[0]["input"]}
        project = {"standard_codes": sorted(RECONCILED_CODES.keys() | PENDING_CODES)}
        mixed = {"components": [ramp, {"component_id": "entrance", **self.fixture["cases"][0]["input"]}]}
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "audit.json"
            for catalog_codes, payload in (
                (set(), {"project": project, "components": [ramp]}),
                (PENDING_CODES, mixed),
            ):
                path.write_text(json.dumps(payload), encoding="utf-8")
                for script in ("drawing_audit.py", "recipe_guard.py"):
                    with self.subTest(script=script, codes=catalog_codes):
                        args = ("--input", path)
                        result = json.loads(self.cli(script, *args, "--json"))
                        self.assertEqual({item["standard_code"] for item in result["pending_source_verification"]},
                                         catalog_codes)
                        self.assertGreaterEqual(result["summary"]["PASS"], 1)
                        output = self.cli(script, *args)
                        footer = [line for line in output.splitlines() if line.startswith("待核通规 ")]
                        self.assertEqual(footer, ["待核通规 GB 55031-2022"] if catalog_codes else [])
        residual = enabled["RES-BALC-001"]
        case = json.loads((BOUNDARY / "RES-BALC-001.cases.json").read_bytes())["cases"][0]
        report = audit_drawing(case["input"], [residual], self.catalog)
        actual = report["components"][0]["results"][0]["cross_standard_verification"]
        self.assertEqual(actual, residual["cross_standard_verification"])
        self.assertEqual({item["standard_code"] for item in report["pending_source_verification"]}, PENDING_CODES)

    def test_general_code_requires_geometry_and_conditional_evidence(self):
        enabled = {rule["rule_id"]: rule for rule in load_rules()}
        for rule_id, suffix, changes, status, reason in (
            ("ACC-RAMP-001", "B02", {"is_site_constrained": None}, "REVIEW", "MISSING_RAMP_SITE_CONSTRAINT_EVIDENCE"),
            ("ACC-RAMP-001", "N02", {"handrail_horizontal_extension_mm": None}, "REVIEW",
             "MISSING_RAMP_HANDRAIL_OR_BARRIER_EVIDENCE"),
            ("ACC-DOOR-001", "B01", {"door_clear_width_mm": None, "nominal_opening_width_mm": 1500},
             "REVIEW", "MISSING_ACCESSIBLE_DOOR_EVIDENCE"),
            ("ACC-DOOR-001", "B01", {"opening_force_n": 30, "is_fire_door": True},
             "PASS", "ACCESSIBLE_ENTRANCE_AND_DOOR_COMPLIANT"),
            ("ACC-TOILET-001", "B02", {"door_open_type": "inward_hinged"}, "REVIEW",
             "MISSING_STALL_TURNING_SPACE_WITH_DOOR_OPEN"),
            ("FIRE-GEN-001", "B01", {"is_residential_unit_door": True}, "ERROR", "EVALUATION_ERROR"),
            ("FIRE-GEN-002", "B01", {"underground_floors": 2, "underground_depth_m": 11.0, "stairwell_type": "enclosed"},
             "FAIL", "UNDERGROUND_STAIRWELL_TYPE_INSUFFICIENT"),
            ("FIRE-GEN-003", "N03", {"has_turnaround": None}, "REVIEW", "MISSING_FIRE_LANE_TURNAROUND_EVIDENCE"),
        ):
            cases = json.loads((BOUNDARY / f"{rule_id}.cases.json").read_bytes())["cases"]
            context = next(case["input"] for case in cases if case["case_id"] == f"{rule_id}-{suffix}")
            with self.subTest(rule_id=rule_id, changes=changes):
                result = evaluate_rule(enabled[rule_id], {**context, **changes})
                self.assertEqual((result["status"], result["reason_code"]), (status, reason), result)

    def test_recipe_guard_compact_output_benchmark(self):
        for name, path, exit_code in (("recipe_blocked", RECIPE_BEFORE, 1), ("recipe_corrected", RECIPE_AFTER, 0)):
            with self.subTest(name=name):
                durations = []
                for _ in range(5):
                    start = time.perf_counter()
                    output = self.cli("recipe_guard.py", "--input", path, exit_code=exit_code)
                    durations.append((time.perf_counter() - start) * 1000)
                non_ascii = sum(not character.isascii() for character in output)
                estimated_tokens = non_ascii + math.ceil((len(output) - non_ascii) / 4)
                self.assertLessEqual(estimated_tokens, 2000, output)
                print(f"BENCH {name} chars={len(output)} est_tokens={estimated_tokens} "
                      f"median_ms={statistics.median(durations):.2f} runs={len(durations)}", flush=True)

    def test_expanded_recipe_guard_with_drafts_and_benchmark(self):
        failures = {"DEPTH-PLAN-001": "INVALID_THREE_LINE_DIM_ORDER",
                    "RES-SPACE-003": "CORRIDOR_CLEAR_WIDTH_BELOW_1200"}
        with tempfile.TemporaryDirectory() as directory:
            scratch = Path(directory)
            for corrected in (False, True):
                components, expected = [], {}
                for rule_id in sorted(BATCH3_RULE_IDS):
                    cases = json.loads((BOUNDARY / f"{rule_id}.cases.json").read_bytes())["cases"]
                    if rule_id in failures and not corrected:
                        case = next(case for case in cases if case["expected_reason_code"] == failures[rule_id])
                    else:
                        case = next(case for case in cases if case["expected_verdict"] == "PASS")
                    components.append({"component_id": rule_id, **case["input"]})
                    expected[rule_id] = (case["expected_verdict"], case["expected_reason_code"])
                mode = "corrected" if corrected else "blocked"
                source = scratch / f"expanded-{mode}.json"
                source.write_text(json.dumps({"components": components}), encoding="utf-8")
                options = ("--input", source)
                exit_code = 0 if corrected else 1
                detail = scratch / f"expanded-{mode}-detail.json"
                result = json.loads(self.cli("recipe_guard.py", *options, "--json", "--detail-out", detail,
                                             exit_code=exit_code))
                self.assertIs(result["blocked"], not corrected)
                self.assertEqual(result["summary"]["ERROR"], 0)
                evaluations = json.loads(detail.read_bytes())["components"]
                for component in evaluations:
                    rule_id = component["component_id"]
                    actual = next(entry for entry in component["results"] if entry["rule_id"] == rule_id)
                    self.assertEqual((actual["status"], actual["reason_code"]), expected[rule_id])
                if not corrected:
                    issues = {issue["rule_id"]: issue for issue in result["blockers"]}
                    self.assertEqual(set(issues), set(failures))
                    self.assertIn(15, issues["DEPTH-PLAN-001"]["pdf_pages"])
                    self.assertIn("15", issues["DEPTH-PLAN-001"]["printed_pages"])
                    self.assertEqual(issues["RES-SPACE-003"]["recommendation"]["target"], 1200)

                durations = []
                for _ in range(5):
                    start = time.perf_counter()
                    output = self.cli("recipe_guard.py", *options, exit_code=exit_code)
                    durations.append((time.perf_counter() - start) * 1000)
                non_ascii = sum(not character.isascii() for character in output)
                estimated_tokens = non_ascii + math.ceil((len(output) - non_ascii) / 4)
                self.assertLessEqual(estimated_tokens, 2000, output)
                print(f"BENCH expanded_recipe_{mode} chars={len(output)} est_tokens={estimated_tokens} "
                      f"median_ms={statistics.median(durations):.2f} runs={len(durations)}", flush=True)

    def test_batch4_recipe_guard_with_drafts_and_benchmark(self):
        must_block = {"FIRE-ZONE-001": "N01", "FIRE-SHAFT-001": "B02",
                      "DEPTH-SECT-001": "N01", "DRAFT-STD-001": "N01"}
        with tempfile.TemporaryDirectory() as directory:
            scratch = Path(directory)
            for corrected in (False, True):
                components, expected = [], {}
                for rule_id in sorted(BATCH4_RULE_IDS):
                    cases = json.loads((BOUNDARY / f"{rule_id}.cases.json").read_bytes())["cases"]
                    if rule_id in must_block and not corrected:
                        case = next(case for case in cases if case["case_id"].endswith("-" + must_block[rule_id]))
                    else:
                        case = next(case for case in cases if case["expected_verdict"] == "PASS")
                    expected[rule_id] = (case["expected_verdict"], case["expected_reason_code"])
                    components.append({"component_id": rule_id, **case["input"]})

                mode = "corrected" if corrected else "blocked"
                source = scratch / f"batch4-{mode}.json"
                source.write_text(json.dumps({"components": components}), encoding="utf-8")
                options = ("--input", source)
                detail = scratch / f"batch4-{mode}-detail.json"
                exit_code = 0 if corrected else 1
                result = json.loads(self.cli("recipe_guard.py", *options, "--json", "--detail-out", detail,
                                             exit_code=exit_code))
                self.assertIs(result["blocked"], not corrected)
                self.assertEqual(result["summary"]["ERROR"], 0)
                for component in json.loads(detail.read_bytes())["components"]:
                    rule_id = component["component_id"]
                    assessment = next(entry for entry in component["results"] if entry["rule_id"] == rule_id)
                    self.assertEqual((assessment["status"], assessment["reason_code"]), expected[rule_id])
                if not corrected:
                    issues = {issue["rule_id"]: issue for issue in result["blockers"]}
                    self.assertEqual(set(issues), set(must_block))
                    self.assertEqual(issues["FIRE-ZONE-001"]["recommendation"]["target"], 1200)
                    self.assertEqual(issues["DEPTH-SECT-001"]["pdf_pages"], [31])
                    threshold = issues["FIRE-SHAFT-001"]
                    self.assertEqual((threshold["canonical_clause_id"], threshold["pdf_pages"], threshold["printed_pages"]),
                                     ("GB 50352-2019@2019#6.16.2(4)", [48], [41]))

                durations = []
                for _ in range(5):
                    start = time.perf_counter()
                    output = self.cli("recipe_guard.py", *options, exit_code=exit_code)
                    durations.append((time.perf_counter() - start) * 1000)
                non_ascii = sum(not character.isascii() for character in output)
                estimated_tokens = non_ascii + math.ceil((len(output) - non_ascii) / 4)
                self.assertLessEqual(estimated_tokens, 2000, output)
                print(f"BENCH batch4_recipe_{mode} chars={len(output)} est_tokens={estimated_tokens} "
                      f"median_ms={statistics.median(durations):.2f} runs={len(durations)}", flush=True)

    def test_full_library_load_match_and_combined_recipe_benchmark(self):
        fixtures = {
            rule_id: json.loads((BOUNDARY / f"{rule_id}.cases.json").read_bytes())["cases"]
            for rule_id in sorted(TARGET_RULE_IDS)
        }
        compliant = {rule_id: next(case for case in cases if case["expected_verdict"] == "PASS")
                     for rule_id, cases in fixtures.items()}
        load_times, match_times = [], []
        for _ in range(5):
            start = time.perf_counter()
            rules = load_rules()
            load_times.append((time.perf_counter() - start) * 1000)
            start = time.perf_counter()
            matches = {rule_id: match_rules(case["input"], rules, self.catalog)
                       for rule_id, case in compliant.items()}
            match_times.append((time.perf_counter() - start) * 1000)
            self.assertEqual(len(rules), 56)
            for rule_id, report in matches.items():
                self.assertIn(rule_id, {entry["rule_id"] for entry in report["applicable"]})
                self.assertEqual(len(report["applicable"]) + len(report["not_applicable"]), 56)
        print(f"BENCH full_library_load rules=56 median_ms={statistics.median(load_times):.2f} runs=5", flush=True)
        print(f"BENCH full_library_match scope_checks=3136 median_ms={statistics.median(match_times):.2f} runs=5",
              flush=True)

        def compact_benchmark(label, script, path, exit_code=0):
            durations = []
            for _ in range(5):
                start = time.perf_counter()
                output = self.cli(script, "--input", path, exit_code=exit_code)
                durations.append((time.perf_counter() - start) * 1000)
            non_ascii = sum(not character.isascii() for character in output)
            tokens = non_ascii + math.ceil((len(output) - non_ascii) / 4)
            self.assertLessEqual(tokens, 4000, output)
            print(f"BENCH {label} chars={len(output)} est_tokens={tokens} "
                  f"median_ms={statistics.median(durations):.2f} runs=5", flush=True)

        failures = {"RES-BALC-001": "N01", "FIRE-LANE-001": "N01", "DEPTH-DETAIL-001": "N02",
                    "DEPTH-SITE-001": "N02", "ACC-DOOR-001": "N02", "FIRE-GEN-003": "N01"}
        with tempfile.TemporaryDirectory() as location:
            scratch = Path(location)
            profile = scratch / "matcher-context.json"
            profile.write_text(json.dumps(compliant["DEPTH-SITE-001"]["input"]), encoding="utf-8")
            compact_benchmark("full_library_match_cli", "rule_match.py", profile)
            for corrected in (False, True):
                selected = dict(compliant)
                if not corrected:
                    for rule_id, suffix in failures.items():
                        selected[rule_id] = next(case for case in fixtures[rule_id]
                                                 if case["case_id"].endswith(f"-{suffix}"))
                mode = "corrected" if corrected else "blocked"
                source, detail = (scratch / f"{mode}.json", scratch / f"{mode}-detail.json")
                components = [{"component_id": rule_id, **case["input"]} for rule_id, case in selected.items()]
                source.write_text(json.dumps({"components": components}), encoding="utf-8")
                exit_code = 0 if corrected else 1
                summary = json.loads(self.cli("recipe_guard.py", "--input", source,
                                              "--json", "--detail-out", detail, exit_code=exit_code))
                self.assertIs(summary["blocked"], not corrected)
                self.assertEqual(summary["summary"]["ERROR"], 0)
                if not corrected:
                    self.assertTrue(failures.keys() <= {blocker["rule_id"] for blocker in summary["blockers"]})
                for component in json.loads(detail.read_bytes())["components"]:
                    rule_id = component["component_id"]
                    own = next(entry for entry in component["results"] if entry["rule_id"] == rule_id)
                    self.assertEqual((own["status"], own["reason_code"]), (selected[rule_id]["expected_verdict"],
                                                                         selected[rule_id]["expected_reason_code"]))
                compact_benchmark(f"full_recipe_{mode}", "recipe_guard.py", source, exit_code)

    def test_compact_cli_benchmarks(self):
        with tempfile.TemporaryDirectory() as directory:
            sample = Path(directory) / "dv2.json"
            sample.write_text(json.dumps({"analyze_entrance_clearance": D_V2, **LABELS}), encoding="utf-8")
            for name, args in (
                ("table_lookup", ("code_lookup.py", "--canonical", FIRE)),
                ("clause_lookup", ("code_lookup.py", "--canonical", RESIDENTIAL + "(3)")),
                ("component_audit", ("drawing_audit.py", "--input", sample, "--rule", self.rule["rule_id"])),
            ):
                with self.subTest(name=name):
                    durations = []
                    for _ in range(5):
                        start = time.perf_counter()
                        output = self.cli(*args)
                        durations.append((time.perf_counter() - start) * 1000)
                    non_ascii = sum(not character.isascii() for character in output)
                    estimated_tokens = non_ascii + math.ceil((len(output) - non_ascii) / 4)
                    self.assertLessEqual(len(output), 300, output)
                    print(f"BENCH {name} chars={len(output)} est_tokens={estimated_tokens} "
                          f"median_ms={statistics.median(durations):.2f} runs={len(durations)}", flush=True)


if __name__ == "__main__":
    unittest.main()
