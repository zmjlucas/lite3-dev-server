import type { CSSProperties } from "react";
import "./range.css";

type RangeProps = {
  label: string;
  min: number;
  max: number;
  step: number;
  value?: number | null;
  onChange(value: number): void;
};

export default function Range({ label, min, max, step, value, onChange }: RangeProps) {
  const current = value ?? 0;
  const position = max > min ? Math.max(0, Math.min(1, (current - min) / (max - min))) : 0;
  return <input type="range" className={value == null ? "range unset" : "range"}
    aria-label={label} aria-valuetext={value == null ? "Unset" : undefined}
    min={min} max={max} step={step} value={current}
    style={{ "--fill": position * 100 + "%" } as CSSProperties}
    onChange={event => onChange(event.currentTarget.valueAsNumber)}
    // Clicking the center of an unset slider selects zero without a native change event.
    onClick={value == null ? event => onChange(event.currentTarget.valueAsNumber) : undefined}/>;
}
