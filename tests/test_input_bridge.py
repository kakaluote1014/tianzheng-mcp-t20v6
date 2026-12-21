import unittest
from tz_mcp.input_bridge import CheckedInput,staged_command
from unittest.mock import patch
import tempfile
from pathlib import Path
from types import SimpleNamespace

class Fake:
    def __init__(self):self.valid=True;self.keys=[]
    def focused(self,pid,hwnd):return self.valid
    def unicode(self,ch):
        self.keys.append(ch)
        if ch=='1':self.valid=False
    def enter(self):self.keys.append('ENTER')

class InputTests(unittest.TestCase):
    def test_loss_after_posting_requests_command_recovery(self):
        with tempfile.TemporaryDirectory() as tmp:
            p=Path(tmp)/'command.log';p.write_text('')
            class Doc:
                def GetVariable(self,k):return str(p) if k=='LOGFILENAME' else 0
                def SetVariable(self,k,v):pass
                def PostCommand(self,text):p.write_text(text)
            b=Fake();b.activate_view=lambda pid,hwnd:None
            c=SimpleNamespace(pid=1,hwnd=2,guard=lambda:None,doc=Doc())
            with patch('tz_mcp.input_bridge.NativeInput',return_value=b):
                with self.assertRaises(Exception) as caught:staged_command(c,'TGColumn',['120,0',''])
            self.assertTrue(getattr(caught.exception,'command_completion_timeout',False))
    def test_rejects_wrong_focus_before_any_key(self):
        b=Fake();b.valid=False
        with self.assertRaises(ValueError):CheckedInput(1,2,b).line('200,0')
        self.assertEqual([],b.keys)
    def test_stops_immediately_if_focus_changes_mid_input(self):
        b=Fake()
        with self.assertRaises(ValueError):CheckedInput(1,2,b).line('120,0')
        self.assertEqual(['1'],b.keys)
    def test_empty_input_only_submits_one_enter(self):
        b=Fake();CheckedInput(1,2,b).line('');self.assertEqual(['ENTER'],b.keys)

    def test_autocad_2020_mdi_drawing_view_fallback(self):
        from tz_mcp.input_bridge import NativeInput
        # Simulate live AutoCAD 2020 MDIClient children (Drawing1.dwg + Start tab).
        windows = {
            1576398: ('MDIClient', '', (1265, 187, 1884, 480), 396666),
            593528: ('Afx:00007FF6:b:1', 'Drawing1.dwg', (1257, 156, 1892, 488), 1576398),
            331388: ('Afx:00007FF6:28:2', '', (1265, 187, 1884, 480), 593528),
            331386: ('Afx:00007FF6:3:3', '开始', (1265, 187, 3169, 981), 1576398),
            462436: ('CefBrowserWindow', '', (1273, 218, 3161, 973), 331386),
        }
        ni = object.__new__(NativeInput)
        ni.callback = lambda fn: fn
        ni.pid = lambda h: 31668
        class FakeU:
            def _h(self, v): return v.value if hasattr(v, 'value') else int(v)
            def EnumChildWindows(self, parent, cb, lp):
                for h in windows:
                    cb(h, 0)
            def IsWindowVisible(self, h): return True
            def GetClassNameW(self, h, buf, n): buf.value = windows[self._h(h)][0]
            def GetWindowTextW(self, h, buf, n): buf.value = windows[self._h(h)][1]
            def GetWindowRect(self, h, ref):
                r = ref._obj
                r.left, r.top, r.right, r.bottom = windows[self._h(h)][2]
            def IsChild(self, parent, child):
                p, c = self._h(parent), self._h(child)
                while c in windows:
                    par = windows[c][3]
                    if par == p: return True
                    c = par
                return False
            def GetParent(self, h):
                return windows[self._h(h)][3]
        ni.u = FakeU()
        found = ni._drawing_view_candidates(31668, 396666)
        self.assertEqual([331388], [h for _, h in found])

if __name__=='__main__':unittest.main()
