# Vivacity simulation CLI

Install from the checkout with Python 3.11 or later.

```powershell
python -m pip install ./cli
vivacity commands
vivacity runtimes
vivacity doctor
```

The default endpoint is the Vivacity demo. To query a different simulation
runtime, set VIVACITY_RUNTIME_URL or specify it before the command.

```powershell
vivacity --runtime http://127.0.0.1:8000 runtimes
vivacity --runtime http://127.0.0.1:8000 run reach --seed 7
vivacity run pick_place --timeout 240
vivacity history
vivacity inspect EXPERIMENT_ID
```

## Import your browser history

Open **Records** in the browser profile where you ran the simulations. Click
**Export CLI history** and import the downloaded file.

```powershell
vivacity import "$env:USERPROFILE/Downloads/vivacity-cli-history.json"
vivacity history
vivacity history --kind humanoid
vivacity --json history
```

The browser export lists retained saved workspace runs, workspace sessions
referenced by this browser, factory runs, humanoid trials, and the available trial
for each known imported robot. The file contains measured summaries and
identifiers. It excludes browser and session credentials. Repeat the export as
new runs finish. Imports update matching records in the local database.
Expired server records and runs whose browser references predate this feature
may be unavailable. The export reports unavailable sources.

The CLI launches reach, pick-and-place and constrained cloth simulations.
History and inspect also show other supported records from the website.
Failed simulations remain recorded as failures. Hardware motion, flashing,
admin controls, and playback of raw frame traces are outside the CLI scope.
