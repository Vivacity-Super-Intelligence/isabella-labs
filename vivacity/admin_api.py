"""Private operator dashboard. Usage is derived from experiment records."""
import hashlib
import hmac
import math
import os
import re
import secrets
import time
from typing import Literal
from urllib.parse import urlsplit

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, Field

from .storage import encode

router = APIRouter(prefix='/v1/admin', tags=['admin'])
COOKIE = 'vivacity_admin'
SESSION_SECONDS = 4 * 3600
LOGIN_WINDOW = 15 * 60


class AdminLogin(BaseModel):
    password: str = Field(min_length=1, max_length=512)


class ForecastValues(BaseModel, allow_inf_nan=False):
    hours: float = Field(ge=0, le=1e12)
    runs: int = Field(ge=0, le=10**12)
    rate_percent: float = Field(ge=0, le=100)
    interval_minutes: Literal[1, 60] = 60


class ForecastState(ForecastValues):
    running_since: float | None = None
    projected_hours: float


class AdminUsage(BaseModel):
    measured_runs: int
    physics_compute_hours: float
    coverage_since_unix_s: float | None
    coverage_scope: str
    team_attribution_available: bool
    forecast: ForecastState
    forecast_editable: bool


def password_record(password):
    if len(password) < 16:
        raise ValueError('Use a private password with at least 16 characters.')
    salt = secrets.token_bytes(16)
    key = hashlib.scrypt(password.encode(), salt=salt, n=2**14, r=8, p=1)
    return f'{salt.hex()}:{key.hex()}'


def forecast_editable(secure):
    return not secure or os.getenv('VIVACITY_ADMIN_STATE_DURABLE') == '1'


def settings(request):
    response_hash = os.getenv('VIVACITY_ADMIN_PASSWORD_HASH', '')
    origin = os.getenv('VIVACITY_ADMIN_ORIGIN', '').rstrip('/')
    parsed = urlsplit(origin)
    loopback = parsed.scheme == 'http' and parsed.hostname in ('127.0.0.1', 'localhost')
    if not re.fullmatch(r'[0-9a-f]{32}:[0-9a-f]{128}', response_hash) or not (loopback or (parsed.scheme == 'https' and parsed.hostname)):
        raise HTTPException(503, 'Admin access is not configured.')
    if not forecast_editable(not loopback) and os.getenv('VIVACITY_ADMIN_ALLOW_VOLATILE_READS') != '1':
        raise HTTPException(503, 'The admin dashboard requires verified persistent storage.')
    return response_hash, origin, not loopback


def check_origin(request, origin):
    if request.headers.get('origin') != origin:
        raise HTTPException(403, 'Request origin is not allowed.')


def connect(request):
    return request.app.state.runtime.store.connect()


def init_admin(store):
    with store.connect() as db:
        db.executescript("""
            CREATE TABLE IF NOT EXISTS admin_sessions(token_hash TEXT PRIMARY KEY, expires REAL NOT NULL);
            CREATE TABLE IF NOT EXISTS admin_login_attempts(at REAL NOT NULL, identity TEXT NOT NULL);
            CREATE INDEX IF NOT EXISTS admin_attempts_time ON admin_login_attempts(at);
            CREATE TABLE IF NOT EXISTS admin_forecast(id INTEGER PRIMARY KEY CHECK(id=1), payload TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS admin_audit(id INTEGER PRIMARY KEY, at REAL NOT NULL, action TEXT NOT NULL, payload TEXT);
        """)


def digest(token):
    return hashlib.sha256(token.encode()).hexdigest()


def authenticated(request: Request):
    record, origin, _ = settings(request)
    if request.method != 'GET':
        check_origin(request, origin)
    token = request.cookies.get(COOKIE, '')
    if not re.fullmatch(r'[A-Za-z0-9_-]{43}', token):
        raise HTTPException(401, 'Sign in to open the dashboard.')
    key = digest(record + token)
    with connect(request) as db:
        row = db.execute('SELECT expires FROM admin_sessions WHERE token_hash=?', (key,)).fetchone()
    if row is None or row[0] <= time.time():
        raise HTTPException(401, 'The dashboard session has expired.')
    return key


@router.post('/login', status_code=204, response_class=Response)
def login(payload: AdminLogin, request: Request):
    record, origin, secure = settings(request)
    check_origin(request, origin)
    key = digest(request.client.host if request.client else '')
    current_time = time.time()
    with connect(request) as db:
        db.execute('BEGIN IMMEDIATE')
        db.execute('DELETE FROM admin_login_attempts WHERE at<=?', (current_time - LOGIN_WINDOW,))
        global_attempts, client_attempts = db.execute(
            'SELECT COUNT(*),SUM(identity=?) FROM admin_login_attempts', (key,)).fetchone()
        if global_attempts >= 40 or (client_attempts or 0) >= 8:
            raise HTTPException(429, 'Too many sign-in attempts. Try again in 15 minutes.',
                                headers={'Retry-After': str(LOGIN_WINDOW)})
        db.execute('INSERT INTO admin_login_attempts VALUES (?,?)', (current_time, key))

    salt, expected = record.split(':')
    candidate = hashlib.scrypt(payload.password.encode(), salt=bytes.fromhex(salt), n=2**14, r=8, p=1)
    if not hmac.compare_digest(candidate.hex(), expected):
        raise HTTPException(401, 'Incorrect password.')
    token = secrets.token_urlsafe(32)
    with connect(request) as db:
        db.execute('DELETE FROM admin_sessions WHERE expires<=?', (current_time,))
        db.execute('DELETE FROM admin_login_attempts WHERE identity=?', (key,))
        db.execute('INSERT INTO admin_sessions VALUES (?,?)', (digest(record + token), current_time + SESSION_SECONDS))
        db.execute("INSERT INTO admin_audit(at,action) VALUES (?, 'login')", (current_time,))
    response = Response(status_code=204, headers={'Cache-Control': 'no-store'})
    response.set_cookie(COOKIE, token, secure=secure, httponly=True, samesite='strict',
                        max_age=SESSION_SECONDS, path='/')
    return response


@router.post('/logout', status_code=204, response_class=Response)
def logout(request: Request, key=Depends(authenticated)):
    _, _, secure = settings(request)
    with connect(request) as db:
        db.execute('DELETE FROM admin_sessions WHERE token_hash=?', (key,))
    response = Response(status_code=204, headers={'Cache-Control': 'no-store'})
    response.delete_cookie(COOKIE, path='/', secure=secure, httponly=True, samesite='strict')
    return response


def measured(db):
    # Terminal job aggregates cover both candidate rollouts and a fresh execution.
    # Interrupted jobs may only have individually persisted trials or branches.
    return db.execute("""
        WITH partial AS (
            SELECT experiment_id, SUM(json_extract(payload,'$.performance.physics_wall_seconds')) AS seconds
            FROM trials
            WHERE json_extract(payload,'$.performance.simulation_steps') > 0
            GROUP BY experiment_id
            UNION ALL
            SELECT experiment_id, SUM(json_extract(payload,'$.performance.physics_wall_seconds'))
            FROM branches AS b
            WHERE json_extract(payload,'$.performance.simulation_steps') > 0
              AND NOT EXISTS(SELECT 1 FROM trials WHERE experiment_id = b.experiment_id)
            GROUP BY experiment_id
        ), eligible AS (
            SELECT json_extract(e.payload,'$.submitted_at') AS submitted,
              CASE WHEN json_extract(e.payload,'$.performance.simulation_steps') > 0
                THEN json_extract(e.payload,'$.performance.physics_wall_seconds')
                ELSE p.seconds END AS physics_seconds
            FROM experiments e LEFT JOIN partial p ON p.experiment_id=e.id
            WHERE json_extract(e.payload,'$.backend') IN ('mujoco','cloth')
              AND json_extract(e.payload,'$.status') IN ('completed','failed','cancelled')
        )
        SELECT COUNT(*), COALESCE(SUM(physics_seconds),0)/3600, MIN(submitted)
        FROM eligible WHERE physics_seconds >= 0
    """).fetchone()


def forecast(db, now, runs, hours):
    row = db.execute('SELECT payload FROM admin_forecast WHERE id=1').fetchone()
    state = ForecastState.model_validate_json(row[0]) if row else ForecastState(
        hours=hours, runs=runs, rate_percent=0, projected_hours=hours)
    if state.running_since is not None and state.hours > 0:
        intervals = math.floor(max(0, now - state.running_since) / (state.interval_minutes * 60))
        exponent = math.log(state.hours) + math.log1p(state.rate_percent / 100) * intervals
        state.projected_hours = min(1e12, math.exp(min(exponent, math.log(1e12)))) if intervals else state.hours
    return state


def snapshot(db, now, editable):
    runs, hours, since = measured(db)
    scope = 'Retained MuJoCo workspace experiment records with measured physics steps. Imported-robot, humanoid, and standalone factory trials are outside this total.'
    if not editable:
        scope += ' On this host, a restart can clear retained records.'
    return AdminUsage(measured_runs=runs, physics_compute_hours=hours, coverage_since_unix_s=since,
                      coverage_scope=scope, team_attribution_available=False,
                      forecast=forecast(db, now, runs, hours), forecast_editable=editable)


@router.get('/usage', response_model=AdminUsage, dependencies=[Depends(authenticated)])
def usage(request: Request, response: Response):
    response.headers['Cache-Control'] = 'no-store'
    _, _, secure = settings(request)
    with connect(request) as db:
        return snapshot(db, time.time(), forecast_editable(secure))


@router.put('/forecast/{operation}', response_model=AdminUsage, dependencies=[Depends(authenticated)])
def update_forecast(operation: str, request: Request, response: Response, values: ForecastValues | None = None):
    _, _, secure = settings(request)
    if not forecast_editable(secure):
        raise HTTPException(503, 'Forecast edits require persistent storage.')
    if operation not in ('save', 'start', 'pause', 'reset'):
        raise HTTPException(404, 'Unknown forecast operation.')
    if operation in ('save', 'start') and (values is None):
        raise HTTPException(422, 'Enter valid values and choose one minute or one hour.')
    response.headers['Cache-Control'] = 'no-store'
    now = time.time()
    with connect(request) as db:
        db.execute('BEGIN IMMEDIATE')
        runs, hours, _ = measured(db)
        current = forecast(db, now, runs, hours)
        if operation == 'reset':
            db.execute('DELETE FROM admin_forecast WHERE id=1')
            payload = None
        else:
            base = values if operation in ('save', 'start') else ForecastValues(hours=current.projected_hours, runs=current.runs,
                                            rate_percent=current.rate_percent, interval_minutes=current.interval_minutes)
            state = ForecastState(**base.model_dump(), projected_hours=base.hours,
                                  running_since=now if operation == 'start' else None)
            payload = encode(state.model_dump())
            db.execute('INSERT INTO admin_forecast VALUES (1,?) ON CONFLICT(id) DO UPDATE SET payload=excluded.payload', (payload,))
        db.execute('INSERT INTO admin_audit(at,action,payload) VALUES (?,?,?)', (now, operation, payload))
        return snapshot(db, now, True)
