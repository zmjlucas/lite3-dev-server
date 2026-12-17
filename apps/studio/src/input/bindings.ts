export const bindings = {
  KeyQ: ["turn_left", "Turn left", "yaw", -1],
  KeyW: ["move_forward", "Forward", "vx", 1],
  KeyE: ["turn_right", "Turn right", "yaw", 1],
  KeyA: ["move_left", "Left", "vy", 1],
  KeyS: ["move_backward", "Back", "vx", -1],
  KeyD: ["move_right", "Right", "vy", -1],
} as const;
