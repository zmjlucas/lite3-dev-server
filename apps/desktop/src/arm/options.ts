export const fields = {
  tolerance: "Tolerance (°)", timeout: "Timeout (s)", speed: "Move speed (°/s)",
  jogSpeed: "Jog speed (°/s)", acceleration: "Acceleration (°/s²)", step: "Step (°)",
};

export type ArmOptions = Record<keyof typeof fields, number> & { interpolation: "default" | "quintic" };
export type ArmMethod = "arm.move_to" | "arm.jog";
export const defaultsKey = "lite3.arm.defaults";
export const initialOptions: ArmOptions = {
  tolerance: 5, timeout: 30, speed: 10, jogSpeed: 1, acceleration: 10, step: 2, interpolation: "default",
};

export function optionError(options: ArmOptions) {
  for (const key of Object.keys(fields) as (keyof typeof fields)[]) {
    const value = options[key];
    if (!Number.isFinite(value) || value < 0 || (key !== "tolerance" && value === 0)) {
      return fields[key] + (key === "tolerance" ? " must be zero or more." : " must be greater than zero.");
    }
    if ((key === "speed" || key === "jogSpeed") && value >= 360) return fields[key] + " must be below 360.";
  }
  return ["default", "quintic"].includes(options.interpolation) ? "" : "Select an interpolation method.";
}

export function readOptions(): ArmOptions {
  try {
    const saved = JSON.parse(localStorage.getItem(defaultsKey) ?? "null");
    if (saved && !optionError(saved)) return saved;
  } catch { /* Use the initial values if the settings cannot be read. */ }
  return initialOptions;
}

export function motionOptions(method: ArmMethod, options: ArmOptions) {
  const { tolerance, timeout, speed, jogSpeed, acceleration, interpolation } = options;
  return {
    tolerance, timeout, acceleration, speed: method === "arm.jog" ? jogSpeed : speed,
    interpolation: method === "arm.move_to" && interpolation === "quintic" ? interpolation : undefined,
  };
}
