import unittest
from unittest.mock import Mock, patch

from tz_mcp.cli import doctor


class NativeDoctorTests(unittest.TestCase):
    def diagnose(self, *, pids=(101,), error=None, session=None, state=None):
        adapter = Mock()
        adapter.diagnose.return_value = session if session is not None else {
            'pid': 101, 'tianzheng_loaded': True,
            'arx': ['D:/603/SYS/TCH_KernCmd.arx'],
        }
        adapter.client.call.return_value = state if state is not None else {
            'hasDocument': True, 'cmdactive': 0, 'tilemode': 1, 'cvport': 2,
        }
        with (
            patch('tz_mcp.config.BACKEND', 'native_bridge'),
            patch('tz_mcp.cad.autocad_window_pids', return_value=list(pids)),
            patch('tz_mcp.native_cad.NativeCad', return_value=adapter, side_effect=error),
            patch.dict('os.environ', {'TZ_CAD_PID': ''}),
        ):
            result = doctor()
        return result, adapter

    def test_connection_failure_identifies_no_cad_or_missing_bridge(self):
        for pids, condition in (((), 'cad_not_running'), ((101,), 'bridge_unavailable')):
            with self.subTest(condition=condition):
                result, _ = self.diagnose(pids=pids, error=RuntimeError('listener unavailable'))
                self.assertEqual(result['native_drafting']['status'], condition)
                self.assertEqual(result['connection_error'], 'listener unavailable')

    def test_loaded_tianzheng_needs_its_command_module(self):
        result, adapter = self.diagnose(session={'tianzheng_loaded': True, 'arx': ['tch_kernal.arx']})
        self.assertEqual(result['native_drafting']['status'], 'command_module_missing')
        self.assertEqual(result['native_drafting']['missing_modules'], ['tch_kerncmd.arx'])
        adapter.client.call.assert_not_called()

    def test_reports_active_drawing_preconditions(self):
        cases = [
            ({'hasDocument': False}, 'no_active_document'),
            ({'hasDocument': True, 'cmdactive': 1}, 'cad_busy'),
            ({'hasDocument': True, 'cmdactive': 0, 'tilemode': 0, 'cvport': 1}, 'paper_space'),
            ({'hasDocument': True, 'cmdactive': 0, 'tilemode': 0, 'cvport': 2}, 'ready'),
        ]
        for state, condition in cases:
            with self.subTest(condition=condition):
                result, adapter = self.diagnose(state=state)
                self.assertEqual(result['native_drafting']['status'], condition)
                adapter.client.call.assert_called_once_with('state', timeout=3.0)

    def test_state_read_timeout_preserves_the_successful_handshake(self):
        with patch('tz_mcp.native_cad.NativeCad') as constructor:
            constructor.return_value.diagnose.return_value = {
                'tianzheng_loaded': True, 'arx': ['tch_kerncmd.arx'],
            }
            constructor.return_value.client.call.side_effect = TimeoutError('state failed')
            with patch('tz_mcp.config.BACKEND', 'native_bridge'):
                result = doctor()
        self.assertEqual(result['native_drafting']['status'], 'state_unavailable')
        self.assertEqual(result['native_drafting']['detail'], 'state failed')
        self.assertTrue(result['session']['tianzheng_loaded'])
