#!/usr/bin/env python3
"""Read-only MomentFlow library adapter, with CLI and stdio MCP entry points."""
import argparse
import json
import os
from pathlib import Path
import subprocess
import sys
import time
import uuid
import stat


def library_root():
    override = os.environ.get('MOMENTFLOW_ROOT')
    if override:
        return Path(override).expanduser().resolve()
    try:
        result = subprocess.run(['defaults', 'read', 'local.momentflow.app', 'library.root'], capture_output=True, text=True, check=True)
        if result.stdout.strip():
            return Path(result.stdout.strip()).expanduser().resolve()
    except (OSError, subprocess.CalledProcessError):
        pass
    return Path.home() / 'Desktop' / 'MomentFlow'


def load_library():
    root = library_root()
    if not root.is_dir() or not (root / 'index.jsonl').is_file():
        raise ValueError(f'MomentFlow library index not found: {root / "index.jsonl"}')
    rows = []
    for number, line in enumerate((root / 'index.jsonl').read_text(encoding='utf-8').splitlines(), start=1):
        if line.strip():
            try:
                rows.append(json.loads(line))
            except json.JSONDecodeError as exc:
                raise ValueError(f'Invalid index line {number}: {exc}') from exc
    return root, rows


def resolve_files(root, row):
    files = {}
    for key, name in (row.get('files') or {}).items():
        if not name:
            continue
        path = (root / name).resolve()
        if path.is_relative_to(root):
            files[key] = {'path': str(path), 'exists': path.is_file()}
    return {**row, 'localFiles': files}


def status():
    root, rows = load_library()
    running = subprocess.run(['pgrep', '-fx', str(Path.home() / 'Applications/MomentFlow.app/Contents/MacOS/MomentFlow')], capture_output=True).returncode == 0
    return {'root': str(root), 'index': str(root / 'index.jsonl'), 'count': len(rows), 'clips': sum(r.get('kind') == 'clip' for r in rows), 'markers': sum(r.get('kind') == 'marker' for r in rows), 'appRunning': running}


def search(query='', kind=None, limit=20, offset=0):
    if kind not in (None, 'clip', 'marker'):
        raise ValueError('kind must be clip or marker')
    if not isinstance(limit, int) or not 1 <= limit <= 500 or not isinstance(offset, int) or offset < 0:
        raise ValueError('limit must be 1–500 and offset nonnegative')
    root, rows = load_library()
    needle = query.casefold()
    matches = [row for row in rows if (not kind or row.get('kind') == kind) and (not needle or any(needle in str(row.get(k) or '').casefold() for k in ('id', 'appName', 'windowTitle', 'note', 'createdAt')))]
    matches.sort(key=lambda row: row.get('createdAt', ''), reverse=True)
    return {'total': len(matches), 'offset': offset, 'items': [resolve_files(root, row) for row in matches[offset:offset + limit]]}


def get(id):
    root, rows = load_library()
    for row in rows:
        if row.get('id') == id:
            return resolve_files(root, row)
    raise ValueError(f'Unknown moment ID: {id}')


def recording_command(action):
    root = Path(os.environ.get('MOMENTFLOW_CONTROL_ROOT', str(Path.home() / 'Library' / 'Application Support' / 'MomentFlow' / 'agent-control'))).expanduser()
    try:
        metadata = root.lstat()
    except FileNotFoundError as exc:
        raise ValueError('Native recording-control extension is not deployed in the running MomentFlow app') from exc
    if not stat.S_ISDIR(metadata.st_mode) or stat.S_IMODE(metadata.st_mode) != 0o700 or metadata.st_uid != os.getuid():
        raise ValueError('Insecure MomentFlow command directory')
    id = str(uuid.uuid4())
    request = root / f'{id}.request'
    response = root / f'{id}.reply'
    temporary = root / f'{id}.tmp'
    started = time.time()
    try:
        with temporary.open('x', encoding='utf-8') as stream:
            json.dump({'id': id, 'action': action, 'createdAt': started}, stream)
        temporary.replace(request)
        deadline = time.monotonic() + (120 if action == 'stop' else 15)
        while time.monotonic() < deadline:
            if response.is_file():
                return json.loads(response.read_text(encoding='utf-8'))
            time.sleep(0.1)
        raise ValueError('MomentFlow did not reply; recording state is uncertain. Query status before retrying.')
    finally:
        for path in (temporary, request, response):
            path.unlink(missing_ok=True)


def recording_status():
    return recording_command('status')


def recording_start():
    return recording_command('start')


def recording_stop():
    return recording_command('stop')


TOOLS = {
    'momentflow_status': (status, 'Check the local MomentFlow library and app status.', {}),
    'momentflow_search': (search, 'Search clip and marker metadata, notes, window titles, and local media paths.', {'query': {'type': 'string'}, 'kind': {'type': 'string', 'enum': ['clip', 'marker']}, 'limit': {'type': 'integer', 'minimum': 1, 'maximum': 500}, 'offset': {'type': 'integer', 'minimum': 0}}),
    'momentflow_recording_status': (recording_status, 'Get live recording phase from the native control extension; requires native bridge deployment.', {}),
    'momentflow_recording_start': (recording_start, 'Start recording the current foreground window using the app settings; requires native bridge deployment.', {}),
    'momentflow_recording_stop': (recording_stop, 'Stop the current recording, wait for finalization, and return saved file path; requires native bridge deployment.', {}),
    'momentflow_get': (get, 'Read metadata and existing media file paths for an exact moment ID.', {'id': {'type': 'string'}}),
}


def send(response):
    print(json.dumps(response, ensure_ascii=False), flush=True)


def serve():
    for line in sys.stdin:
        request_id = None
        try:
            request = json.loads(line)
            request_id = request.get('id')
            method, params = request.get('method'), request.get('params', {})
            if request_id is None:
                continue
            if method == 'initialize':
                version = params.get('protocolVersion', '2024-11-05')
                supported = {'2024-11-05', '2025-03-26', '2025-06-18', '2025-11-25'}
                result = {'protocolVersion': version if version in supported else '2025-11-25', 'capabilities': {'tools': {}}, 'serverInfo': {'name': 'momentflow-local', 'version': '1.0.0'}}
            elif method == 'ping':
                result = {}
            elif method == 'tools/list':
                result = {'tools': [{'name': name, 'description': spec[1], 'inputSchema': {'type': 'object', 'properties': spec[2], 'required': ['id'] if name == 'momentflow_get' else [], 'additionalProperties': False}, 'annotations': {'readOnlyHint': name not in ('momentflow_recording_start', 'momentflow_recording_stop')}} for name, spec in TOOLS.items()]}
            elif method == 'tools/call':
                try:
                    function = TOOLS[params['name']][0]
                    payload = function(**params.get('arguments', {}))
                    result = {'content': [{'type': 'text', 'text': json.dumps(payload, ensure_ascii=False)}]}
                except (ValueError, KeyError, TypeError, OSError) as exc:
                    result = {'isError': True, 'content': [{'type': 'text', 'text': str(exc)}]}
            else:
                send({'jsonrpc': '2.0', 'id': request_id, 'error': {'code': -32601, 'message': 'Method not found'}})
                continue
            send({'jsonrpc': '2.0', 'id': request_id, 'result': result})
        except (ValueError, KeyError, TypeError, OSError) as exc:
            send({'jsonrpc': '2.0', 'id': request_id, 'error': {'code': -32602, 'message': str(exc)}})


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest='command', required=True)
    commands.add_parser('status')
    commands.add_parser('mcp')
    commands.add_parser('recording-status')
    commands.add_parser('recording-start')
    commands.add_parser('recording-stop')
    search_parser = commands.add_parser('search')
    search_parser.add_argument('--query', default='')
    search_parser.add_argument('--kind', choices=['clip', 'marker'])
    search_parser.add_argument('--limit', type=int, default=20)
    search_parser.add_argument('--offset', type=int, default=0)
    get_parser = commands.add_parser('get')
    get_parser.add_argument('id')
    args = vars(parser.parse_args())
    command = args.pop('command')
    if command == 'mcp':
        serve()
    else:
        try:
            send({'status': status, 'search': search, 'get': get, 'recording-status': recording_status, 'recording-start': recording_start, 'recording-stop': recording_stop}[command](**args))
        except (ValueError, OSError) as exc:
            parser.exit(1, str(exc) + '\n')


if __name__ == '__main__':
    main()
