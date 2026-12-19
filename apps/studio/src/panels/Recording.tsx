import {save} from "@tauri-apps/plugin-dialog"
import {useCallback,useEffect,useRef,useState} from "react"
import {Bookmark,Circle,FileArchive,FileText,HelpCircle,Pause,Play,Square,Video} from "lucide-react"
import Dropdown from "../Dropdown"
import {useSession} from "../session"
import {useToast} from "../Toast"
import Range from "./Range"

type BookmarkItem = {label:string; seconds:number}
type StepItem = {label:string; seconds:number; phase?:string}

const mb=(bytes:number)=>((bytes||0)/1e6).toFixed(1)+" MB"
const playbackRates=[.25,.5,1,2] as const

export default function Recording({timeline}:{timeline:boolean}) {
  const {state,run,open:show}=useSession()
  const {notify}=useToast()
  const [mode,setMode]=useState("teaching")
  const [sources,setSources]=useState(["wide_angle","arm","depth"])
  const [fps,setFps]=useState(15)
  const [label,setLabel]=useState("")
  const [relative,setRelative]=useState(false)
  const [selected,setSelected]=useState<number[]>([])
  const info=state.recordInfo??{}, review=state.reviewInfo??{}
  const record=(op:string,args:object={})=>run("recording",{op,...args})
  async function start(){
    const ext=mode==="continuous"?"mcap":mode==="events"?"jsonl":"zip"
    const path=await save({defaultPath:"run."+ext,filters:[{name:"Recording",extensions:[ext]}]})
    if(path) await record("start",{path,mode,cameras:sources,fps})
  }
  const [playing,setPlaying]=useState(false)
  const [speed,setSpeed]=useState(1)
  const next=useRef<number|null>(null)
  const seeking=useRef(false)
  const seek=useCallback(async(seconds:number)=>{
    // Slow reads only need to catch up with the most recent cursor position.
    next.current=seconds
    if(seeking.current)return
    seeking.current=true
    try {
      while(next.current!==null){
        const position=next.current
        next.current=null
        if(await run("recording",{op:"seek",seconds:position})===undefined){
          setPlaying(false)
          break
        }
      }
    } finally {seeking.current=false}
  },[run])
  function jump(seconds:number){
    setPlaying(false)
    void seek(seconds)
  }
  useEffect(()=>{
    setSelected([])
    setPlaying(false)
    setRelative(false)
    return ()=>{next.current=null}
  },[review.path])
  const cursor=useRef(0)
  cursor.current=state.cursor??0
  useEffect(()=>{
    if(!timeline||!playing||!review.duration)return
    const origin=cursor.current>=review.duration?0:cursor.current
    const start=performance.now()
    const timer=setInterval(()=>{
      const seconds=origin+speed*(performance.now()-start)/1000
      void seek(Math.min(seconds,review.duration))
      if(seconds>=review.duration)setPlaying(false)
    },50)
    return ()=>clearInterval(timer)
  },[playing,timeline,speed,review.duration,seek])
  const ages = Object.entries(review.ages_ns??{})
  const gaps = Object.entries(review.gaps??{})
  const bookmarks:BookmarkItem[] = review.bookmarks??[]
  const steps:StepItem[] = review.steps??[]
  const warnings:string[] = review.warnings??[]
  const estimate = mb((state.recording&&info.rate)||fps*60*(sources.length*60000+(sources.includes("depth")?614400:0)))
  return <div className="panel stack recording-panel">
    {!state.reviewing&&timeline&&<div className="panel-card stack rec-empty">
      <span className="muted">No recording open. Disconnect and open a recording from Home.</span>
      <button type="button" onClick={()=>show("recording")}>Recording</button>
    </div>}
    {!timeline&&!state.reviewing&&<>
      <div className="panel-head">
        <h2>Recording</h2>
        {state.recording
          ? <span className="badge error"><span className="rec-dot" aria-hidden="true"/>{state.recording}</span>
          : <span className="badge">Standby</span>}
      </div>
      <div className="panel-card stack">
        <label>Mode<Dropdown label="Mode" disabled={!!state.recording} value={mode} onChange={setMode}
          options={[
            {value:"teaching",label:"Teaching · ZIP",icon:FileArchive},
            {value:"events",label:"Events · JSONL",icon:FileText},
            {value:"continuous",label:"Continuous · MCAP",icon:Video},
          ]}/></label>
        {mode!=="events"&&<div className="rec-sources">
          <span className="section-eyebrow">Sources</span>
          <div className="rec-source-row">{["wide_angle","arm","depth"].map(source=><label className="rec-source-chip" key={source}>
            <input type="checkbox" checked={sources.includes(source)} disabled={!!state.recording}
              onChange={e=>setSources(e.target.checked?[...sources,source]:sources.filter(k=>k!==source))}/>
            <span className="mono">{source}</span></label>)}</div>
        </div>}
        {mode==="continuous"&&<div className="rec-fps-row">
          <label>FPS<input className="mono" type="number" min="1" max="30" value={fps} disabled={!!state.recording}
            onChange={e=>setFps(+e.target.value)}/></label>
          <span className="badge mono rec-bitrate" title="Estimated bitrate (640×480 Z16 depth, ~60 kB per JPEG)">{estimate} / min</span>
        </div>}
        {state.recording?
          <button type="button" className="danger rec-primary-btn" onClick={()=>void record("stop")}>
            <Square size={13}/>Stop · {mb(info.size)}</button>:
          <button type="button" className="primary rec-primary-btn" disabled={!state.connected} title="Events capture local commands; Continuous captures full sensor streams" onClick={()=>void start()}>
            <Circle size={13}/>Start recording</button>}
        {state.recording&&<div className="rec-live-meta">
          <span className="rec-dot" aria-hidden="true"/>
          <span>{info.observations?"Viewer":"Controlling"} · {state.recording}</span>
        </div>}
        {info.path && <span className="panel-note mono">{info.path}</span>}
      </div>
    </>}
    {state.recording&&<div className="panel-card rec-bookmark-row">
      <input aria-label="Bookmark" placeholder="Bookmark label" value={label} onChange={e=>setLabel(e.target.value)}/>
      <button type="button" disabled={!label.trim()} onClick={async()=>{
        if((await record("bookmark",{label}))!==undefined){
          setLabel("")
          notify("Bookmark added","ok")
        }
      }}><Bookmark size={13}/>Mark</button>
    </div>}
    {state.reviewing&&!timeline&&<div className="panel-card stack">
      <h2>Recording details</h2>
      <span className="mono panel-path">{review.path}</span>
      <span className="muted">{review.provenance}</span>
      <button type="button" onClick={()=>show("timeline")}>Show timeline</button>
    </div>}
    {state.reviewing&&timeline&&<>
      <div className="transport-bar">
        <button type="button" className="transport-play" disabled={!review.duration} onClick={()=>setPlaying(!playing)}>
          {playing?<><Pause size={13}/>Pause</>:<><Play size={13}/>Play</>}
        </button>
        <fieldset className="segmented-actions transport-speeds" aria-label="Playback speed">
          {playbackRates.map(rate=><button type="button" key={rate} className="mono"
            aria-pressed={speed===rate} onClick={()=>setSpeed(rate)}>{rate}×</button>)}
        </fieldset>
        <span className="transport-time mono">
          <strong>{Number(state.cursor??0).toFixed(2)}</strong>
          <span> / {Number(review.duration).toFixed(2)} s</span>
        </span>
      </div>
      <div className="timeline-scrubber">
        <Range label="Review time" min={0} max={review.duration} step={.001} value={state.cursor??0} onChange={jump}/>
      </div>
      {ages.length>0&&<div className="timeline-meta">
        <div className="timeline-ages">{ages.map(([k,v])=>
          <span key={k} className="badge mono">{k} {(Number(v)/1e6).toFixed(0)} ms</span>)}</div>
        <span className="info-tip" role="img" title="Samples share one timeline, though sensor clocks can differ slightly." aria-label="Timeline sync note">
          <HelpCircle size={13} aria-hidden="true"/>
        </span>
      </div>}
      {gaps.map(([k,v])=><div key={k} className="panel-callout error"><span className="mono">{k}</span> · {String(v)}</div>)}
      {bookmarks.length>0&&<div className="timeline-bookmarks">
        <span className="section-eyebrow">Bookmarks</span>
        {bookmarks.map((b,i)=><button type="button" key={i} className="timeline-chip" onClick={()=>jump(b.seconds)}>
          <Bookmark size={11}/>{b.label}
        </button>)}
      </div>}
      {steps.length>0&&<div className="timeline-steps">{steps.map((step,i)=><div className="timeline-step-row" key={i}>
        <input type="checkbox" aria-label={"Select step " + (i+1)} checked={selected.includes(i)}
          onChange={e=>setSelected(e.target.checked?[...selected,i]:selected.filter(x=>x!==i))}/>
        <button type="button" className="timeline-step-jump" onClick={()=>jump(step.seconds)}>
          <span className="step-index mono">{String(i+1).padStart(2,"0")}</span>
          <span>{step.label}</span>
        </button>
        {step.phase&&<span className="badge mono">{step.phase}</span>}
      </div>)}</div>}
      <div className="timeline-convert">
        <label title="Keep relative joint/motion deltas instead of absolute positions">
          <input type="checkbox" checked={relative} onChange={e=>setRelative(e.target.checked)}/>Keep relative moves
        </label>
        <button type="button" className="primary" disabled={!selected.length||state.modified}
          onClick={async()=>{if(await record("convert",{indices:selected.slice().sort((a,b)=>a-b),relative}))show("sequence")}}>
          Convert to sequence
        </button>
      </div>
      {warnings.map((w,i)=><span className="panel-callout error" key={i}>{w}</span>)}
      {review.event&&<details className="panel-disclosure"><summary>Recorded event</summary><pre className="mono">{JSON.stringify(review.event,null,2)}</pre></details>}
    </>}
  </div>
}
