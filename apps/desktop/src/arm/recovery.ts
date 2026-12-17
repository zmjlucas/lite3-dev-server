import type { ArmOutcome, StudioState } from "../bridge/client";
import { permissions } from "../session";

export function armBlock(state: StudioState) {
  const { status, controlling, busy, pendingArm, profile } = state;
  const { live, available, latched, recovering, canReset } = permissions(state);
  if (!live) return state.reviewing ? "Close playback to control the robot." : "Connect to a robot.";
  if (!status) return "Wait for robot status to return.";
  if (!available) return "Check the control service version in Diagnostics.";
  if (latched || status.dog?.error) return canReset ? "Check the robot, then select Reset stop." : "Wait for stop recovery.";
  if (recovering) return "Stop in progress. Wait for the robot to disarm.";
  if (busy) return "Wait for the current operation to finish.";
  if (pendingArm) return "Select Check operation to get the pending arm result.";
  if (status.mode !== "hardware" || !status.capabilities?.arm) return "Connect to a service with arm control enabled.";
  if (status.deployment_reserved) return "Wait for deployment to finish.";
  if (!controlling && status.lease_active) return "Wait for " + (status.owner || "the current owner") + " to release control.";
  const arm = status.arm;
  if (arm?.reconnect_required) return controlling ? "Stop and release, then select Reconnect arm." : "Select Reconnect arm.";
  if (arm?.motion_enabled === false) return arm.reason || "Arm motion is disabled. Check Diagnostics.";
  const operation = arm?.hardware_operation ?? arm?.elasticity_operation;
  if (["preflight", "moving", "stopping"].includes(operation?.phase)) return "Wait for the current arm operation to finish.";
  if (!controlling) return status.dog?.phase === "disarmed" ? "Select Take control to send a command." : "Wait for the dog to disarm.";
  if (profile?.constraints?.fresh_arm && !arm?.cached_feedback?.fresh) {
    return "This profile requires fresh feedback. Stop and release, read a fresh sample, then take control.";
  }
  return "";
}

export function differences(result: ArmOutcome) {
  return Object.entries(result.target ?? {}).flatMap(([joint, target]) => {
    const measured = result.measured?.[joint];
    if (measured == null || target == null) return [];
    const error = Math.abs(target - measured);
    return [{ joint, target, measured, error, outside: result.tolerance != null && error > result.tolerance }];
  });
}
