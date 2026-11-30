"""Owner-scoped jobs for an external ESP-IDF commissioning-image worker."""
import base64
import hashlib
import hmac
import os
import re
import time
import uuid
from typing import Literal

from fastapi import APIRouter, Depends, Header, HTTPException, Request, Response
from pydantic import BaseModel, Field

from .storage import encode

router = APIRouter(tags=['firmware'])
Target = Literal['esp32', 'esp32s3']
IDF_VERSION = 'v5.5.4'
MAX_BINARY = 2 * 1024 * 1024
LEASE_SECONDS = 900
TIMED_OUT = 'The firmware worker stopped responding. Start a new build to retry.'
USER_PATH = '/v1/experiments/{experiment_id}/branches/{branch_id}/firmware'
WORKER_PATH = '/v1/firmware-worker'


class FirmwareRequest(BaseModel):
    target: Target


class FirmwareManifest(BaseModel):
    target: Target
    profile: Literal['esp32-devkit-dio-4mb', 'esp32s3-devkit-dio-4mb']
    idf_version: Literal['v5.5.4'] = IDF_VERSION
    sha256: str
    source_sha256: str
    bytes: int
    flash_offset: int = 0
    flash_size_bytes: int = 4 * 1024 * 1024
    flash_mode: Literal['dio'] = 'dio'
    bootloader_offset: int
    partition_table_offset: int = 0x8000
    app_offset: int = 0x10000
    motion_enabled: Literal[False] = False


class FirmwareStatus(BaseModel):
    id: str
    target: Target
    status: Literal['queued', 'building', 'verifying', 'ready', 'failed']
    error: str | None
    manifest: FirmwareManifest | None


class FirmwareClaim(BaseModel):
    id: str
    target: Target
    lease: str
    source_sha256: str


class BuildUpdate(BaseModel):
    lease: str = Field(min_length=32, max_length=32)
    status: Literal['verifying', 'failed', 'ready']
    image_base64: str | None = Field(default=None, max_length=(MAX_BINARY + 2) // 3 * 4)


def init_firmware(store):
    with store.connect() as db:
        db.executescript("""
            CREATE TABLE IF NOT EXISTS firmware_builds(
                id TEXT PRIMARY KEY, experiment TEXT NOT NULL, branch TEXT NOT NULL, target TEXT NOT NULL,
                source_hash TEXT NOT NULL, status TEXT NOT NULL, changed REAL NOT NULL, lease TEXT,
                error TEXT, image BLOB
            );
            CREATE INDEX IF NOT EXISTS firmware_by_branch ON firmware_builds(experiment,branch,target);
            CREATE INDEX IF NOT EXISTS firmware_by_status ON firmware_builds(status,changed);
            CREATE TABLE IF NOT EXISTS firmware_worker_seen(id INTEGER PRIMARY KEY CHECK(id=1), seen REAL NOT NULL);
        """)


def store(request):
    return request.app.state.runtime.store


def connection(request):
    return store(request).connect()


def source(request, experiment_id, branch_id):
    db_store = store(request)
    experiment = db_store.get('experiments', experiment_id)
    branch = db_store.get('branches', branch_id)
    if branch['experiment_id'] != experiment_id:
        raise HTTPException(404, 'Result not found in this experiment.')
    supervisor = request.app.state.runtime.supervisor
    token = request.headers.get('x-session-token')
    with db_store.connect() as db:
        scoped = db.execute('SELECT 1 FROM session_worlds WHERE world_id=?', (experiment['world_id'],)).fetchone()
    if not scoped or not token:
        raise HTTPException(403, 'Open the result in its owning workspace to build firmware.')
    supervisor.authorize_world(experiment['world_id'], token)
    return experiment, branch


def worker(authorization: str = Header(default='')):
    secret = os.getenv('VIVACITY_FIRMWARE_WORKER_SECRET', '')
    if len(secret) < 32 or not hmac.compare_digest(authorization.encode(), f'Bearer {secret}'.encode()):
        raise HTTPException(403, 'Firmware worker authorization required.')


def expire(db, now):
    db.execute("""UPDATE firmware_builds SET status='failed', error=?, changed=?, lease=NULL
               WHERE status IN ('building','verifying','queued') AND changed<?""", (TIMED_OUT, now, now - LEASE_SECONDS))


def manifest(target, source_hash, image):
    return FirmwareManifest(target=target, profile=f'{target}-devkit-dio-4mb',
                            sha256=hashlib.sha256(image).hexdigest(), source_sha256=source_hash,
                            bytes=len(image), bootloader_offset=0x1000 if target == 'esp32' else 0)


def summary(row):
    job, target, status, error, source_hash, image = row
    return FirmwareStatus(id=job, target=target, status=status, error=error,
                          manifest=manifest(target, source_hash, image) if status == 'ready' else None)


SELECT_STATUS = 'SELECT id,target,status,error,source_hash,image FROM firmware_builds'


@router.post(USER_PATH, response_model=FirmwareStatus, status_code=202)
def create_build(experiment_id: str, branch_id: str, payload: FirmwareRequest, request: Request, response: Response):
    experiment, branch = source(request, experiment_id, branch_id)
    if (experiment['backend'] != 'mujoco' or not branch['evaluation']['success']
            or not branch['trace'] or not branch['performance'].get('simulation_steps')):
        raise HTTPException(422, 'Choose a successful robotic branch with recorded physics to build a commissioning image.')
    source_revision = int(branch['parent_state_reference'].split(':')[1])
    evidence = {'experiment': experiment_id, 'branch': branch_id, 'model_hash': branch['initial_state'].get('model_hash'),
                'world_version': source_revision, 'trajectory': branch['trace'],
                'evaluation': branch['evaluation']}
    digest = hashlib.sha256(encode(evidence).encode()).hexdigest()
    response.headers['Cache-Control'] = 'private, no-store'
    now = time.time()
    with connection(request) as db:
        db.execute('BEGIN IMMEDIATE')
        expire(db, now)
        existing = db.execute(SELECT_STATUS + " WHERE experiment=? AND branch=? AND target=? AND status!='failed'",
                              (experiment_id, branch_id, payload.target)).fetchone()
        if existing:
            return summary(existing)
        seen = db.execute('SELECT seen FROM firmware_worker_seen WHERE id=1').fetchone()
        building = db.execute("SELECT 1 FROM firmware_builds WHERE status IN ('building','verifying') LIMIT 1").fetchone()
        if len(os.getenv('VIVACITY_FIRMWARE_WORKER_SECRET', '')) < 32 or not seen or (now - seen[0] > 40 and not building):
            raise HTTPException(503, 'The firmware builder is offline. The recorded JSON export is available.')
        active = db.execute("""SELECT COUNT(*) FROM firmware_builds WHERE status IN ('queued','building','verifying')""").fetchone()[0]
        if active >= 4:
            raise HTTPException(429, 'The firmware queue is full. Try again after a build finishes.')
        identifier = uuid.uuid4().hex
        db.execute("""INSERT INTO firmware_builds(id,experiment,branch,target,source_hash,status,changed)
                   VALUES (?,?,?,?,?,'queued',?)""", (identifier, experiment_id, branch_id, payload.target, digest, now))
        return FirmwareStatus(id=identifier, target=payload.target, status='queued', error=None, manifest=None)


def find(request, experiment_id, branch_id, build_id):
    source(request, experiment_id, branch_id)
    with connection(request) as db:
        expire(db, time.time())
        row = db.execute(SELECT_STATUS + ' WHERE id=? AND experiment=? AND branch=?',
                         (build_id, experiment_id, branch_id)).fetchone()
    if row is None:
        raise HTTPException(404, 'Build not found.')
    return row


@router.get(USER_PATH + '/{build_id}', response_model=FirmwareStatus)
def build_status(experiment_id: str, branch_id: str, build_id: str, request: Request, response: Response):
    response.headers['Cache-Control'] = 'private, no-store'
    return summary(find(request, experiment_id, branch_id, build_id))


@router.get(USER_PATH + '/{build_id}/binary', response_class=Response,
            responses={200: {'content': {'application/octet-stream': {}}}})
def download_binary(experiment_id: str, branch_id: str, build_id: str, request: Request):
    row = find(request, experiment_id, branch_id, build_id)
    status = summary(row)
    if status.status != 'ready':
        raise HTTPException(409, 'This build has no verified binary.')
    return Response(row[-1], media_type='application/octet-stream', headers={
        'Cache-Control': 'private, no-store', 'X-Content-Type-Options': 'nosniff',
        'Content-Disposition': f'attachment; filename="vivacity-{status.target}-{build_id}.bin"'})


@router.post(WORKER_PATH + '/claim', response_model=FirmwareClaim | None, dependencies=[Depends(worker)])
def claim(request: Request):
    now = time.time()
    with connection(request) as db:
        db.execute('BEGIN IMMEDIATE')
        expire(db, now)
        db.execute('INSERT INTO firmware_worker_seen VALUES(1,?) ON CONFLICT(id) DO UPDATE SET seen=excluded.seen', (now,))
        if db.execute("SELECT 1 FROM firmware_builds WHERE status IN ('building','verifying') LIMIT 1").fetchone():
            return None
        job = db.execute("SELECT id,target,source_hash FROM firmware_builds WHERE status='queued' ORDER BY changed LIMIT 1").fetchone()
        if not job:
            return None
        lease = uuid.uuid4().hex
        db.execute("UPDATE firmware_builds SET status='building', changed=?, lease=? WHERE id=?", (now, lease, job[0]))
    return FirmwareClaim(id=job[0], target=job[1], lease=lease, source_sha256=job[2])


def validate_image(target, source_hash, image):
    chip_id = 0 if target == 'esp32' else 9
    bootloader = 0x1000 if target == 'esp32' else 0
    app = 0x10000
    return (app + 24 < len(image) <= MAX_BINARY and image[0x8000:0x8002] == b'\xaa\x50'
            and all(image[offset] == 0xe9 and int.from_bytes(image[offset+12:offset+14], 'little') == chip_id
                    for offset in (bootloader, app))
            and ('VIVACITY_COMMISSIONING motors_disabled ' + source_hash).encode() in image[app:])


@router.put(WORKER_PATH + '/{job_id}', response_model=FirmwareStatus, dependencies=[Depends(worker)])
async def report(job_id: str, request: Request):
    # Bound the raw body before parsing the worker's base64 artifact.
    body = bytearray()
    async for chunk in request.stream():
        if len(body) + len(chunk) > (MAX_BINARY + 2) // 3 * 4 + 4096:
            raise HTTPException(413, 'Firmware report is too large.')
        body.extend(chunk)
    try:
        update = BuildUpdate.model_validate_json(body)
        image = base64.b64decode(update.image_base64, validate=True) if update.image_base64 else None
    except ValueError:
        raise HTTPException(422, 'Invalid firmware report.') from None
    from starlette.concurrency import run_in_threadpool
    return await run_in_threadpool(finish, job_id, request, update, image)


def finish(job_id, request, update, image):
    now = time.time()
    with connection(request) as db:
        db.execute('BEGIN IMMEDIATE')
        expire(db, now)
        row = db.execute('SELECT target,source_hash,status,lease FROM firmware_builds WHERE id=?', (job_id,)).fetchone()
        if not row or row[3] != update.lease or row[2] not in ('building', 'verifying'):
            raise HTTPException(409, 'The build lease expired.')
        status = update.status
        error = None
        if status == 'ready' and (row[2] != 'verifying' or not image or not validate_image(row[0], row[1], image)):
            status, error = 'failed', 'The generated image did not match the board profile or recorded result.'
        if status == 'failed' and error is None:
            error = 'ESP-IDF compilation or image verification failed. The worker log has the details.'
        db.execute('UPDATE firmware_builds SET status=?,changed=?,lease=?,error=?,image=? WHERE id=?',
                   (status, now, update.lease if status == 'verifying' else None, error,
                    image if status == 'ready' else None, job_id))
        if status == 'ready':
            # Keep the most recent artifacts and discard expired results to bound storage.
            db.execute("""DELETE FROM firmware_builds WHERE status IN ('failed','ready') AND id IN
                       (SELECT id FROM firmware_builds WHERE status IN ('failed','ready') ORDER BY changed DESC LIMIT -1 OFFSET 40)""")
        return summary(db.execute(SELECT_STATUS + ' WHERE id=?', (job_id,)).fetchone())
