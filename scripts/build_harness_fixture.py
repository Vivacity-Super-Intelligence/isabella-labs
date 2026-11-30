"""Regenerate the protected dashboard preview from two measured placements."""
from copy import deepcopy
import json
from pathlib import Path

from vivacity.pick_place import PickPlaceBackend
from vivacity.schemas import RoboticsConfig


def main():
    backend = PickPlaceBackend()
    world = backend.create_world(RoboticsConfig(task='pick_place', obstacle_enabled=False).model_dump(), 7)
    initial = backend.snapshot(world)
    actions, _ = backend.candidates(world, 3, 1500)
    action = next(item for item in actions if item['planning_feasible'])
    cases = []
    for release in (False, True):
        chosen = deepcopy(action)
        if release:
            chosen['stages'][4]['gripper'] = 255
        branch = backend.fork(initial)
        backend.apply_action(branch, chosen)
        result = backend.simulate(branch, {'max_simulation_seconds': 40})
        evidence = backend.evaluate(branch, result)
        assert evidence['status'] == 'dropped_object' if release else evidence['success'], evidence
        trace = result['trace']
        indices = sorted({round(i * (len(trace) - 1) / 47) for i in range(48)})
        keys = ('time', 'phase', 'qpos', 'qvel', 'ctrl', 'end_effector', 'body_transforms', 'target_pose', 'contacts')
        frames = [{key: trace[i][key] for key in keys if key in trace[i]} for i in indices]
        cases.append({'id': 'early-release' if release else 'retain-grip', 'evaluation': evidence,
                      'steps': result['simulation_steps'], 'frames': frames})
    path = Path('vivacity/harness-preview.json')
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({'engine': f'MuJoCo {initial["version"]}', 'model_hash': initial['model_hash'],
                               'seed': initial['seed'], 'config': world.config | {'physical_operation': 'pick_place'},
                               'cases': cases}, allow_nan=False, separators=(',', ':')) + '\n', encoding='utf-8')
    print(f'{path}: {[(case["id"], case["evaluation"]["status"], case["steps"]) for case in cases]}')


if __name__ == '__main__':
    main()
