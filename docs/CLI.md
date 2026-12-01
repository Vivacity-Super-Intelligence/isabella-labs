# Vivacity simulation CLI

Install with Python 3.11 or later. Run the installation from the repository root or pass the full path to its `cli` directory.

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
vivacity run
vivacity run pick-place --timeout 300
vivacity run cloth
vivacity history
vivacity inspect EXPERIMENT_ID
```

`vivacity run` starts a reach trial by default. Enter a task name directly and
use `vivacity run --help` to list its options. The hosted runtime can take time
to wake up or complete a job, so the CLI reports connection and execution
progress. It retries temporary status errors within a bounded deadline.

## Replay a measured trajectory

After a run, Vivacity caches the selected physics trace when one exists. In an
interactive Windows terminal, the CLI opens a separate console for the ASCII
replay. The run result remains visible in the first terminal. Use
`vivacity run --no-replay` to skip replay capture and launch.

```powershell
vivacity replay
vivacity replay EXPERIMENT_ID --view xy --speed 2
vivacity replay --file "C:\Users\Your Name\Downloads\vivacity-branch.json"
```

The last example reads an **Export JSON** download from the workspace. On an
interactive terminal, replay fills the window using a 24 fps presentation clock
and adapts when the window is resized. The angled view shows the arm, gripper,
object, pickup and destination. Captions come from the recorded task phases.
Use `--view xz` for a side view or `--view xy` for an overhead view.
The CLI history export is a summary archive and does not contain replay frames.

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
Failed simulations remain recorded as failures. The CLI is scoped to simulation.
