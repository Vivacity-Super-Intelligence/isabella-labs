"""Translate recorded MuJoCo qpos values through the matching compiled model."""
import math

import mujoco


def joint_layout(model, model_hash):
    # MuJoCo bindings can expose enums with different hashing semantics across
    # versions. The model arrays always store the underlying integer IDs.
    types = {int(mujoco.mjtJoint.mjJNT_HINGE): ('revolute', 'rad'),
             int(mujoco.mjtJoint.mjJNT_SLIDE): ('prismatic', 'm')}
    joint_transmissions = (int(mujoco.mjtTrn.mjTRN_JOINT), int(mujoco.mjtTrn.mjTRN_JOINTINPARENT))
    tendon_transmission = int(mujoco.mjtTrn.mjTRN_TENDON)
    joint_wrap = int(mujoco.mjtWrap.mjWRAP_JOINT)
    actuated = {int(model.actuator_trnid[i, 0]) for i in range(model.nu)
                if int(model.actuator_trntype[i]) in joint_transmissions}
    # Franka's two finger joints share a tendon actuator.
    for i in range(model.nu):
        if int(model.actuator_trntype[i]) != tendon_transmission:
            continue
        tendon = model.actuator_trnid[i, 0]
        start = model.tendon_adr[tendon]
        for idx in range(start, start + model.tendon_num[tendon]):
            if int(model.wrap_type[idx]) == joint_wrap:
                actuated.add(int(model.wrap_objid[idx]))

    joints = []
    for index in sorted(actuated):
        kind = types.get(int(model.jnt_type[index]))
        name = mujoco.mj_id2name(model, mujoco.mjtObj.mjOBJ_JOINT, index)
        if kind and name:
            joints.append({'name': name, 'type': kind[0], 'unit': kind[1],
                           'qpos_address': int(model.jnt_qposadr[index]),
                           'limits': model.jnt_range[index].tolist() if model.jnt_limited[index] else None})

    return {'model_hash': model_hash, 'qpos_size': model.nq, 'joints': joints}


def motion_document(experiment, branch):
    if experiment['backend'] != 'mujoco':
        return {'availability': 'not_applicable', 'joints': [], 'samples': []}
    frames = [frame for frame in branch['trace'] if 'qpos' in frame and 'time' in frame]
    if not frames:
        return {'availability': 'no_samples', 'joints': [], 'samples': []}
    layout = experiment.get('motion_layout')
    if not layout or layout['model_hash'] != branch['initial_state'].get('model_hash'):
        return {'availability': 'original_model_metadata_unavailable', 'joints': [], 'samples': []}
    joints = layout['joints']

    if not joints:
        return {'availability': 'no_named_actuated_joints', 'joints': [], 'samples': []}
    if any(len(frame['qpos']) != layout['qpos_size'] for frame in frames):
        return {'availability': 'incompatible_samples', 'joints': [], 'samples': []}

    samples = []
    previous = -math.inf
    for frame in frames:
        timestamp = float(frame['time'])
        if timestamp < previous:
            return {'availability': 'unordered_samples', 'joints': [], 'samples': []}
        sample = {'time_s': timestamp, 'positions': [frame['qpos'][joint['qpos_address']] for joint in joints]}
        if timestamp == previous:
            samples[-1] = sample
        else:
            samples.append(sample)
        previous = timestamp
    return {'availability': 'recorded', 'joints': joints, 'samples': samples}
