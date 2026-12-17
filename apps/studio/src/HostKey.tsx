import { useEffect, useRef, useState } from "react";
import type { SshSetup } from "./bridge/setup";

export type Challenge = { key: SshSetup; answer: (accepted: boolean) => void };

export function HostKey({ request }: { request: Challenge }) {
  const dialog = useRef<HTMLDialogElement>(null);
  const [checked, setChecked] = useState(false);
  useEffect(() => { dialog.current?.showModal(); }, []);
  return <dialog ref={dialog} onCancel={() => request.answer(false)} aria-label="Verify SSH host key">
    <div className="stack">
      <h2>Verify SSH host key</h2>
      <b>{request.key.host}</b>
      <code style={{ overflowWrap: "anywhere" }}>{request.key.fingerprint}</code>
      <p>Compare this fingerprint with the one from the robot operator. Cancel if the keys differ.</p>
      <label>
        <input type="checkbox" checked={checked} onChange={event => setChecked(event.target.checked)}/>
        I checked this fingerprint and it matches.
      </label>
      <div className="row end">
        <button type="button" onClick={() => request.answer(false)}>Cancel</button>
        <button type="button" className="primary" disabled={!checked} onClick={() => request.answer(true)}>
          Trust this host
        </button>
      </div>
    </div>
  </dialog>;
}
