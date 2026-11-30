import {format, type Evaluation} from './domain';

const failureReasons: Record<string,string> = {
  planning_failure:'The planner found no safe route to the goal under these settings.',
  no_collision_free_path:'The planner found no route that cleared the surrounding parts.',
  unreachable:'The arm did not reach the requested point.',
  collision_failure:'The robot made contact where the task requires clearance.',
  collision:'The robot made contact where the task requires clearance.',
  grasp_failure:'The gripper could not establish a secure grasp.',
  grip_lost:'The gripper lost hold of the object.',
  dropped_object:'The gripper lost hold of the object during transfer.',
  lift_failure:'The gripper could not lift the object clear of its support.',
  placement_failure:'The object did not settle in the required position.',
  placement_error:'The object did not settle in the required position.',
  release_failure:'The gripper did not release the object as required.',
  controller_failure:'The robot could not follow the planned motion closely enough.',
  joint_limit_failure:'A joint moved beyond its allowed range.',
  actuator_limit:'A motor reached its configured limit before the arm reached the goal.',
  timeout:'The simulation reached its time limit before completing the task.',
  operation_goal_failure:'The motion finished, but the task’s final checks did not pass.',
  fold_quality_failure:'The cloth did not align with the required fold.',
  adapter_failure:'The simulator stopped before it could verify an outcome.',
  numerical_instability:'The simulator stopped because it could no longer calculate a stable motion.',
  cancelled:'The run was stopped before it could finish.',
};

export function explainFailure(evaluation:Evaluation): string {
  const status = evaluation.status;
  const contacts = evaluation.contact_violations ?? [];
  const contact = contacts[0];
  if ((status === 'collision' || status === 'collision_failure') && contact?.bodies.length >= 2) {
    const names = contact.bodies.slice(0,2).map(body => body.replaceAll('_',' '));
    return `Contact between ${names.join(' and ')} stopped the motion.`;
  }
  const reason = failureReasons[status] ?? 'The run did not meet its success checks. Open the recorded evidence for details.';
  const error = evaluation.goal_error_m;
  if ((status === 'placement_failure' || status === 'placement_error') && typeof error === 'number' && Number.isFinite(error)) {
    return `${reason} Final distance from the destination was ${format(error*1000,1)} mm.`;
  }
  return reason;
}
