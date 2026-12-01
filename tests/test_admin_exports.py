import base64
import hashlib
import time

import pytest
from fastapi.testclient import TestClient

from vivacity.admin_api import COOKIE, password_record
from vivacity.api import create_app

ORIGIN = 'http://127.0.0.1:5173'
OWNER = 'workspace-capability' + 'a' * 32
PASSWORD = 'test-only private console password'
WORKER = 'Bearer ' + 'a' * 48


@pytest.fixture
def configured(monkeypatch):
    monkeypatch.setenv('VIVACITY_ADMIN_ORIGIN', ORIGIN)
    monkeypatch.setenv('VIVACITY_ADMIN_PASSWORD_HASH', password_record(PASSWORD))
    monkeypatch.setenv('VIVACITY_FIRMWARE_WORKER_SECRET', WORKER.split()[1])


def signin(client):
    return client.post('/v1/admin/login', json={'password': PASSWORD}, headers={'Origin': ORIGIN})


def test_private_admin_restart_growth_and_expiry(tmp_path, configured, monkeypatch):
    path = tmp_path / 'private.sqlite'
    with TestClient(create_app(path)) as client:
        assert client.get('/v1/admin/usage').status_code == 401
        assert client.post('/v1/admin/login', json={'password': PASSWORD}, headers={'Origin': 'https://example.com'}).status_code == 403
        active = signin(client)
        assert active.status_code == 204 and 'HttpOnly' in active.headers['set-cookie']
        cookie = client.cookies[COOKIE]
        assert client.get('/v1/admin/harness-preview').status_code == 404

        values = {'hours': 100, 'runs': 12, 'rate_percent': 10, 'interval_minutes': 1}
        assert client.put('/v1/admin/forecast/start', json=values).status_code == 403
        origin = {'Origin': ORIGIN}
        assert client.put('/v1/admin/forecast/start', headers=origin, json=values | {'interval_minutes': 10}).status_code == 422
        state = client.put('/v1/admin/forecast/start', headers=origin, json=values).json()
        assert state['measured_runs'] == 0 and not state['team_attribution_available']
        assert state['forecast']['projected_hours'] == 100
        real_time = time.time
        monkeypatch.setattr('vivacity.admin_api.time.time', lambda: real_time() + 125)

    with TestClient(create_app(path)) as restarted:
        restarted.cookies.set(COOKIE, cookie)
        data = restarted.get('/v1/admin/usage').json()
        assert data['forecast']['projected_hours'] == pytest.approx(121)
        paused = restarted.put('/v1/admin/forecast/pause', headers=origin).json()
        assert paused['forecast']['running_since'] is None
        assert paused['forecast']['projected_hours'] == pytest.approx(121)
        monkeypatch.setattr('vivacity.admin_api.time.time', lambda: real_time() + 181)
        assert restarted.get('/v1/admin/usage').json()['forecast'] == paused['forecast']
        assert restarted.put('/v1/admin/forecast/reset', headers=origin).json()['forecast']['hours'] == 0
        assert restarted.post('/v1/admin/logout', headers=origin).status_code == 204
        assert restarted.get('/v1/admin/usage').status_code == 401
        assert signin(restarted).status_code == 204
        monkeypatch.setattr('vivacity.admin_api.time.time', lambda: real_time() + 18000)
        assert restarted.get('/v1/admin/usage').status_code == 401


def test_admin_login_throttle_and_durability_flag(tmp_path, configured, monkeypatch):
    with TestClient(create_app(tmp_path / 'admin.sqlite')) as client:
        for _ in range(8):
            assert client.post('/v1/admin/login', headers={'Origin': ORIGIN}, json={'password': 'wrong'}).status_code == 401
        assert signin(client).status_code == 429
        monkeypatch.setenv('VIVACITY_ADMIN_ORIGIN', 'https://demo.example')
        monkeypatch.delenv('VIVACITY_ADMIN_STATE_DURABLE', raising=False)
        assert client.get('/v1/admin/usage').status_code == 503


def test_volatile_production_mode_is_private_and_read_only(tmp_path, configured, monkeypatch):
    origin = 'https://demo.example'
    monkeypatch.setenv('VIVACITY_ADMIN_ORIGIN', origin)
    monkeypatch.setenv('VIVACITY_ADMIN_ALLOW_VOLATILE_READS', '1')
    monkeypatch.delenv('VIVACITY_ADMIN_STATE_DURABLE', raising=False)
    with TestClient(create_app(tmp_path / 'volatile.sqlite'), base_url=origin) as client:
        assert client.get('/v1/admin/usage').status_code == 401
        login = client.post('/v1/admin/login', json={'password': PASSWORD}, headers={'Origin': origin})
        assert login.status_code == 204 and 'Secure' in login.headers['set-cookie']
        usage = client.get('/v1/admin/usage')
        assert usage.status_code == 200
        assert usage.json()['forecast_editable'] is False
        assert 'restart' in usage.json()['coverage_scope']
        for operation in ('save', 'start', 'pause', 'reset'):
            response = client.put(f'/v1/admin/forecast/{operation}', headers={'Origin': origin})
            assert response.status_code == 503
        assert client.post('/v1/admin/logout', headers={'Origin': origin}).status_code == 204
        assert client.get('/v1/admin/usage').status_code == 401


def await_result(client, headers):
    started = client.post('/v1/sessions', headers=headers, json={
        'backend': 'mujoco', 'seed': 7, 'max_cycles': 1, 'realtime_execution': False, 'config': {'task': 'reach'},
    })
    assert started.status_code == 201, started.text
    session_url = '/v1/sessions/' + started.json()['id']
    deadline = time.monotonic() + 120
    while time.monotonic() < deadline:
        session = client.get(session_url, headers=headers).json()
        if session['status'] != 'active':
            assert session['status'] == 'completed', session
            experiment = '/v1/experiments/' + session['experiments'][0]
            return experiment, client.get(experiment + '/branches', headers=headers).json()
        time.sleep(.1)
    pytest.fail('The MuJoCo session did not complete.')


def test_measured_workspace_exports_and_worker_ownership(tmp_path, configured):
    with TestClient(create_app(tmp_path / 'exports.sqlite')) as client:
        owner = {'X-Session-Token': OWNER}
        experiment, branches = await_result(client, owner)
        assert any(branch['evaluation']['success'] for branch in branches)
        branch = next(branch for branch in branches if branch['evaluation']['success'])
        public = client.get(experiment, headers=owner)
        assert public.status_code == 200 and 'motion_layout' not in public.json()
        path = experiment + '/branches/' + branch['id']
        assert client.get(path + '/export').status_code == 403
        export = client.get(path + '/export', headers=owner).json()
        assert export['success'] and export['world_revision'] == 0 and len(export['model_hash']) == 64
        document = export['motion']
        assert document['availability'] == 'recorded'
        assert [item['name'] for item in document['joints']][:7] == [f'joint{i}' for i in range(1, 8)]
        assert document['samples'][-1]['positions'][3] == export['recorded_frames'][-1]['qpos'][3]
        for failure in [item for item in branches if not item['evaluation']['success']]:
            recorded = client.get(experiment + '/branches/' + failure['id'] + '/export', headers=owner).json()
            assert not recorded['success'] and recorded['evaluation'] == failure['evaluation']

        assert signin(client).status_code == 204
        measured = client.get('/v1/admin/usage').json()
        assert measured['measured_runs'] == 1
        assert measured['physics_compute_hours'] > 0
        assert not measured['team_attribution_available']

        firmware = path + '/firmware'
        worker = '/v1/firmware-worker'
        authorization = {'Authorization': WORKER}
        assert client.post(firmware, headers=owner, json={'target': 'stm32'}).status_code == 422
        assert client.post(firmware, json={'target': 'esp32'}).status_code == 403
        assert client.post(firmware, headers=owner, json={'target': 'esp32'}).status_code == 503
        assert client.post(worker + '/claim').status_code == 403
        assert client.post(worker + '/claim', headers=authorization).json() is None
        queued = client.post(firmware, headers=owner, json={'target': 'esp32'}).json()
        assert queued['status'] == 'queued'
        assert client.post(firmware, headers=owner, json={'target': 'esp32'}).json() == queued
        status = firmware + '/' + queued['id']
        assert client.get(status).status_code == 403
        assert client.get(status + '/binary', headers=owner).status_code == 409
        claimed = client.post(worker + '/claim', headers=authorization).json()
        assert claimed['id'] == queued['id']
        report = worker + '/' + claimed['id']
        assert client.get(status, headers=owner).json()['status'] == 'building'
        assert client.put(report, headers=authorization, json={
            'lease': '1' * 32, 'status': 'verifying'}).status_code == 409
        assert client.put(report, headers=authorization, json={
            'lease': claimed['lease'], 'status': 'verifying'}).json()['status'] == 'verifying'
        assert client.put(report, headers=authorization, json={
            'lease': claimed['lease'], 'status': 'ready',
            'image_base64': base64.b64encode(hashlib.sha256(b'invalid image').digest()).decode(),
        }).json()['status'] == 'failed'
        assert client.get(status + '/binary', headers=owner).status_code == 409
