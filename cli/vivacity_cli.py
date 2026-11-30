"""Simulation-only client for Vivacity, with a local experiment library."""
import argparse
from contextlib import contextmanager
import json
import math
import os
from pathlib import Path
import re
import secrets
import sqlite3
import sys
import time
from urllib.error import HTTPError
from urllib.parse import quote, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

VERSION = '0.1.0'
DEFAULT_RUNTIME = 'https://demo.tryvivacity.com/runtime'
HISTORY_SCHEMA = 'vivacity.cli-history/1.0'
ACTIVE = {'active', 'stopping'}
MAX_ARCHIVE = 16 * 1024 * 1024
KINDS = ('workspace', 'factory', 'humanoid', 'import', 'cli')
STATUS = re.compile(r'[a-z][a-z0-9_-]{0,39}')
IDENTIFIER = re.compile(r'[a-zA-Z0-9_-]{1,128}')
MEASUREMENTS = ('simulation_steps', 'physics_wall_seconds', 'job_wall_seconds', 'sim_time_s',
                'goal_error_m', 'validation_count', 'successful_validations')


def runtime_url(value):
    if not isinstance(value, str):
        raise ValueError('A runtime URL must be a string.')
    parsed = urlsplit(value)
    loopback = parsed.hostname in {'127.0.0.1', 'localhost', '::1'}
    if (not parsed.hostname or parsed.username is not None or parsed.password is not None
            or parsed.query or parsed.fragment or
            not (parsed.scheme == 'https' or parsed.scheme == 'http' and loopback)):
        raise ValueError('Use an HTTPS runtime URL or an HTTP loopback address.')
    return value.rstrip('/')


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


class RuntimeClient:
    def __init__(self, origin, token=None):
        self.origin = runtime_url(origin)
        self.token = token
        self.client = build_opener(NoRedirect())

    def request(self, path, payload=None, *, method='GET', timeout=25):
        headers = {'Accept': 'application/json'}
        if self.token:
            headers['X-Session-Token'] = self.token
        data = None
        if payload is not None:
            data = json.dumps(payload, allow_nan=False).encode('utf-8')
            headers['Content-Type'] = 'application/json'
        request = Request(self.origin + path, data=data, headers=headers, method=method)
        try:
            with self.client.open(request, timeout=timeout) as response:
                body = response.read(MAX_ARCHIVE + 1)
                if len(body) > MAX_ARCHIVE:
                    raise ValueError('Runtime response exceeds the CLI read limit.')
                return json.loads(body)
        except HTTPError as error:
            try:
                message = json.loads(error.read(16384)).get('detail')
            except (ValueError, AttributeError):
                message = None
            message = message if isinstance(message, str) else 'Check the runtime URL and simulation parameters.'
            raise ValueError(f'Runtime request failed (HTTP {error.code}). {safe_text(message, 240)}') from None


def state_path():
    override = os.environ.get('VIVACITY_CLI_HOME')
    if override:
        return Path(override).expanduser()
    if os.name == 'nt' and os.environ.get('LOCALAPPDATA'):
        return Path(os.environ['LOCALAPPDATA']) / 'Vivacity' / 'cli'
    return Path(os.environ.get('XDG_DATA_HOME', Path.home() / '.local' / 'share')) / 'vivacity-cli'


@contextmanager
def library():
    folder = state_path()
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    path = folder / 'experiments.sqlite3'
    fd = os.open(path, os.O_CREAT | os.O_WRONLY, 0o600)
    os.close(fd)
    database = sqlite3.connect(path)
    try:
        with database:
            database.execute('''CREATE TABLE IF NOT EXISTS records(
                runtime TEXT, kind TEXT, id TEXT, result TEXT NOT NULL,
                PRIMARY KEY(runtime, kind, id))''')
            yield database
    finally:
        database.close()


def safe_text(value, length=120):
    return ''.join(character for character in value if character.isprintable())[:length] if isinstance(value, str) else ''


def number(value):
    try:
        return value if type(value) in (int, float) and math.isfinite(value) else None
    except OverflowError:
        return None


def normalize(record, origin):
    if not isinstance(record, dict):
        raise ValueError('Invalid history record.')
    identifier, kind, status = record.get('id'), record.get('kind'), record.get('status')
    if (not isinstance(identifier, str) or not IDENTIFIER.fullmatch(identifier) or kind not in KINDS
            or not isinstance(status, str) or not STATUS.fullmatch(status)):
        raise ValueError('A history record has an invalid ID, source, or status.')
    measurements = record.get('measurements')
    measurements = measurements if isinstance(measurements, dict) else {}
    return {'id': identifier, 'kind': kind, 'runtime': origin, 'status': status,
            'backend': safe_text(record.get('backend')), 'task': safe_text(record.get('task')),
            'created_unix_s': number(record.get('created_unix_s')),
            'success': record.get('success') if type(record.get('success')) is bool else None,
            'detail': safe_text(record.get('detail'), 250),
            'measurements': {key: measurements[key] for key in MEASUREMENTS
                             if number(measurements.get(key)) is not None}}


def save_records(records):
    with library() as database:
        database.executemany('''INSERT INTO records VALUES (?,?,?,?)
            ON CONFLICT(runtime,kind,id) DO UPDATE SET result=excluded.result''',
            ((row['runtime'], row['kind'], row['id'], json.dumps(row, allow_nan=False)) for row in records))


def import_history(path):
    with path.open('rb') as source:
        payload = source.read(MAX_ARCHIVE + 1)
    if len(payload) > MAX_ARCHIVE:
        raise ValueError('History file exceeds 16 MiB.')
    archive = json.loads(payload)
    if not isinstance(archive, dict) or archive.get('schema_version') != HISTORY_SCHEMA or not isinstance(archive.get('records'), list):
        raise ValueError('Choose a Vivacity CLI history file from Records.')
    origin = runtime_url(archive.get('runtime', ''))
    records = [normalize(record, origin) for record in archive['records']]
    save_records(records)
    unavailable = archive.get('unavailable', [])
    return {'imported_records': len(records), 'runtime': origin,
            'unavailable': [safe_text(item, 200) for item in unavailable] if isinstance(unavailable, list) else []}


def history(kind=None):
    with library() as database:
        if kind:
            rows = database.execute('SELECT result FROM records WHERE kind=?', (kind,))
        else:
            rows = database.execute('SELECT result FROM records')
        return sorted((json.loads(row[0]) for row in rows),
                      key=lambda row: row['created_unix_s'] or 0, reverse=True)


def inspect(identifier):
    records = history()
    exact = [row for row in records if row['id'] == identifier]
    matches = exact or [row for row in records if row['id'].startswith(identifier)]
    if len(matches) != 1:
        raise ValueError('The experiment ID is ambiguous.' if matches else 'No matching record. Run a simulation or import browser history.')
    return matches[0]


def poll(client, path, session, timeout):
    deadline = time.monotonic() + timeout
    while session['status'] in ACTIVE:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError('The simulation did not finish within the requested time.')
        time.sleep(min(1, remaining))
        session = client.request(path, timeout=max(0.1, min(25, remaining)))
    return session


def run(args):
    client = RuntimeClient(args.runtime, secrets.token_hex(32))
    health = client.request('/health')
    backend = 'cloth' if args.task == 'cloth' else 'mujoco'
    if not isinstance(health.get('backends'), dict) or backend not in health['backends']:
        raise ValueError(f'The requested runtime does not advertise {backend}.')
    config = {} if backend == 'cloth' else {'task': args.task, 'obstacle_enabled': False}
    if args.config:
        with args.config.open('rb') as source:
            raw = source.read(65537)
        if len(raw) > 65536:
            raise ValueError('Simulation configuration exceeds 64 KiB.')
        custom = json.loads(raw)
        if not isinstance(custom, dict):
            raise ValueError('A configuration must be a JSON object.')
        config.update(custom)
        if backend == 'mujoco':
            config['task'] = args.task
    try:
        timeout = float(args.timeout)
        if not math.isfinite(timeout) or timeout <= 0:
            raise ValueError
    except (TypeError, ValueError):
        raise ValueError('The timeout must be a positive finite number.') from None

    setup = {'backend': backend, 'seed': args.seed, 'config': config, 'max_cycles': 1,
             'realtime_execution': False}
    if backend == 'cloth':
        setup.update(search_candidates=50, physics_budget=3)
    elif args.task == 'pick_place':
        budget = min(3, health.get('limits', {}).get('max_physics_trials', 3))
        if budget < 3:
            raise ValueError('The runtime cannot meet the minimum pick-and-place physics budget.')
        setup.update(search_candidates=64, physics_budget=budget, adaptive_trials=True)

    session = client.request('/v1/sessions', setup, method='POST', timeout=60)
    path = '/v1/sessions/' + quote(session['id'], safe='')
    record = {'id': session['id'], 'kind': 'cli', 'backend': backend, 'task': args.task,
              'status': session['status'], 'created_unix_s': session.get('started_unix_s')}
    finished = False
    try:
        session = poll(client, path, session, timeout)
        finished = True
        record['status'] = session['status']
        record['detail'] = session.get('error')
        if session.get('experiment_id'):
            eid = session['experiment_id']
            exp_path = '/v1/experiments/' + quote(eid, safe='')
            experiment = client.request(exp_path)
            selected = experiment.get('selected_branch_id')
            evaluation = (experiment.get('result') or {}).get('execution_evaluation')
            if evaluation is None and selected:
                branches = client.request(exp_path + '/branches')
                evaluation = next((branch['evaluation'] for branch in branches if branch['id'] == selected), None)
            record.update(id=eid, status=experiment['status'], detail=experiment.get('error'),
                          measurements=experiment.get('performance') or {})
            if evaluation and type(evaluation.get('success')) is bool:
                record['success'] = evaluation['success']
                record['detail'] = record['detail'] or evaluation.get('status')
                if number(evaluation.get('goal_error_m')) is not None:
                    record['measurements']['goal_error_m'] = evaluation['goal_error_m']
    except (KeyboardInterrupt, OSError, ValueError):
        if not finished:
            try:
                stopped = client.request(path + '/stop', method='POST', timeout=5)
                record['status'] = stopped['status']
            except (OSError, ValueError):
                record['detail'] = 'The simulation stop could not be confirmed.'
        raise
    finally:
        save_records([normalize(record, client.origin)])
    return normalize(record, client.origin)


def interface():
    cli = argparse.ArgumentParser(prog='vivacity', description='Run physics simulations and inspect recorded Vivacity experiments.')
    cli.add_argument('--version', action='version', version=f'%(prog)s {VERSION}')
    cli.add_argument('--runtime', default=os.environ.get('VIVACITY_RUNTIME_URL', DEFAULT_RUNTIME),
                     help='runtime base URL for commands that connect')
    cli.add_argument('--json', action='store_true', help='print machine-readable JSON')
    sub = cli.add_subparsers(dest='command', required=True, metavar='COMMAND')
    sub.add_parser('commands', help='show every command and global option')
    sub.add_parser('runtimes', help='query the configured runtime and list its simulation engines')
    sub.add_parser('doctor', help='check runtime connectivity and report the local history directory')
    ingest = sub.add_parser('import', help='import a CLI history download from the browser Records page')
    ingest.add_argument('file', type=Path)
    past = sub.add_parser('history', help='list imported and CLI-run simulations')
    past.add_argument('--kind', choices=KINDS)
    show = sub.add_parser('inspect', help='show one experiment by ID or unique ID prefix')
    show.add_argument('id')
    simulate = sub.add_parser('run', help='start a real simulation and wait for its result')
    simulate.add_argument('task', choices=('reach', 'pick_place', 'cloth'))
    simulate.add_argument('--seed', type=int, default=7)
    simulate.add_argument('--config', type=Path, help='optional simulator configuration JSON')
    simulate.add_argument('--timeout', type=float, default=240, help='maximum wait in seconds')
    return cli


def output(args, value):
    if args.json or not isinstance(value, list):
        print(json.dumps(value, indent=2, ensure_ascii=True, allow_nan=False))
    elif not value:
        print('No records saved. Export CLI history from the browser Records page, then run vivacity import FILE.')
    else:
        for row in value:
            duration = row['measurements'].get('simulation_steps')
            steps = f'  {duration:,} steps' if duration is not None else ''
            verdict = {True: 'PASS', False: 'FAIL', None: ''}[row['success']]
            print(f"{row['id']}  {row['kind']}  {row['task'] or row['backend']}  {row['status']} {verdict}{steps}")


def main(argv=None):
    cli = interface()
    args = cli.parse_args(argv)
    try:
        if args.command == 'commands':
            cli.print_help()
            return 0
        if args.command in ('runtimes', 'doctor'):
            client = RuntimeClient(args.runtime)
            response = client.request('/health')
            data = {'runtime': client.origin, 'status': response.get('status'),
                    'backends': response.get('backends', {}), 'limits': response.get('limits', {}),
                    'recorded_runtimes': sorted({row['runtime'] for row in history()})}
            if args.command == 'doctor':
                data['history_directory'] = str(state_path())
            output(args, data)
            return 0 if response.get('status') == 'ok' else 1
        if args.command == 'import':
            value = import_history(args.file)
        elif args.command == 'history':
            value = history(args.kind)
        elif args.command == 'inspect':
            value = inspect(args.id)
        else:
            value = run(args)
        output(args, value)
        return int(args.command == 'run' and value['success'] is not True)
    except KeyboardInterrupt:
        print('Simulation interrupted.', file=sys.stderr)
        return 130
    except (OSError, ValueError, sqlite3.Error, KeyError, TypeError) as error:
        print(f'vivacity: {error}', file=sys.stderr)
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
