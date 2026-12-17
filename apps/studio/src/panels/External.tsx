import { save } from "@tauri-apps/plugin-dialog"
import { useState, useEffect } from "react"
import { Code2, Download, FileJson } from "lucide-react"
import type { PanelId } from "../workspace/presets"
import { call, type StudioState } from "../bridge/client"
import { useSession } from "../session"
import Dropdown from "../Dropdown"
import Camera from "./Camera"
import SequenceEditor from "./SequenceEditor"
import Recording from "./Recording"

function PythonPreview() {
  const {state, profile, run} = useSession()
  const [mode, setMode] = useState("readable")
  const [code, setCode] = useState("")
  const [error, setError] = useState("")
  const suggested = profile.url || "http://" + profile.host.split("@").pop() + ":" + profile.port
  const [target, setTarget] = useState(suggested)
  const doc = JSON.stringify([state.sequence, state.path, state.modified, state.exportSettings])
  useEffect(() => setTarget(suggested), [suggested])
  useEffect(() => {
    let live = true
    setCode("")
    call<string>("files", {op:"preview", mode, target}).then(result => {
      if (live) { setCode(result); setError("") }
    }).catch(e => { if (live) setError(String(e)) })
    return () => { live = false }
  }, [doc, mode, target])
  async function write() {
    const path = await save({defaultPath:"sequence.py", filters:[{name:"Python",extensions:["py"]}]})
    if (path) await run("files", {op:"export",path, mode, target})
  }
  return <div className="panel stack">
    <div className="row">
      <Dropdown label="Export style" value={mode} onChange={setMode} options={[
        {value:"readable",label:"Readable Python",icon:Code2},
        {value:"loader",label:"JSON loader",icon:FileJson,detail:"Keep the sequence file beside the script"},
      ]}/>
      <button type="button" disabled={!code} onClick={write}><Download size={14}/>Export .py</button>
    </div>
    <label>Script target<input value={target} onChange={e=>setTarget(e.target.value)}/></label>
    {state.exportSettings&&<span className={state.exportSettings.strict?"muted":"warn"}>
      {state.exportSettings.strict?"Strict":"Relaxed"} verification · Session tolerance {state.exportSettings.tolerance.value}° · {state.exportSettings.completion_frequency} Hz.
      {" "}Each arm step uses its saved tolerance when specified.
    </span>}
    {mode==="loader" && <span className="muted"><FileJson size={12}/> Keep the saved sequence beside this script.</span>}
    {error && <span className="error">{error}</span>}
    <div className="row muted"><Code2 size={14}/> Review parameters before running.</div>
    <pre className="mono">{code}</pre>
  </div>
}

export default function External({id,state}: {id: PanelId; state: StudioState}) {
  if (id==="wide" || id==="armCamera" || id==="rgb" || id==="depth") return <Camera id={id} state={state}/>
  if (id==="python") return <PythonPreview/>
  if (id==="sequence") return <SequenceEditor/>
  return <Recording timeline={id==="timeline"}/>
}
