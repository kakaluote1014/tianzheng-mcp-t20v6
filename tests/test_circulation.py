import unittest
from unittest.mock import Mock, patch

from tz_mcp.cad import OutcomeUnknown
from tz_mcp.commands import prepare


STEP = {"start": [1000, 1000], "end": [4000, 1000], "steps": 4,
        "step_width": 280, "step_height": 160, "platform_depth": 800, "base_elevation": -320}


class StepContractTests(unittest.TestCase):
    def test_total_is_sent_before_count_and_riser_is_derived(self):
        from tz_mcp.circulation import step_panel_values
        fields = step_panel_values(STEP)
        self.assertEqual(list(fields)[:2], ['total_rise', 'steps'])
        self.assertEqual(fields['total_rise'], 640)
        self.assertNotIn('step_height', fields)

    def test_step_command_input_can_only_use_the_owned_docked_console(self):
        from tz_mcp.circulation import _command_line_focus

        cad = Mock(pid=14944, hwnd=855930)
        backend = Mock()
        foreground = 659346
        backend.u.GetForegroundWindow.return_value = foreground
        backend.u.GetParent.return_value = cad.hwnd
        backend.pid.return_value = cad.pid
        backend.focus_handle.return_value = foreground
        frame_rect = (1008, 116, 1901, 894)
        command_rect = (1295, 807, 1883, 834)
        with patch('tz_mcp.panel.class_name', return_value='HwndWrapper[DefaultDomain;;test]'), \
             patch('tz_mcp.panel.rect', side_effect=lambda u, h: command_rect if h == foreground else frame_rect):
            self.assertTrue(_command_line_focus(backend, cad))
            backend.pid.return_value = 999
            self.assertFalse(_command_line_focus(backend, cad))
            backend.pid.return_value = cad.pid
            backend.u.GetParent.return_value = 999
            self.assertFalse(_command_line_focus(backend, cad))
            backend.u.GetParent.return_value = cad.hwnd
            backend.focus_handle.return_value = 999
            self.assertFalse(_command_line_focus(backend, cad))

    def test_maximized_command_console_may_overhang_while_most_of_it_stays_docked(self):
        from tz_mcp.circulation import _command_line_focus

        cad = Mock(pid=14944, hwnd=855930)
        backend = Mock()
        foreground = 659346
        backend.u.GetForegroundWindow.return_value = foreground
        backend.u.GetParent.return_value = cad.hwnd
        backend.pid.return_value = cad.pid
        backend.focus_handle.return_value = foreground
        backend.u.IsZoomed.return_value = True
        backend.u.GetSystemMetrics.side_effect = {32: 4, 92: 4}.__getitem__
        frame_rect = (-8, -8, 1928, 1088)
        command_rect = (125, 1023, 2065, 1050)
        with patch('tz_mcp.panel.class_name', return_value='HwndWrapper[DefaultDomain;;test]'), \
             patch('tz_mcp.panel.rect', side_effect=lambda u, h: command_rect if h == foreground else frame_rect):
            self.assertTrue(_command_line_focus(backend, cad))
            backend.u.IsZoomed.return_value = False
            self.assertFalse(_command_line_focus(backend, cad))
            backend.u.IsZoomed.return_value = True
            command_rect = (1500, 1023, 3300, 1050)
            self.assertFalse(_command_line_focus(backend, cad))

    def test_explicit_step_geometry_required(self):
        converted = prepare("step.create", STEP)
        self.assertEqual(converted["start"], [1000, 1000, 0])
        self.assertEqual(converted["base_elevation"], -320)
        for change in ({"steps": 0}, {"steps": True}, {"steps": 4.5},
                       {"base_elevation": float("nan")}, {"step_width": 0},
                       {"start": [1000, 1000, -20]}, {"end": STEP["start"]}):
            with self.assertRaises(ValueError):
                prepare("step.create", STEP | change)
        for key in STEP:
            with self.assertRaises(ValueError):
                prepare("step.create", {k: v for k, v in STEP.items() if k != key})

    def test_step_readback_uses_raw_native_fields_and_directed_outline(self):
        from tz_mcp.circulation import verify_step
        raw = {"type": "TCH_STEP", "vertices": [
            [1000, 1000, -320], [1000, 200, -320],
            [4000, 200, -320], [4000, 1000, -320],
        ], "pairs": [[148, -320], [40, 160], [41, 280], [70, 4], [90, 13]]}
        evidence = verify_step(raw, prepare("step.create", STEP))
        self.assertEqual(evidence["clear_width_mm"], 3000)
        self.assertEqual(evidence["total_rise_mm"], 640)
        self.assertEqual(evidence["platform_depth_mm"], 800)
        for bad in (raw | {"type": "LWPOLYLINE"}, raw | {"pairs": [[148, -300], *raw["pairs"][1:]]},
                    raw | {"vertices": [[1000, 1000, -320], [1000, 1800, -320],
                                        [4000, 1800, -320], [4000, 1000, -320]]}):
            with self.assertRaises(OutcomeUnknown):
                verify_step(bad, prepare("step.create", STEP))


class RampContractTests(unittest.TestCase):
    ARGS = {"point": [1000, 3000], "length": 2400, "rise": 360, "width": 1800,
            "side_width": 200, "reference_elevation": 80, "rotation_deg": 90}

    def test_ramp_parameter_bounds(self):
        self.assertEqual(prepare("ramp.create", self.ARGS)["point"], [1000, 3000, 0])
        for change in ({"rise": 0}, {"length": 0}, {"width": True}, {"side_width": 900},
                       {"reference_elevation": float("nan")}, {"rotation_deg": -90},
                       {"point": [1000, 3000, 80]}):
            with self.assertRaises(ValueError):
                prepare("ramp.create", self.ARGS | change)

    def test_ramp_raw_properties_position_and_rotation(self):
        from math import pi
        from tz_mcp.circulation import verify_ramp
        raw = {"type": "TCH_ASCENT", "pairs": [[10, [1000, 3000, 80]], [40, 2400], [41, 1800],
                                              [42, 360], [43, 200], [50, pi/2], [70, 1]]}
        args = prepare("ramp.create", self.ARGS)
        self.assertEqual(verify_ramp(raw, args)["rise_mm"], 360)
        self.assertEqual(verify_ramp(raw, args)["rotation_deg"], 90)
        for code, value in [(42, 350), (43, 180), (50, 0), (70, 0), (10, [1000, 3000, 81])]:
            bad = raw | {"pairs": [[i, value if i == code else v] for i, v in raw["pairs"]]}
            with self.assertRaises(OutcomeUnknown):
                verify_ramp(bad, args)


class LinearStairContractTests(unittest.TestCase):
    ARGS = {"point": [3400, 13000, 200], "height": 2720, "steps": 16,
            "step_width": 290, "width": 1050, "rotation_deg": 90, "cut": "none"}

    def test_stair_accepts_a_3d_anchor_and_rejects_invalid_explicit_parameters(self):
        self.assertEqual(prepare("stair.create", self.ARGS)["point"], [3400, 13000, 200])
        self.assertEqual(prepare("stair.create", {"point": [1, 2]})["point"], [1, 2, 0])
        for change in ({"height": 0}, {"steps": 1}, {"steps": 3.5}, {"width": True},
                       {"step_width": float("inf")}, {"rotation_deg": 360}, {"cut": "top"}):
            with self.assertRaises(ValueError):
                prepare("stair.create", self.ARGS | change)

    def test_stair_checks_native_riser_count_anchor_and_display(self):
        from math import pi
        from tz_mcp.circulation import verify_stair

        raw = {"type": "TCH_LINESTAIR", "pairs": [[10, [3400, 13000, 200]], [40, 170],
                 [43, 290], [44, 1050], [50, pi/2], [70, 17], [71, 16]]}
        evidence = verify_stair(raw, self.ARGS)
        self.assertEqual(evidence["height_mm"], 2720)
        self.assertEqual(evidence["plan_run_mm"], 4350)
        for code, value in ((40, 169), (71, 15), (50, 0), (70, 19), (10, [3400, 13000, 200.03])):
            bad = raw | {"pairs": [[i, value if i == code else v] for i, v in raw["pairs"]]}
            with self.assertRaises(OutcomeUnknown):
                verify_stair(bad, self.ARGS)
        rounded = raw | {"pairs": [[i, {40: 163.33, 70: 19, 71: 18}.get(i, v)] for i, v in raw["pairs"]]}
        result = verify_stair(rounded, self.ARGS | {"height": 2940, "steps": 18, "cut": "double"})
        self.assertAlmostEqual(result["height_error_mm"], -0.06)
