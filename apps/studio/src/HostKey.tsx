import { useEffect, useRef, useState } from "react";
import { ShieldAlert } from "lucide-react";
import type { SshSetup } from "./bridge/setup";
import "./settings.css";

export type Challenge = { key: SshSetup; answer: (accepted: boolean) => void };

export function HostKey({ request }: { request: Challenge }) {
  const dialog = useRef<HTMLDialogElement>(null);
  const [checked, setChecked] = useState(false);
  useEffect(() => { dialog.current?.showModal(); }, []);
  return <dialog
    ref={dialog}
    className="host-key-dialog"
    onCancel={() => request.answer(false)}
    aria-label="Verify SSH host key"
  >
    <div className="stack">
      <div className="host-key-head">
        <ShieldAlert size={16} strokeWidth={1.8} aria-hidden="true" />
        <h2>Verify SSH host key</h2>
      </div>
      <div className="host-key-target">
        <span className="host-key-label">Host</span>
        <strong className="mono host-key-host">{request.key.host}</strong>
      </div>
      <code className="fingerprint-well">{request.key.fingerprint}</code>
      <p className="host-key-copy">
        Compare this fingerprint with the one from the robot operator. Cancel if the keys differ.
      </p>
      <label className="host-key-confirm">
        <input type="checkbox" checked={checked} onChange={event => setChecked(event.target.checked)} />
        <span>I checked this fingerprint and it matches.</span>
      </label>
      <div className="row end host-key-actions">
        <button type="button" onClick={() => request.answer(false)}>Cancel</button>
        <button type="button" className="primary" disabled={!checked} onClick={() => request.answer(true)}>
          Trust this host
        </button>
      </div>
    </div>
  </dialog>;
}
