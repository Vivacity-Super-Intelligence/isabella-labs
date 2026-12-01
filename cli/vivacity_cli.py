"""Simulation-only client for Vivacity, with a local experiment library."""
import argparse
from contextlib import contextmanager
from http.client import HTTPException
import json
import math
import os
from pathlib import Path
import re
import secrets
import sqlite3
import subprocess
import sys
import time
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

VERSION = '0.3.0'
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


class TemporaryRuntimeError(OSError):
    pass


def status_read(client, path, deadline, *, on_wait=None):
    while True:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError('The runtime did not respond before the deadline.')
        try:
            return client.request(path, timeout=min(20, remaining))
        except TemporaryRuntimeError:
            if deadline - time.monotonic() <= 1:
                raise TimeoutError('The runtime did not respond before the deadline.') from None
            if on_wait:
                on_wait()
            time.sleep(min(2, max(0, deadline-time.monotonic())))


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
            if isinstance(message, list):
                errors = [f"{'.'.join(map(str, item.get('loc', ())))}: {item.get('msg', '')}"
                          for item in message[:3] if isinstance(item, dict)]
                message = ' | '.join(errors)
            message = message if isinstance(message, str) and message else 'Check the runtime URL and simulation parameters.'
            failure = TemporaryRuntimeError if error.code in (502, 503, 504) and method == 'GET' else ValueError
            raise failure(f'Runtime request failed (HTTP {error.code}). {safe_text(message, 240)}') from None
        except (TimeoutError, ConnectionError, HTTPException, URLError):
            if method == 'GET':
                raise TemporaryRuntimeError(f'Reading {path} timed out or lost the connection.') from None
            raise OSError(f'{method} {path} could not be confirmed. Check the runtime before retrying.') from None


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


def poll(client, path, session, deadline, report):
    next_update = time.monotonic() + 12
    while session['status'] in ACTIVE:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError('The simulation did not finish within the requested time.')
        if time.monotonic() >= next_update:
            report('Physics is running...' if session.get('experiment_id') else 'Waiting for the simulation worker...')
            next_update = time.monotonic() + 12
        time.sleep(min(1, remaining))
        session = status_read(client, path, deadline)
    return session


def replay_command(args):
    from vivacity_replay import cache_path, play, read
    if args.file:
        path = args.file
    elif args.id != 'latest':
        path = cache_path(inspect(args.id)['id'])
    else:
        path = next((candidate for row in history() if row['kind'] == 'cli'
                     and (candidate := cache_path(row['id'])).is_file()), None)
    if path is None or not path.is_file():
        raise ValueError('No recorded replay. Run a simulation or use vivacity replay --file with a browser branch JSON.')
    if not math.isfinite(args.speed) or not 0 < args.speed <= 16:
        raise ValueError('Replay speed must be greater than zero and at most 16.')
    play(read(path), view=args.view, speed=args.speed, hold=args.hold)


def open_replay(identifier):
    if os.name != 'nt' or not sys.stdout.isatty():
        return False
    try:
        environment = os.environ.copy()
        if environment.get('TERM') == 'dumb':
            environment.pop('TERM')
        subprocess.Popen([sys.executable, '-m', 'vivacity_cli', 'replay', identifier, '--hold'],
                         creationflags=subprocess.CREATE_NEW_CONSOLE, env=environment)
        return True
    except OSError:
        return False


def run(args):
    client = RuntimeClient(args.runtime, secrets.token_hex(32))
    report = (lambda message: print(message, file=sys.stderr, flush=True)) if not args.json else (lambda _: None)
    report('Connecting to Vivacity...')
    health = status_read(client, '/health', time.monotonic()+90)
    backend = 'cloth' if args.task == 'cloth' else 'mujoco'
    if not isinstance(health.get('backends'), dict) or backend not in health['backends']:
        raise ValueError(f'The requested runtime does not advertise {backend}.')
    # A cloth-specific field disambiguates the API's config union.
    config = {'side_length': 0.4} if backend == 'cloth' else {'task': args.task, 'obstacle_enabled': False}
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

    report(f'Starting {args.task.replace("_", "-")} physics (seed {args.seed})...')
    session = client.request('/v1/sessions', setup, method='POST', timeout=65)
    report('Simulation accepted. Waiting for measured results...')
    path = '/v1/sessions/' + quote(session['id'], safe='')
    record = {'id': session['id'], 'kind': 'cli', 'backend': backend, 'task': args.task,
              'status': session['status'], 'created_unix_s': session.get('started_unix_s')}
    finished = False
    try:
        session = poll(client, path, session, time.monotonic()+timeout, report)
        finished = True
        record['status'] = session['status']
        record['detail'] = session.get('error')
        if session.get('experiment_id'):
            eid = session['experiment_id']
            exp_path = '/v1/experiments/' + quote(eid, safe='')
            experiment = status_read(client, exp_path, time.monotonic()+40)
            result = experiment.get('result') or {}
            selected = result.get('execution_branch_id') or experiment.get('selected_branch_id')
            evaluation = result.get('execution_evaluation')
            if evaluation is None and selected:
                branches = status_read(client, exp_path + '/branches', time.monotonic()+40)
                evaluation = next((branch['evaluation'] for branch in branches if branch['id'] == selected), None)
            record.update(id=eid, status=experiment['status'], detail=experiment.get('error'),
                          measurements=experiment.get('performance') or {})
            if evaluation and type(evaluation.get('success')) is bool:
                record['success'] = evaluation['success']
                record['detail'] = record['detail'] or evaluation.get('status')
                if number(evaluation.get('goal_error_m')) is not None:
                    record['measurements']['goal_error_m'] = evaluation['goal_error_m']
            if not args.no_replay:
                from vivacity_replay import fetch, save
                try:
                    save(eid, fetch(client, exp_path, experiment))
                except (OSError, ValueError, KeyError, TypeError) as error:
                    report(f'Replay unavailable: {error}')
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
    cli = argparse.ArgumentParser(prog='vivacity', description='Run physics simulations and inspect recorded Vivacity experiments.',
                                  epilog='Quick start: vivacity run    |    vivacity run pick-place    |    vivacity replay')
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
    simulate.add_argument('task', nargs='?', default='reach', choices=('reach', 'pick-place', 'pick_place', 'cloth'),
                          help='simulation to run (default: reach)')
    simulate.add_argument('--seed', type=int, default=7)
    simulate.add_argument('--config', type=Path, help='optional simulator configuration JSON')
    simulate.add_argument('--timeout', type=float, default=300, help='maximum physics wait in seconds')
    simulate.add_argument('--no-replay', action='store_true', help='skip downloading and opening the replay')
    replay = sub.add_parser('replay', help='show the latest or a selected measured trajectory in ASCII')
    replay.add_argument('id', nargs='?', default='latest', help='experiment ID or unique prefix')
    replay.add_argument('--file', type=Path, help='workspace branch JSON downloaded from the browser')
    replay.add_argument('--view', default='iso', choices=('iso', 'xz', 'xy'), help='3D angle (iso), side (xz), or overhead (xy)')
    replay.add_argument('--speed', type=float, default=1.0, help='playback speed multiplier')
    replay.add_argument('--hold', action='store_true', help=argparse.SUPPRESS)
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
        if args.command == 'replay':
            replay_command(args)
            return 0
        if args.command == 'import':
            value = import_history(args.file)
        elif args.command == 'history':
            value = history(args.kind)
        elif args.command == 'inspect':
            value = inspect(args.id)
        elif args.command == 'run':
            args.task = args.task.replace('-', '_')
            value = run(args)
            if args.json:
                output(args, value)
            else:
                verdict = {True: 'PASS', False: 'FAIL', None: 'INCOMPLETE'}[value['success']]
                detail = f" ({value['detail'].replace('_', ' ')})" if value['detail'] else ''
                print(f"{verdict}  {value['task'].replace('_', '-')}  {value['status']}{detail}")
                print(f"Experiment {value['id']}")
                steps = value['measurements'].get('simulation_steps')
                if steps is not None:
                    print(f"{steps:,} measured physics steps")
                if not args.no_replay:
                    from vivacity_replay import cache_path
                    if cache_path(value['id']).is_file() and not open_replay(value['id']):
                        print(f"Replay from another terminal: vivacity replay {value['id']}")
            return int(value['success'] is not True)
        output(args, value)
        return 0
    except KeyboardInterrupt:
        print('Simulation interrupted.', file=sys.stderr)
        return 130
    except (OSError, ValueError, sqlite3.Error, KeyError, TypeError) as error:
        print(f'vivacity: {error}', file=sys.stderr)
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
