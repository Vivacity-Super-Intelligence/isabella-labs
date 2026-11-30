import type {Dict} from './domain';

export function workspaceSessionOptions(backend:string, config?:Dict) {
  const pickup = backend === 'mujoco' && (config?.task ?? 'pick_place') === 'pick_place';
  return {
    max_cycles:1,
    realtime_execution:true,
    adaptive_trials:pickup,
    physics_trials:0,
    search_candidates:pickup ? 256 : backend === 'mujoco' ? 0 : 5000,
    physics_budget:backend === 'mujoco' ? 12 : 3,
  };
}

export function pythonExample(baseUrl:string, backend:string, seed:number, config:Dict, options:Dict): string {
  const payload = JSON.stringify({...options,backend,seed,config},null,2);
  return `"""Run this Vivacity workspace configuration with Python 3.11+."""
import argparse
import json
import secrets
import sys
import time
import urllib.error
import urllib.request

SETUP = json.loads(${JSON.stringify(payload)})


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base-url", default=${JSON.stringify(baseUrl)})
    parser.add_argument("--timeout", type=float, default=300)
    args = parser.parse_args()
    if args.timeout <= 0:
        parser.error("--timeout must be positive")
    deadline = time.monotonic() + args.timeout
    token = secrets.token_hex(32)

    def request(path, payload=None, method=None, cleanup=False):
        remaining = deadline - time.monotonic()
        if remaining <= 0 and not cleanup:
            raise TimeoutError("The experiment did not finish before the deadline.")
        headers = {"X-Session-Token": token}
        data = None
        if payload is not None:
            data = json.dumps(payload).encode("utf-8")
            headers["Content-Type"] = "application/json"
        req = urllib.request.Request(args.base_url.rstrip("/") + path, data,
                                     headers, method=method)
        timeout = 5 if cleanup else min(60, remaining)
        with urllib.request.urlopen(req, timeout=timeout) as response:
            return json.load(response)

    health = request("/health")
    setup = dict(SETUP)
    host_budget = health.get("limits", {}).get("max_physics_trials", 12)
    if setup["adaptive_trials"]:
        setup["physics_budget"] = min(setup["physics_budget"], host_budget)
    session = request("/v1/sessions", setup)
    path = "/v1/sessions/" + session["id"]
    try:
        while session["status"] in {"active", "stopping"}:
            time.sleep(max(0, min(1, deadline - time.monotonic())))
            session = request(path)
        experiment_id = session.get("experiment_id")
        if not experiment_id:
            print(json.dumps({"status": session["status"], "error": session.get("error")}, indent=2))
            return 1
        experiment_path = "/v1/experiments/" + experiment_id
        experiment = request(experiment_path)
        result = experiment["result"]
        branches = request(experiment_path + "/branches")
        selected = experiment.get("selected_branch_id")
        evaluation = result.get("execution_evaluation")
        if evaluation is None and selected:
            evaluation = next((b["evaluation"] for b in branches if b["id"] == selected), None)
        success = experiment["status"] == "completed" and bool(evaluation and evaluation["success"])
        print(json.dumps({
            "session_id": session["id"], "experiment_id": experiment_id,
            "status": experiment["status"], "success": success,
            "evaluation": evaluation, "performance": experiment["performance"],
            "failures": [b["evaluation"] for b in branches if not b["evaluation"]["success"]],
            "error": experiment.get("error"),
        }, indent=2))
        return 0 if success else 1
    finally:
        if session["status"] in {"active", "stopping"}:
            try:
                request(path + "/stop", method="POST", cleanup=True)
            except (OSError, ValueError):
                print("The runtime could not confirm cancellation.", file=sys.stderr)


if __name__ == "__main__":
    try:
        sys.exit(main())
    except urllib.error.HTTPError as error:
        sys.exit(f"Runtime request failed (HTTP {error.code}).")
    except (OSError, ValueError) as error:
        sys.exit(str(error))
`;
}
