import importlib.util
import json
from pathlib import Path

import pytest

CLI_PATH = Path(__file__).resolve().parents[1] / 'cli' / 'vivacity_cli.py'
SPEC = importlib.util.spec_from_file_location('vivacity_cli', CLI_PATH)
cli = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(cli)


@pytest.fixture(autouse=True)
def local_home(tmp_path, monkeypatch):
    monkeypatch.setenv('VIVACITY_CLI_HOME', str(tmp_path / 'records'))


def write_archive(path, records):
    path.write_text(json.dumps({'schema_version': cli.HISTORY_SCHEMA,
                                'runtime': 'https://demo.tryvivacity.com/runtime',
                                'records': records, 'unavailable': ['One source expired.']}), encoding='utf-8')


def test_import_and_inspect_without_copying_credentials(tmp_path, capsys):
    archive = tmp_path / 'browser.json'
    example = {'id': 'test-run-1', 'kind': 'workspace', 'status': 'completed',
               'backend': 'mujoco', 'measurements': {'simulation_steps': 42, 'authorization': 123},
               'success': True, 'session_token': 'example-capability-should-not-be-copied'}
    write_archive(archive, [example])
    assert cli.main(['import', str(archive)]) == 0
    assert cli.main(['import', str(archive)]) == 0
    assert len(cli.history()) == 1
    assert cli.main(['inspect', 'test-run']) == 0
    text = capsys.readouterr().out
    assert '42' in text and 'One source expired.' in text
    assert 'session_token' not in text and 'example-capability' not in text
    assert cli.inspect('test-run-1')['measurements'] == {'simulation_steps': 42}


def test_reject_malformed_archive_atomically(tmp_path):
    archive = tmp_path / 'invalid.json'
    write_archive(archive, [
        {'id': 'valid', 'kind': 'workspace', 'status': 'completed'},
        {'id': '../../not-a-run', 'kind': 'workspace', 'status': 'completed'},
    ])
    assert cli.main(['import', str(archive)]) == 1
    assert cli.history() == []


def test_commands_and_runtime_url_rules(capsys):
    assert cli.main(['commands']) == 0
    help_text = capsys.readouterr().out
    assert all(item in help_text for item in ('history', 'runtimes', 'doctor', 'import', 'run'))
    assert cli.main(['--runtime', 'http://192.0.2.1', 'doctor']) == 1
    assert cli.runtime_url('http://127.0.0.1:8000/') == 'http://127.0.0.1:8000'
    assert cli.runtime_url('https://demo.tryvivacity.com/runtime') == cli.DEFAULT_RUNTIME
    with pytest.raises(ValueError, match='runtime URL'):
        cli.runtime_url({'url': 'https://example.com'})


def test_run_persists_measured_failure(monkeypatch):
    class Client:
        def __init__(self, origin, token):
            self.origin = origin
            assert len(token) == 64

        def request(self, path, payload=None, **kwargs):
            if path == '/health':
                return {'backends': {'mujoco': '3.15.0'}}
            if path == '/v1/sessions':
                assert payload['realtime_execution'] is False
                return {'id': 'local-session', 'status': 'completed', 'experiment_id': 'case-19', 'started_unix_s': 50}
            if path == '/v1/experiments/case-19':
                return {'status': 'completed', 'result': {'execution_evaluation':
                        {'success': False, 'status': 'collision_failure'}}, 'performance': {'simulation_steps': 19}}
            raise AssertionError(path)

    monkeypatch.setattr(cli, 'RuntimeClient', Client)
    assert cli.main(['run', '--no-replay']) == 1
    record = cli.inspect('case-19')
    assert record['success'] is False and record['detail'] == 'collision_failure'
    assert record['measurements']['simulation_steps'] == 19



def test_read_retries_within_deadline(monkeypatch):
    reads = iter([cli.TemporaryRuntimeError('slow host'), {'status': 'ok'}])

    class Client:
        def request(self, path, *, timeout):
            assert path == '/health' and 0 < timeout <= 20
            value = next(reads)
            if isinstance(value, Exception):
                raise value
            return value

    monkeypatch.setattr(cli.time, 'sleep', lambda seconds: None)
    assert cli.status_read(Client(), '/health', cli.time.monotonic() + 10) == {'status': 'ok'}


def test_replay_prefers_executed_branch_and_renders_browser_export(tmp_path, monkeypatch, capsys):
    monkeypatch.syspath_prepend(str(CLI_PATH.parent))
    import vivacity_replay as replay
    frames = [{'time': t, 'end_effector': [.1 + t, 0, .5], 'target_pose': {'position': [1.1, 0, .5]},
               'body_transforms': [{'name': 'link0', 'position': [0, 0, 0]}]} for t in (0, 1)]
    class Client:
        def request(self, path, **kwargs):
            assert path == '/v1/experiments/sim-1/replay'
            return {'branches': [
                {'branch_id': 'candidate', 'frames': frames, 'evaluation': {'success': True}},
                {'branch_id': 'execution', 'frames': frames, 'source': 'actual', 'evaluation': {'success': False}},
            ]}

    result = replay.fetch(Client(), '/v1/experiments/sim-1', {'selected_branch_id': 'candidate',
                          'result': {'execution_branch_id': 'execution'}})
    assert result['success'] is False
    replay.save('sim-1', result)
    cli.save_records([cli.normalize({'id': 'sim-1', 'kind': 'cli', 'status': 'completed'}, cli.DEFAULT_RUNTIME)])
    assert cli.main(['replay']) == 0
    output = capsys.readouterr().out
    assert 'FAIL' in output and 'actual' in output and '1.000 s' in output

    archive = tmp_path / 'browser-branch.json'
    archive.write_text(json.dumps({'schema_version': 'vivacity.branch/1.0',
                        'recorded_frames': frames, 'evaluation': {'success': True}}), encoding='utf8')
    assert cli.main(['replay', '--file', str(archive), '--view', 'xy']) == 0
    output = capsys.readouterr().out
    assert 'PASS' in output and 'XY' in output and 'browser branch export' in output



def test_cloth_uses_cloth_configuration(monkeypatch):
    class Client:
        def __init__(self, origin, token):
            self.origin = origin

        def request(self, path, payload=None, **kwargs):
            if path == '/health':
                return {'backends': {'cloth': '3.15.0'}}
            if path == '/v1/sessions':
                from vivacity.schemas import ClothConfig, SessionRequest
                assert isinstance(SessionRequest.model_validate(payload).config, ClothConfig)
                return {'id': 'cloth-session', 'status': 'stopped'}
            raise AssertionError(path)

    monkeypatch.setattr(cli, 'RuntimeClient', Client)
    assert cli.main(['run', 'cloth', '--no-replay']) == 1



def test_replay_fills_terminal_animates_and_restores_screen(monkeypatch):
    from io import StringIO
    import os

    monkeypatch.syspath_prepend(str(CLI_PATH.parent))
    import vivacity_replay as replay
    frames = [{'time': t, 'phase': phase, 'end_effector': [.4, y, .24],
               'cube_position': [.4, y, .22], 'placement_position': [.4, .25, .026],
               'body_transforms': [{'name': 'link0', 'position': [0, 0, 0]},
                                   {'name': 'link1', 'position': [.05, y, .43]}]}
              for t, y, phase in [(0., -.25, 'lift'), (.5, 0., 'transport'), (1., .25, 'release')]]
    document = replay.prepare(frames, source='recorded MuJoCo', evaluation={'success': True})
    midway = replay.blend_frame(document['frames'][0], document['frames'][1], .5)
    assert midway['object'] == [.4, -.125, .22]

    class Terminal(StringIO):
        def isatty(self):
            return True

    clock = [0.]

    def sleep(seconds):
        clock[0] += seconds

    terminal = Terminal()
    monkeypatch.setenv('NO_COLOR', '1')
    monkeypatch.setenv('TERM', 'xterm')
    monkeypatch.setattr(replay.sys, 'stdout', terminal)
    monkeypatch.setattr(replay.os, 'system', lambda command: None)
    monkeypatch.setattr(replay.time, 'monotonic', lambda: clock[0])
    monkeypatch.setattr(replay.time, 'sleep', sleep)
    monkeypatch.setattr(replay.shutil, 'get_terminal_size', lambda *args: os.terminal_size((121, 41)))
    replay.play(document, fps=24)
    content = terminal.getvalue()
    assert content.startswith('\x1b[?1049h\x1b[?25l')
    assert content.endswith('\x1b[0m\x1b[?25h\x1b[?1049l')
    images = content.split('\x1b[H')[1:]
    assert len(images) >= 24
    first = images[0].splitlines()
    assert len(first) == 40
    assert all(len(row) == 120 for row in first)
    assert '[O]' in content and 'PLACE' in content and 'RELEASE OBJECT' in content
