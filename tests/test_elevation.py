import unittest

from tz_mcp.cad import OutcomeUnknown
from tz_mcp.commands import prepare
from tz_mcp.elevation import format_level, verify_elevation


def symbol(label='-0.450'):
    return {'type': 'TCH_ELEVATION', 'insertion_10': [6500.0, 2000.0, 0.0],
            'pairs': [[100, 'TDbSymbElevation'], [70, 0], [1, label], [47, 100.0]]}


class ElevationTests(unittest.TestCase):
    def test_three_decimal_meters(self):
        self.assertEqual([format_level(n) for n in (0, 3650, -450, -1)],
                         ['0.000', '3.650', '-0.450', '-0.001'])

    def test_schema_keeps_the_anchor_on_the_plan(self):
        args = prepare('elevation.create', {'point': [6500, 2000], 'level_mm': -450})
        self.assertEqual(args, {'point': [6500.0, 2000.0, 0.0], 'level_mm': -450})
        for point, level in (([1, 2, 3], 0), ([1, 2], True), ([1, 2], 1.5), ([1, 2], float('nan'))):
            with self.subTest(point=point, level=level), self.assertRaises(ValueError):
                prepare('elevation.create', {'point': point, 'level_mm': level})

    def test_verify_actual_anchor_and_signed_label(self):
        report = verify_elevation(symbol(), {'point': [6500, 2000, 0], 'level_mm': -450})
        self.assertEqual(report['level_mm'], -450)
        self.assertEqual(report['label'], '-0.450')
        for record in (symbol('0.450'), symbol() | {'insertion_10': [6500, 2001, 0]},
                       symbol() | {'type': 'TEXT'}, symbol() | {'pairs': [[1, '-0.450'], [1, '3.650']]}):
            with self.assertRaises(OutcomeUnknown):
                verify_elevation(record, {'point': [6500, 2000, 0], 'level_mm': -450})

    def test_accepts_the_project_template_flag_without_changing_the_label(self):
        record = symbol()
        record['pairs'][1] = [70, 1]
        self.assertEqual(verify_elevation(record, {'point': [6500, 2000, 0], 'level_mm': -450})['native_flags'], 1)
