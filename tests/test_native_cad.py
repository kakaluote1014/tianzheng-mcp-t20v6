import json
from pathlib import Path
import socketserver
import tempfile
import threading
import unittest
from unittest.mock import patch

from tz_mcp import cad as cadmod
from tz_mcp.native_cad import NativeBridgeClient, NativeCad
from tz_mcp.panel import column_dxf, entity_wall_hosts, opening_dxf


class _MockBridgeHandler(socketserver.StreamRequestHandler):
    def handle(self):
        line = self.rfile.readline()
        req = json.loads(line.decode('utf-8'))
        method = req['method']
        params = req.get('params', {})
        handler = self.server.router
        try:
            result = handler(method, params)
            resp = {'jsonrpc': '2.0', 'id': req['id'], 'result': result}
        except Exception as exc:
            kind = getattr(exc, 'kind', 'NATIVE_ERROR')
            resp = {
                'jsonrpc': '2.0', 'id': req['id'],
                'error': {'code': -32000, 'message': str(exc), 'data': {'kind': kind}},
            }
        self.wfile.write((json.dumps(resp) + '\n').encode('utf-8'))


class _MockBridgeServer:
    def __init__(self, router):
        self.httpd = socketserver.ThreadingTCPServer(('127.0.0.1', 0), _MockBridgeHandler)
        self.httpd.router = router
        self.port = self.httpd.server_address[1]
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)

    def __enter__(self):
        self.thread.start()
        return self

    def __exit__(self, *args):
        self.httpd.shutdown()
        self.httpd.server_close()


class NativeBridgeTests(unittest.TestCase):
    def test_end_to_end_tcp_lifecycle_wall_and_inproc_dxf(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            outputs = root / 'outputs'
            outputs.mkdir()
            tpl = root / 'ACAD.DWT'
            tpl.write_text('dwt', encoding='utf-8')
            target = outputs / 'native-smoke.dwg'

            state = {
                'doc_path': None,
                'saved': True,
                'users5': '',
                'entities': [],
                'commands': [],
            }

            def router(method, p):
                if method == 'hello':
                    return {
                        'bridge': 'tzbridge-autocad2020', 'version': '0.1.0', 'port': 8210,
                        'pid': 12345, 'hwnd': 67890, 'acadVersion': '23.1s',
                        'tianzhengLoaded': True, 'arx': ['tch_kernal.arx'],
                        'documentCount': 1, 'activeDocument': 'Drawing1.dwg',
                    }
                if method == 'state':
                    return {
                        'hasDocument': state['doc_path'] is not None,
                        'fullPath': state['doc_path'],
                        'saved': state['saved'],
                        'cmdactive': 0,
                        'tilemode': 1,
                        'cvport': 2,
                        'ucsorg': [0, 0, 0],
                        'ucsxdir': [1, 0, 0],
                        'ucsydir': [0, 1, 0],
                        'users5': state['users5'],
                    }
                if method == 'get_var':
                    return {'name': p['name'], 'value': state['users5'] if p['name'] == 'USERS5' else 0}
                if method == 'set_var':
                    if p['name'] == 'USERS5':
                        state['users5'] = p['value']
                    return {'name': p['name'], 'value': p['value']}
                if method == 'doc_new':
                    Path(p['path']).write_bytes(b'dwg')
                    state['doc_path'] = p['path']
                    state['saved'] = True
                    return {'path': p['path'], 'documentId': 'DB1'}
                if method == 'zoom_window':
                    return {'viewctr': [2000, 0, 0], 'viewsize': 2000.0}
                if method == 'send_command':
                    state['commands'].append(p['payload'])
                    # Extract USERS5 marker and simulate wall creation
                    for line in p['payload'].splitlines():
                        if '(setvar "USERS5"' in line:
                            state['users5'] = line.split('"')[3]
                    if p['payload'].startswith('TGWall'):
                        state['entities'].append({
                            'handle': '35A', 'object_name': 'TDbWall', 'dxf_type': 'TCH_WALL',
                            'object_id': 101, 'bounds': [[0.0, -120.0, 0.0], [4000.0, 120.0, 3000.0]],
                            'LeftWidth': 120.0, 'RightWidth': 120.0, 'Height': 3000.0,
                        })
                        state['saved'] = False
                    return {'sent': True}
                if method == 'cancel_command':
                    return {'cancelled': True}
                if method == 'set_props':
                    for e in state['entities']:
                        if e['handle'] == p['handle'].upper():
                            e.update(p['props'])
                            return {'handle': e['handle'], 'applied': p['props'], 'refused': {}, 'entity': dict(e)}
                    raise RuntimeError('missing handle')
                if method == 'set_polyline_closed':
                    return {'handle': p['handle'], 'closed': p['closed']}
                if method == 'transform_entity':
                    return {'handle': p['handle'], 'entity': {'handle': p['handle'], 'object_name': 'TDbRectStair'}}
                if method == 'entities':
                    return {'path': state['doc_path'], 'entities': list(state['entities'])}
                if method == 'entity_get':
                    h = p['handle'].upper()
                    if h == '35B':
                        return {'entities': [{
                            'handle': '35B', 'object_name': 'TDbColumn',
                            'dxf': {
                                'type': 'TCH_COLUMN', 'handle': '35B', 'layer': 'COLUMN',
                                'vertices': [[0, 0, 0], [600, 0, 0], [600, 600, 0], [0, 600, 0]],
                                'insertion_11': [300, 300, 0], 'height_149': 3000.0, 'flags': [1, 60, 0],
                            },
                        }]}
                    if h == '3CF':
                        return {'entities': [{
                            'handle': '3CF', 'object_name': 'TDbOpening',
                            'dxf': {
                                'type': 'TCH_OPENING', 'handle': '3CF', 'layer': 'WINDOW',
                                'insertion_10': [1500, 0, 0], 'width': 900.0, 'height': 2100.0,
                                'rotation': 0.0, 'host': '35A',
                                'hosts_330': [{'handle': '1F', 'type': 'BLOCK_RECORD'},
                                              {'handle': '35A', 'type': 'TCH_WALL'}],
                            },
                        }]}
                    matched = [e for e in state['entities'] if e['handle'] == h]
                    return {'entities': matched}
                if method == 'doc_save':
                    state['saved'] = True
                    return {'path': state['doc_path'], 'saved': True}
                if method == 'doc_reopen':
                    state['saved'] = True
                    return {'path': state['doc_path'], 'entities': list(state['entities'])}
                if method == 'doc_close':
                    state['doc_path'] = None
                    return {'closed': True, 'path': p['path']}
                if method == 'doc_readback':
                    return {'path': p['path'], 'handles': ['35A'], 'entities': list(state['entities'])}
                if method == 'doc_list':
                    return {'path': p['path'], 'entities': list(state['entities']), 'matched_count': 1, 'next_after_handle': None}
                raise RuntimeError('Unexpected method: ' + method)

            with _MockBridgeServer(router) as srv, \
                 patch.object(cadmod, 'ROOT', root), \
                 patch.object(cadmod, 'OUTPUTS', outputs), \
                 patch.object(cadmod, 'TEMPLATE', tpl), \
                 patch.object(cadmod, 'require_drawing_window', lambda hwnd: None):
                nc = NativeCad(expected_pid=12345, client=NativeBridgeClient('127.0.0.1', srv.port))
                diag = nc.diagnose()
                self.assertEqual('native_bridge', diag['backend'])
                self.assertTrue(diag['tianzheng_loaded'])

                doc_res = nc.execute('document.new', {'path': str(target)})
                self.assertEqual(str(target.resolve()), doc_res['path'])

                wall_res = nc.execute('wall.create', {'start': [0, 0], 'end': [4000, 0], 'left_width': 120, 'right_width': 120})
                self.assertEqual(['35A'], wall_res['handles'])

                # In-process DXF path used by panel.py without spawning AutoLISP temp files
                cdxf = column_dxf(nc, '35B')
                self.assertEqual('TCH_COLUMN', cdxf['type'])
                self.assertEqual((300.0, 300.0), cdxf['insertion'])
                self.assertEqual(3000.0, cdxf['height'])

                odxf = opening_dxf(nc, '3CF')
                self.assertEqual('35A', odxf['host'])
                self.assertEqual(900.0, odxf['width'])

                hosts = entity_wall_hosts(nc, '3CF')
                self.assertEqual('TCH_WALL', hosts[1]['type'])

                nc.execute('document.save', {})
                reopened = nc.execute('document.reopen', {})
                self.assertEqual(1, len(reopened['entities']))
                nc.execute('document.close', {})

                rb = nc.execute('document.readback', {'path': str(target), 'handles': ['35A']})
                self.assertEqual(['35A'], rb['handles'])
                ls = nc.execute('document.list', {'path': str(target), 'limit': 10})
                self.assertEqual(1, ls['matched_count'])

    def test_pid_mismatch_refuses_connection(self):
        def router(method, p):
            return {'pid': 111, 'hwnd': 222}

        with _MockBridgeServer(router) as srv:
            with self.assertRaises(ValueError):
                NativeCad(expected_pid=999, client=NativeBridgeClient('127.0.0.1', srv.port))

    def test_document_readback_can_request_native_dxf(self):
        raw = {'type': 'TCH_STEP', 'pairs': [[40, 150.0], [70, 7]]}
        with tempfile.TemporaryDirectory() as folder:
            target = Path(folder) / 'step.dwg'
            target.touch()

            def router(method, params):
                if method == 'hello':
                    return {'pid': 111, 'hwnd': 222}
                self.assertEqual('doc_readback', method)
                self.assertIs(True, params.get('includeDxf'))
                self.assertEqual(['350'], params['handles'])
                return {'entities': [{'handle': '350', 'dxf': raw}]}

            with _MockBridgeServer(router) as server, \
                 patch.object(cadmod, 'ROOT', target.parent), \
                 patch.object(cadmod, 'OUTPUTS', target.parent):
                cad = NativeCad(client=NativeBridgeClient('127.0.0.1', server.port))
                args = {'path': str(target), 'handles': ['350'], 'include_dxf': True}
                self.assertEqual(raw, cad.execute('document.readback', args)['entities'][0]['dxf'])
                with self.assertRaisesRegex(ValueError, 'include_dxf must be a boolean'):
                    cad.execute('document.readback', args | {'include_dxf': 'true'})

    def test_cad_busy_timeout_maps_to_command_completion_timeout(self):
        class BusyErr(RuntimeError):
            kind = 'CAD_BUSY_TIMEOUT'

        def router(method, p):
            if method == 'hello':
                return {'pid': 111, 'hwnd': 222}
            raise BusyErr('busy')

        with _MockBridgeServer(router) as srv:
            nc = NativeCad(client=NativeBridgeClient('127.0.0.1', srv.port))
            with self.assertRaises(cadmod.CommandCompletionTimeout):
                nc.client.call('state')


if __name__ == '__main__':
    unittest.main()
