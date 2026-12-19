import { save } from "@tauri-apps/plugin-dialog"
import { useState, useEffect } from "react"
import { Code2, Copy, Download, FileJson } from "lucide-react"
import type { PanelId } from "../workspace/presets"
import { call, type StudioState } from "../bridge/client"
import { useSession } from "../session"
import { useToast } from "../Toast"
import Dropdown from "../Dropdown"
import Camera from "./Camera"
import SequenceEditor from "./SequenceEditor"
import Recording from "./Recording"

function PythonPreview() {
  const {state, profile, run} = useSession()
  const {notify} = useToast()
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
    if (path && (await run("files", {op:"export",path, mode, target})) !== undefined) {
      notify("Python exported", "ok")
    }
  }
  async function copy() {
    try {
      await navigator.clipboard.writeText(code)
      setError("")
      notify("Python copied", "ok")
    } catch {
      setError("Could not copy to clipboard.")
    }
  }
  return <div className="panel stack python-panel">
    <div className="python-toolbar">
      <Dropdown label="Export style" value={mode} onChange={setMode} options={[
        {value:"readable",label:"Readable Python",icon:Code2},
        {value:"loader",label:"JSON loader",icon:FileJson,detail:"Keep the sequence file beside the script"},
      ]}/>
      <button type="button" disabled={!code} onClick={()=>void copy()}><Copy size={13}/>Copy</button>
      <button type="button" className="primary" disabled={!code} onClick={()=>void write()}><Download size={13}/>Export .py</button>
    </div>
    <label className="python-target">Script target
      <input className="mono" value={target} onChange={e=>setTarget(e.target.value)}/>
    </label>
    {state.exportSettings && <div className="python-meta">
      <span className={state.exportSettings.strict?"badge ok":"badge warn"}>
        {state.exportSettings.strict?"Strict":"Relaxed"} verification
      </span>
      <span className="badge mono">Tolerance {state.exportSettings.tolerance.value}°</span>
      <span className="badge mono">{state.exportSettings.completion_frequency} Hz</span>
      <span className="panel-note">Each arm step uses its saved tolerance when specified.</span>
    </div>}
    {mode==="loader" && <span className="panel-callout"><FileJson size={13}/> Keep the saved sequence beside this script.</span>}
    {error && <span className="panel-callout error">{error}</span>}
    <div className="panel-code-wrap">
      <div className="panel-code-head">
        <span className="section-eyebrow"><Code2 size={12}/> Generated Python</span>
        <span className="muted">Review parameters before running.</span>
      </div>
      <pre className="mono panel-code">{code}</pre>
    </div>
  </div>
}

export default function External({id,state}: {id: PanelId; state: StudioState}) {
  if (id==="wide" || id==="armCamera" || id==="rgb" || id==="depth") return <Camera id={id} state={state}/>
  if (id==="python") return <PythonPreview/>
  if (id==="sequence") return <SequenceEditor/>
  return <Recording timeline={id==="timeline"}/>
}
