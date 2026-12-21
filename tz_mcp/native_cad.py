"""In-process .NET bridge CAD backend (zero external COM dependency).

Speaks newline-delimited JSON-RPC 2.0 over localhost TCP to TzBridgeAutoCAD2020.dll
loaded inside AutoCAD 2020 + Tianzheng T20 V6, while preserving the exact safety
contract, recipe schema, watchdog, and Win32 panel flow of tz_mcp.
"""
import json
from pathlib import Path
import socket
import time
import uuid

from . import cad as _cad
from . import config as _config
from .commands import BATCH1_SCHEMAS, BATCH2_SCHEMAS, V14_SCHEMAS, command_payload, prepare

MAX_RESPONSE_BYTES = 16 * 1024 * 1024


class BridgeRpcError(RuntimeError):
    def __init__(self, kind, message):
        super().__init__(f'{kind}: {message}')
        self.kind = kind
        self.raw_message = message


class NativeBridgeClient:
    def __init__(self, host=None, port=None, timeout=35.0):
        self.host = host or _config.BRIDGE_HOST
        self.port = int(port if port is not None else _config.BRIDGE_PORT)
        self.timeout = float(timeout)

    def call(self, method, params=None, timeout=None):
        expected = getattr(self, 'expected_document_id', None)
        if expected:
            params = dict(params or {}, expectedDocumentId=expected)
        req_id = uuid.uuid4().hex
        payload = (json.dumps({
            'jsonrpc': '2.0',
            'id': req_id,
            'method': method,
            'params': params or {},
        }, ensure_ascii=True, allow_nan=False, separators=(',', ':')) + '\n').encode('utf-8')
        effective_timeout = float(timeout if timeout is not None else self.timeout)
        try:
            with socket.create_connection((self.host, self.port), timeout=min(5.0, effective_timeout)) as sock:
                sock.settimeout(effective_timeout)
                sock.sendall(payload)
                chunks = []
                total = 0
                while True:
                    chunk = sock.recv(65536)
                    if not chunk:
                        break
                    total += len(chunk)
                    if total > MAX_RESPONSE_BYTES:
                        raise BridgeRpcError('RESPONSE_TOO_LARGE', 'Bridge response exceeded 16 MiB')
                    nl = chunk.find(b'\n')
                    if nl >= 0:
                        chunks.append(chunk[:nl])
                        break
                    chunks.append(chunk)
        except BridgeRpcError:
            raise
        except socket.timeout as exc:
            raise _cad.CommandCompletionTimeout(
                f'Native bridge call {method} timed out after {effective_timeout:.1f}s') from exc
        except OSError as exc:
            raise RuntimeError(
                f'Cannot connect to TzBridge on {self.host}:{self.port} '
                f'(NETLOAD dist/TzBridgeAutoCAD2020.dll in AutoCAD 2020 first): {exc}') from exc

        raw = b''.join(chunks)
        if not raw:
            raise BridgeRpcError('EMPTY_RESPONSE', f'Empty bridge response for {method}')
        resp = json.loads(raw.decode('utf-8'))
        if resp.get('jsonrpc') != '2.0' or resp.get('id') != req_id:
            raise BridgeRpcError('PROTOCOL_MISMATCH', 'JSON-RPC id/version mismatch')
        if 'error' in resp:
            err = resp['error']
            kind = (err.get('data') or {}).get('kind', 'NATIVE_ERROR')
            msg = err.get('message', 'Bridge call failed')
            if kind == 'CAD_BUSY_TIMEOUT':
                raise _cad.CommandCompletionTimeout(msg)
            raise BridgeRpcError(kind, msg)
        return resp['result']


class _NativeEntity:
    """Lightweight entity proxy matching the attribute surface parts.py expects."""

    def __init__(self, data, client=None):
        object.__setattr__(self, '_data', dict(data))
        object.__setattr__(self, '_client', client)

    @property
    def Handle(self):
        return str(self._data['handle'])

    @property
    def ObjectName(self):
        name = str(self._data['object_name'])
        if name.upper() in ('TCH_KATANA', 'GLW_KATANA', 'GLWKATANA'):
            return 'GlwKatana'
        return name

    @property
    def ObjectID(self):
        return int(self._data.get('object_id', 0))

    def Update(self):
        return None

    def Rotate(self, origin, angle_rad):
        import math
        if self._client is None:
            raise RuntimeError('No bridge client bound to entity')
        pts = list(origin.value) if hasattr(origin, 'value') else list(origin)
        res = self._client.call('transform_entity', {
            'handle': self.Handle,
            'rotateDeg': math.degrees(float(angle_rad)),
            'origin': pts,
        })
        self._data.update(res['entity'])

    def Move(self, src, dst):
        if self._client is None:
            raise RuntimeError('No bridge client bound to entity')
        p1 = list(src.value) if hasattr(src, 'value') else list(src)
        p2 = list(dst.value) if hasattr(dst, 'value') else list(dst)
        res = self._client.call('transform_entity', {
            'handle': self.Handle,
            'moveFrom': p1,
            'moveTo': p2,
        })
        self._data.update(res['entity'])

    def __getattr__(self, name):
        data = object.__getattribute__(self, '_data')
        if name in data:
            return data[name]
        raise AttributeError(f'{self.ObjectName}.{name}')

    def __setattr__(self, name, value):
        if name in ('_data', '_client', '_points'):
            object.__setattr__(self, name, value)
            return
        if name == 'Closed':
            client = object.__getattribute__(self, '_client')
            if client is not None:
                client.call('set_polyline_closed', {'handle': self.Handle, 'closed': bool(value)})
            self._data['Closed'] = bool(value)
            return
        client = object.__getattribute__(self, '_client')
        if client is None:
            raise AttributeError(f'Cannot set {name} without bridge client')
        res = client.call('set_props', {'handle': self.Handle, 'props': {name: value}})
        if name in (res.get('refused') or {}):
            raise RuntimeError(res['refused'][name])
        if res.get('entity'):
            self._data.update(res['entity'])


class _NativeModelSpace:
    def __init__(self, client):
        self._client = client

    def AddText(self, text, point, height):
        pts = list(point.value) if hasattr(point, 'value') else list(point)
        res = self._client.call('add_text', {'text': str(text), 'point': pts, 'height': float(height)})
        return _NativeEntity(res['entity'], self._client)

    def AddLightWeightPolyline(self, flat_coords):
        vals = list(flat_coords.value) if hasattr(flat_coords, 'value') else list(flat_coords)
        points = [[float(vals[i]), float(vals[i + 1])] for i in range(0, len(vals), 2)]
        res = self._client.call('add_polyline', {'points': points, 'closed': False})
        return _NativeEntity(res['entity'], self._client)


class _NativeDocProxy:
    def __init__(self, client):
        self._client = client
        self.ModelSpace = _NativeModelSpace(client)

    def SendCommand(self, payload):
        return self._client.call('send_command', {'payload': payload})

    def PostCommand(self, payload):
        return self._client.call('post_command', {'payload': payload})

    def GetVariable(self, name):
        res = self._client.call('get_var', {'name': str(name)})
        return res['value']

    def SetVariable(self, name, value):
        self._client.call('set_var', {'name': str(name), 'value': value})


class NativeCad:
    """In-process .NET bridge implementation matching tz_mcp.cad.Cad's contract."""

    def __init__(self, expected_pid=None, client=None):
        self.client = client or NativeBridgeClient()
        hello = self.client.call('hello', timeout=15.0)
        self.pid = int(hello['pid'])
        self.hwnd = int(hello['hwnd'])
        if expected_pid is not None and self.pid != int(expected_pid):
            raise ValueError(
                f'TzBridge answered from pid {self.pid}, expected {expected_pid}; refusing to drive another session')
        self.doc = _NativeDocProxy(self.client)
        self.owned_doc = None
        self.document_id = None
        self.path = None
        self.created_walls = {}

    def reset_job(self):
        self.owned_doc = None
        self.document_id = None
        self.path = None
        self.created_walls = {}

    def diagnose(self):
        hello = self.client.call('hello', timeout=15.0)
        return {
            'backend': 'native_bridge',
            'bridge': hello.get('bridge'),
            'bridge_version': hello.get('version'),
            'port': hello.get('port'),
            'version': str(hello.get('acadVersion', '')),
            'pid': int(hello['pid']),
            'hwnd': int(hello['hwnd']),
            'arx': list(hello.get('arx') or []),
            'tianzheng_loaded': bool(hello.get('tianzhengLoaded')),
            'document_count': int(hello.get('documentCount', 0)),
            'active_document': hello.get('activeDocument'),
        }

    def guard(self, *, expected_command_state=0):
        if self.path is None or not self.document_id:
            raise ValueError('No owned active drawing; run document.new first')
        st = self.client.call('state')
        if not st.get('hasDocument'):
            raise ValueError('No active drawing in AutoCAD')
        if Path(str(st['fullPath'])).resolve() != Path(self.path).resolve():
            raise ValueError('Active drawing differs from owned document')
        if int(st.get('cmdactive', 0)) != expected_command_state:
            if expected_command_state == 0:
                raise _cad.OutcomeUnknown('CAD already executing a command')
            raise _cad.OutcomeUnknown('The owned CAD drawing is no longer in the expected command state')
        for name, wanted in [('ucsorg', (0, 0, 0)), ('ucsxdir', (1, 0, 0)), ('ucsydir', (0, 1, 0))]:
            actual = st.get(name) or ()
            if len(actual) < 3 or any(abs(float(a) - b) > 1e-8 for a, b in zip(actual, wanted)):
                raise ValueError('World UCS required')

        return st

    def require_owned_document_identity(self):
        state = self.guard()
        if not self.owned_doc or self.owned_doc != state.get('documentId'):
            raise ValueError('Active database differs from owned document')
        if int(state.get('tilemode', 1)) != 1 and int(state.get('cvport', 1)) <= 1:
            raise ValueError('ModelSpace required')
        return state

    def _batch_rpc(self, method, args, **fields):
        params = {k: v for k, v in args.items() if k != 'document_id'}
        params.update(fields)
        if fields.get('action') == 'list':
            return self.client.call(method, params)
        return _cad.guarded_mutation(lambda: self.client.call(method, params))

    def transform(self, handle, **fields):
        return self._batch_rpc('transform_entity', fields, handle=handle)

    def entity_action(self, action, args):
        return self._batch_rpc('entity_action', args, action=action)

    def add_geometry(self, kind, args):
        return self._batch_rpc('add_geometry', args, kind=kind)

    def add_mtext(self, args):
        return self._batch_rpc('add_mtext', args)

    def add_dimension(self, kind, args):
        return self._batch_rpc('add_dimension', args, kind=kind)

    def hatch_action(self, action, args):
        return self._batch_rpc('hatch_action', args, action=action)

    def layer_action(self, action, args):
        return self._batch_rpc('layer_action', args, action=action)

    def block_action(self, action, args):
        return self._batch_rpc('block_action', args, action=action)

    def plot_sheet_pdf(self, payload):
        params = dict(payload)
        if self.owned_doc:
            params['expected_doc'] = self.owned_doc
        return _cad.guarded_mutation(lambda: self.client.call('plot_sheet_pdf', params, timeout=90.0))

    def entities(self, include_dxf=False):
        res = self.client.call('entities', {'includeDxf': bool(include_dxf)})
        return {str(item['handle']).upper(): _NativeEntity(item, self.client) for item in res.get('entities', [])}

    def describe(self, entity, document_id=_cad._OWN_DOCUMENT):
        if isinstance(entity, _NativeEntity):
            # Re-fetch fresh entity bounds/properties after transforms if needed
            data = dict(entity._data)
        else:
            data = dict(entity)
        data['document_id'] = self.document_id if document_id is _cad._OWN_DOCUMENT else document_id
        return data

    def entity(self, handle, document_id=None):
        if document_id is not None and document_id != self.document_id:
            raise ValueError('Cross-document entity reference')
        res = self.client.call('entity_get', {'handle': str(handle), 'includeDxf': False})
        items = res.get('entities') or []
        if len(items) != 1:
            raise ValueError('Entity not in owned ModelSpace')
        return _NativeEntity(items[0], self.client)

    def read_entity_dxf(self, handle):
        """Read entity DXF group codes directly in-process via acdbEntGet (no temp LISP files)."""
        res = self.client.call('entity_get', {'handle': str(handle), 'includeDxf': True})
        items = res.get('entities') or []
        if len(items) != 1 or not items[0].get('dxf'):
            raise _cad.OutcomeUnknown(f'In-process DXF read returned no data for handle {handle}')
        return items[0]['dxf']

    def run_command(self, payload, *, cancel_after=False):
        token = str(uuid.uuid4())
        old_marker = str(self.doc.GetVariable('USERS5') or '')
        body = payload.replace('\r\n', '\n')
        if not body.endswith('\n'):
            body += '\n'
        _cad.require_drawing_window(self.hwnd)
        st = self.client.call('state')
        if int(st.get('tilemode', 1)) != 1 and int(st.get('cvport', 2)) <= 1:
            raise ValueError('Native creation in paper space is unsupported; activate model space before drawing; no command sent')
        if cancel_after:
            # Send the native command body, explicitly cancel any lingering loop
            # with ^C^C (no trailing Enter that could repeat the command), then
            # queue the USERS5 completion sentinel.
            self.client.call('send_command', {'payload': body})
            time.sleep(0.35)
            self.client.call('cancel_command', {})
            time.sleep(0.15)
            self.client.call('send_command', {'payload': f'(setvar "USERS5" "{token}")\n'})
        else:
            marked = body + f'(setvar "USERS5" "{token}")\n'
            self.client.call('send_command', {'payload': marked})
        stable = 0
        for _ in range(300):
            try:
                cur = self.client.call('state', timeout=5.0)
                if cur.get('users5') == token and int(cur.get('cmdactive', 1)) == 0:
                    stable += 1
                    if stable >= 2:
                        self.doc.SetVariable('USERS5', old_marker)
                        return
                else:
                    stable = 0
            except Exception:
                stable = 0
            time.sleep(0.1)
        raise _cad.CommandCompletionTimeout('Command completion not confirmed')

    def frame_wall(self, args):
        lo = [min(args['start'][0], args['end'][0]) - 500.0, min(args['start'][1], args['end'][1]) - 500.0]
        hi = [max(args['start'][0], args['end'][0]) + 500.0, max(args['start'][1], args['end'][1]) + 500.0]
        try:
            self.client.call('zoom_window', {'min': lo, 'max': hi})
        except Exception as exc:
            raise _cad.CommandNotSent(f'View framing failed before any command was sent: {exc}') from exc

    def zoom_box(self, min_x, min_y, max_x, max_y):
        try:
            self.client.call('zoom_window', {'min': [float(min_x), float(min_y)], 'max': [float(max_x), float(max_y)]})
        except Exception as exc:
            raise _cad.CommandNotSent(f'View framing failed before any command was sent: {exc}') from exc

    def get_screen_size(self):
        """Read AutoCAD's SCREENSIZE (width, height) in drawing-canvas pixels."""
        try:
            raw = self.doc.GetVariable('SCREENSIZE')
            if raw is not None and len(raw) >= 2:
                return (float(raw[0]), float(raw[1]))
        except Exception:
            pass
        # Fallback for bridge builds whose get_var allowlist predates SCREENSIZE:
        # evaluate (getvar "SCREENSIZE") into USERS5 and restore USERS5 cleanly.
        import re
        old_marker = str(self.doc.GetVariable('USERS5') or '')
        try:
            self.client.call('send_command', {
                'payload': '(setvar "USERS5" (strcat "SS:" (vl-princ-to-string (getvar "SCREENSIZE"))))\n'
            })
            deadline = time.monotonic() + 3.0
            while time.monotonic() < deadline:
                st = self.client.call('state', timeout=5.0)
                val = str(st.get('users5') or '')
                if val.startswith('SS:') and int(st.get('cmdactive', 1)) == 0:
                    nums = re.findall(r'[\d.]+', val)
                    if len(nums) >= 2:
                        return (float(nums[0]), float(nums[1]))
                    break
                time.sleep(0.05)
        finally:
            try:
                self.doc.SetVariable('USERS5', old_marker)
            except Exception:
                pass
        return None

    def _close_owned(self):
        if self.path is None or not self.document_id:
            raise ValueError('No owned drawing to close; run document.new in this job first')
        owned = Path(self.path).resolve()
        if not owned.is_file():
            raise ValueError('Owned drawing is not saved on disk; refusing to close')
        st = self.client.call('state')
        if not st.get('hasDocument') or Path(str(st['fullPath'])).resolve() != owned:
            raise ValueError('Active drawing differs from owned document; close refused')
        if not st.get('saved'):
            raise ValueError('Owned drawing has unsaved changes; refusing to close')
        doc_id = self.document_id
        try:
            self.client.call('doc_close', {'path': str(owned)})
        except Exception as exc:
            raise _cad.OutcomeUnknown(f'Document close outcome is unknown; ownership retained: {exc}') from exc
        self.owned_doc = None
        self.path = None
        self.document_id = None
        return {'closed': True, 'path': str(owned), 'document_id': doc_id}

    def execute(self, op, args):
        args = prepare(op, args)
        if op in BATCH1_SCHEMAS or op in BATCH2_SCHEMAS or op in V14_SCHEMAS:
            from .parts import execute_part
            state = self.require_owned_document_identity()
            if state.get('isReadOnly') and op not in ('entity.bounding_box', 'entity.query', 'layer.list', 'block.list'):
                raise ValueError('Read-only drawing')
            if args.get('document_id', self.document_id) != self.document_id:
                raise ValueError('Cross-document entity reference')
            self.client.expected_document_id = self.owned_doc
            try:
                return execute_part(self, op, args)
            finally:
                self.client.expected_document_id = None
        if op in ('step.create', 'ramp.create', 'stair.create'):
            from .circulation import create_circulation
            return create_circulation(self, op, args)
        if op == 'elevation.create':
            from .elevation import create_elevation
            return create_elevation(self, args)
        if op in ('wall.split', 'opening.create', 'opening.move', 'slab.create',
                  'column.create', 'column.move', 'stair.rect_create',
                  'annotation.text', 'polyline.create'):
            if op == 'polyline.create':
                self.guard()
                _cad.require_drawing_window(self.hwnd)
                res = self.client.call('add_polyline', {
                    'points': [p[:2] for p in args['points']],
                    'closed': bool(args.get('closed', False)),
                })
                info = self.describe(_NativeEntity(res['entity']))
                return {
                    'success': True, 'document_id': self.document_id,
                    'handles': [info['handle']], 'entities': [info],
                    'evidence': {'construction': 'ordinary_cad_polyline', 'closed': bool(info.get('Closed', False))},
                    'validation': {'type': True, 'properties': True, 'reopen': 'pending'},
                }
            from .parts import execute_part
            return execute_part(self, op, args)

        if op == 'document.new':
            path = _cad.safe_path(args['path'])
            if path.exists():
                raise ValueError('Refusing to overwrite existing DWG')
            if not self.diagnose()['tianzheng_loaded']:
                raise ValueError('Tianzheng ARX not detected')
            template = Path(_cad.TEMPLATE)
            if not template.is_file():
                raise ValueError(f'Tianzheng template DWT not found: {template}')
            path.parent.mkdir(parents=True, exist_ok=True)
            def create():
                res = self.client.call('doc_new', {'path': str(path), 'template': str(template)}, timeout=45.0)
                self.document_id = str(uuid.uuid4())
                self.path = path
                self.owned_doc = res.get('documentId')
            _cad.guarded_mutation(create)
            return {'document_id': self.document_id, 'path': str(path)}

        if op == 'document.close':
            return self._close_owned()

        if op == 'document.readback':
            path = _cad.readback_path(args['path'])
            req = {'path': str(path), 'handles': list(args['handles'])}
            if args.get('include_dxf'):
                req['includeDxf'] = True
            return self.client.call('doc_readback', req)

        if op == 'document.list':
            path = _cad.readback_path(args['path'])
            req = {'path': str(path), 'limit': int(args['limit'])}
            if args.get('after_handle'):
                req['after_handle'] = args['after_handle']
            return self.client.call('doc_list', req)

        self.guard()
        if op == 'wall.find':
            matches = []
            for e in self.entities().values():
                if e.ObjectName != 'TDbWall':
                    continue
                info = self.describe(e)
                if 'bounds' in info:
                    lo, hi = info['bounds']
                    if all(lo[i] - 0.01 <= args['point'][i] <= hi[i] + 0.01 for i in (0, 1)):
                        matches.append(info)
            if len(matches) != 1:
                raise ValueError(f'Wall query must identify exactly one current wall; got {len(matches)}')
            return {'document_id': self.document_id, 'handles': [matches[0]['handle']], 'entities': matches}

        if op == 'document.save':
            _cad.guarded_mutation(lambda: self.client.call('doc_save', {}, timeout=45.0))
            return {'path': str(self.path), 'document_id': self.document_id}

        if op == 'document.reopen':
            res = _cad.guarded_mutation(lambda: self.client.call('doc_reopen', {'path': str(self.path)}, timeout=45.0))
            self.owned_doc = res.get('documentId')
            entities = [self.describe(_NativeEntity(item)) for item in res.get('entities', [])]
            return {'path': str(self.path), 'document_id': self.document_id, 'entities': entities}

        if op == 'entity.get':
            return self.describe(self.entity(**args))

        if op == 'entity.verify':
            entities = [self.entity(h, args.get('document_id')) for h in args['handles']]
            if any(e.ObjectName != args['object_name'] for e in entities):
                raise ValueError('Object type mismatch')
            return {'entities': [self.describe(e) for e in entities]}

        _cad.require_drawing_window(self.hwnd)
        before = self.entities()
        join_tolerance = [0, 0]
        end_trims = (0, 0)
        if op == 'wall.create':
            axis = 0 if abs(args['end'][0] - args['start'][0]) > 1e-6 else 1
            endpoints = sorted((args['start'], args['end']), key=lambda p: p[axis])
            adjacent_walls = []
            for e in before.values():
                if e.ObjectName != 'TDbWall':
                    continue
                info = self.describe(e)
                if 'bounds' not in info:
                    continue
                adjacent_walls.append(info)
                lo, hi = info['bounds']
                for i, p in enumerate(endpoints):
                    if all(lo[k] - 0.01 <= p[k] <= hi[k] + 0.01 for k in (0, 1)):
                        lw = float(info.get('LeftWidth', 120.0))
                        rw = float(info.get('RightWidth', 120.0))
                        join_tolerance[i] = max(join_tolerance[i], lw, rw)
            end_trims = _cad.wall_endpoint_trims(args, adjacent_walls)

        expected = {'wall.create': 'TDbWall', 'roof.create': 'TDbSlopeRoof'}[op]
        try:
            if op == 'roof.create':
                res = self.client.call('add_polyline', {'points': [p[:2] for p in args['boundary']], 'closed': True})
                h = str(res['handle'])
                self.run_command(command_payload(op, args, boundary_handle=h))
            else:
                if op == 'wall.create':
                    self.frame_wall(args)
                    # On T20 V6, closing the 4th wall auto-ends the chain so a second
                    # blank Enter repeats TGWall. Use Ctrl-C (\x03\x03) to exit cleanly
                    # whether or not Tianzheng auto-closed the loop, with OSMODE=0.
                    old_osmode = int(float(self.doc.GetVariable('OSMODE')))
                    if old_osmode:
                        self.doc.SetVariable('OSMODE', 0)
                    try:
                        s_pt = ','.join(str(x) for x in args['start'])
                        e_pt = ','.join(str(x) for x in args['end'])
                        self.run_command(f'TGWall\n{s_pt}\n{e_pt}\n', cancel_after=True)
                    finally:
                        if old_osmode:
                            try:
                                self.doc.SetVariable('OSMODE', old_osmode)
                            except Exception:
                                pass
                else:
                    self.run_command(command_payload(op, args))
            after = self.entities()
            if op == 'roof.create' and h in after:
                raise _cad.OutcomeUnknown('Roof boundary was not consumed; selection outcome requires inspection')
            new = [e for h, e in after.items() if h not in before and e.ObjectName == expected]
            effects = {}
            if op == 'wall.create':
                infos = [self.describe(e) for e in new]
                # Backfill default LeftWidth/RightWidth from bounds if in-proc COM is absent
                for info in infos:
                    if 'bounds' in info and not {'LeftWidth', 'RightWidth'} <= info.keys():
                        lo, hi = info['bounds']
                        dx = abs(args['end'][0] - args['start'][0])
                        dy = abs(args['end'][1] - args['start'][1])
                        thick = (hi[1] - lo[1]) if dx >= dy else (hi[0] - lo[0])
                        info.setdefault('LeftWidth', round(thick / 2.0, 3))
                        info.setdefault('RightWidth', round(thick / 2.0, 3))
                selected = _cad.select_wall_segments(infos, args, join_tolerance, end_trims=end_trims)
                chosen = [after[item['handle']] for item in selected]
                selected_handles = {item['handle'] for item in selected}
                effects = {
                    'additional_wall_handles': [i['handle'] for i in infos if i['handle'] not in selected_handles],
                    'removed_handles': sorted(set(before) - set(after)),
                }
                # Apply requested wall widths via in-process property setter when provided
                prop_map = {'left_width': 'LeftWidth', 'right_width': 'RightWidth'}
                for ent in chosen:
                    for key, prop in prop_map.items():
                        if key in args:
                            setattr(ent, prop, float(args[key]))
                            if abs(float(getattr(ent, prop)) - float(args[key])) > 1e-6:
                                raise _cad.OutcomeUnknown(f'{prop} readback mismatch')
                if len(selected) > 1 or any(end_trims):
                    axis = 0 if abs(args['end'][0] - args['start'][0]) > 1e-6 else 1
                    a, b = sorted((args['start'][axis], args['end'][axis]))
                    segments = [self.describe(ent) for ent in chosen]
                    segments = _cad.select_wall_segments(segments, args, join_tolerance, end_trims=end_trims)
                    span = [segments[0]['bounds'][0][axis], segments[-1]['bounds'][1][axis]]
                    effects['wall_span'] = {
                        'axis': 'x' if axis == 0 else 'y',
                        'requested_mm': [a, b],
                        'readback_mm': span,
                        'endpoint_shift_mm': [span[0] - a, span[1] - b],
                        'endpoint_snap_allowance_mm': list(end_trims),
                    }
                if len(selected) == 1:
                    self.created_walls[selected[0]['handle'].upper()] = {
                        'start': list(args['start']),
                        'end': list(args['end']),
                        'document_id': self.document_id,
                    }
            else:
                if len(new) != 1:
                    raise _cad.OutcomeUnknown(f'Expected one new {expected}; got {len(new)}')
                chosen = [new[0]]
            descriptions = [self.describe(e) for e in chosen]
            return {
                'success': True,
                'document_id': self.document_id,
                'handles': [d['handle'] for d in descriptions],
                'entities': descriptions,
                'effects': effects,
                'validation': {'type': True, 'properties': True, 'reopen': 'pending'},
            }
        except Exception as exc:
            if isinstance(exc, (_cad.OutcomeUnknown, _cad.CommandNotSent)):
                raise
            raise _cad.OutcomeUnknown(str(exc)) from exc
