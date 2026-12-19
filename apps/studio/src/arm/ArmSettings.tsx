import { createContext, useContext, useEffect, useState, type ReactNode } from "react";
import { HelpCircle } from "lucide-react";
import Dropdown from "../Dropdown";
import { defaultsKey, fields, initialOptions, optionError, readOptions, type ArmOptions } from "./options";

type Overrides = Partial<ArmOptions>;
type OptionsContext = {
  defaults: ArmOptions;
  save(options: ArmOptions): void;
  overrides: Overrides;
  change(values: Overrides): void;
  effective: ArmOptions;
};

const Context = createContext<OptionsContext | null>(null);
export const useArmOptions = () => useContext(Context)!;

export function ArmSettingsProvider({ controlling, children }: { controlling: boolean; children: ReactNode }) {
  const [defaults, setDefaults] = useState(readOptions);
  const [overrides, change] = useState<Overrides>({});
  useEffect(() => { if (!controlling) change({}); }, [controlling]);
  function save(options: ArmOptions) {
    localStorage.setItem(defaultsKey, JSON.stringify(options));
    setDefaults(options);
  }
  return <Context.Provider value={{ defaults, save, overrides, change, effective: { ...defaults, ...overrides } }}>
    {children}
  </Context.Provider>;
}

function Fields({ values, update, fallback }: {
  values: Overrides; update(next: Overrides): void; fallback?: ArmOptions;
}) {
  return <div className="grid2">
    {(Object.keys(fields) as (keyof typeof fields)[]).map(key =>
      <label key={key}>{fields[key]}<input type="number" step="any" min="0"
        value={values[key] ?? ""} placeholder={fallback && String(fallback[key])}
        onChange={event => {
          const next = { ...values };
          if (event.target.value === "") delete next[key];
          else next[key] = event.target.valueAsNumber;
          update(next);
        }}/></label>)}
    <label className="interpolation">Move interpolation
      <Dropdown label="Move interpolation" value={values.interpolation ?? "inherit"}
        onChange={value => {
          const next = { ...values };
          if (value === "inherit") delete next.interpolation;
          else next.interpolation = value as ArmOptions["interpolation"];
          update(next);
        }}
        options={[
          ...(fallback ? [{ value: "inherit", label: "Global · " + fallback.interpolation }] : []),
          { value: "default", label: "Default" }, { value: "quintic", label: "Quintic" },
        ]}/>
    </label>
  </div>;
}

export function ArmDefaults() {
  const { defaults, save } = useArmOptions();
  const [draft, setDraft] = useState<Overrides>(defaults);
  const edited = draft !== defaults;
  const error = optionError(draft as ArmOptions);
  return <fieldset className="arm-defaults stack">
    <legend className="row">
      <span>Arm defaults</span>
      <span className="info-tip" role="img" title="Used for manual moves and new or imported steps unless overridden." aria-label="Arm defaults help">
        <HelpCircle size={12} aria-hidden="true"/>
      </span>
    </legend>
    <Fields values={draft} update={setDraft}/>
    {error && <span className="error">{error}</span>}
    <div className="row">
      <button type="button" onClick={() => setDraft(initialOptions)}>Reset</button>
      <button type="button" className="primary" disabled={!edited || !!error} onClick={() => save(draft as ArmOptions)}>
        {edited ? "Save" : "Saved"}
      </button>
    </div>
  </fieldset>;
}

export function ManualOptions() {
  const { overrides, change, defaults, effective } = useArmOptions();
  const edited = Object.keys(overrides).length > 0;
  return <details className={edited ? "manual-options has-overrides" : "manual-options"}>
    <summary title="Blank fields inherit from Settings. Overrides clear when control is released.">
      <span className="manual-options-title">{edited ? "Session overrides" : "Motion settings"}</span>
      <span className="mono manual-options-summary">
        {effective.tolerance}° · {effective.timeout} s · {effective.speed}°/s · {effective.jogSpeed}°/s jog
      </span>
    </summary>
    <div className="stack manual-options-body">
      <Fields values={overrides} update={change} fallback={defaults}/>
      {edited && <button type="button" onClick={() => change({})}>Clear overrides</button>}
    </div>
  </details>;
}
