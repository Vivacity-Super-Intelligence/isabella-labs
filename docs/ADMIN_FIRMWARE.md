# Operator console and firmware builds

## Exports

Select a recorded result in the robotics workspace. `Export JSON` downloads its
evaluation, configuration and world revision, model hash, recorded frames and named
motion samples. Joint metadata comes from the matching compiled MuJoCo model and
includes units, limits and sample-column addresses. The runtime records the mapping
at simulation time so downloads need no new model compilation. Older results with
no recorded mapping retain the raw frames and report the metadata as unavailable.

**Build firmware (.bin)** is offered for successful MuJoCo branches with measured steps.
Pick Classic ESP32 or ESP32-S3 for the supported 4 MiB DIO development-board profile.
The worker compiles and verifies the ESP-IDF bootloader and app before merging those
images with the partition table. The artifact links to the result by evidence SHA-256.
The current Panda joint-sample file remains a separate data format.

Both targets use the ESP-IDF version pinned by the Vivacity firmware foundation.
The commissioning implementation has no motor driver or output configuration.
Before a motion-enabled build can ship, supply the actual board revision, pinout,
feedback and motor drivers, joint/gear mappings, reach and collision geometry,
zero calibration, current/speed/travel limits, gripper interface, and independent
emergency stop. Qualification requires an approved supervised bench session
covering tracking and placement tolerances, watchdog, disconnect, stop and reboot.
The JSON gives the starting point for task-space retargeting on that exact arm.

## Private dashboard configuration

- Set `VIVACITY_ADMIN_ORIGIN=https://demo.tryvivacity.com` on the runtime.
  The Vercel frontend forwards same-origin `/runtime` requests to it.
- Generate a hash with the command below. Enter a fresh private password of at least 16 characters at the
  prompt and store the hash as the runtime secret `VIVACITY_ADMIN_PASSWORD_HASH`.

```powershell
python -c "from getpass import getpass; from vivacity.admin_api import password_record; print(password_record(getpass('Fresh dashboard password: ')))"
```

- Point `VIVACITY_DATABASE` to durable SQLite storage. Verify a forecast edit
  survives an actual runtime restart before setting `VIVACITY_ADMIN_STATE_DURABLE=1`.
  Alternatively, set VIVACITY_ADMIN_ALLOW_VOLATILE_READS=1 to allow an
  authenticated usage view on the existing free runtime. The page marks the
  storage as temporary and forecast editing is unavailable in this mode.
  Loopback development can use an isolated SQLite file without either flag.
- `/admin` is unlinked and protected by the backend session. Rotation of the
  password hash invalidates existing sessions.
- Measured usage counts terminal workspace records with measured physics and
  sums their physics wall time. Each run is counted once. The scope and earliest
  retained record appear in the dashboard. The existing anonymous workspace
  capability supplies no verified customer or pay-as-you-go identity.

## Build worker

Use a dedicated unprivileged Linux account without serial-device access and
install ESP-IDF `v5.5.4` for both targets. Provision a random credential of at
least 32 characters as `VIVACITY_FIRMWARE_WORKER_SECRET` on both the API and worker.

```bash
. /path/to/esp-idf/export.sh
python scripts/firmware_worker.py --runtime https://isabella-labs-runtime.onrender.com
```

The worker accepts a target and an evidence digest. User source code, robot files
and actuator commands never enter its compiler. Use a network-isolated compiler
sandbox where the host supports it. Keep the worker online while accepting build
requests. The API limits active jobs and applies bounded artifact retention.

## Verification and rollout

```powershell
python -m pytest -q tests/test_admin_exports.py tests/test_api.py
python -m scripts.export_openapi
npm --prefix frontend run generate:api
npm --prefix frontend run build
```

Run `frontend/e2e/admin-console.spec.ts` with a running test frontend and runtime.
Set `VIVACITY_QA_ADMIN_PASSWORD` and `VIVACITY_E2E_BASE_URL`. Set
`VIVACITY_QA_ADMIN_URL` if using a frontend port other than 5187.

Production activation requires matching API and Vercel bundles, restart-verified
state, the private dashboard credential, an authenticated worker, and a successful
download of both board profiles through the deployed workflow.
