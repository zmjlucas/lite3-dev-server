import {save} from "@tauri-apps/plugin-dialog"
import {useCallback,useEffect,useRef,useState} from "react"
import {Circle,FileArchive,FileText,Pause,Play,Square,Video} from "lucide-react"
import Dropdown from "../Dropdown"
import {useSession} from "../session"
import Range from "./Range"

const mb=(bytes:number)=>((bytes||0)/1e6).toFixed(1)+" MB"
export default function Recording({timeline}:{timeline:boolean}) {
  const {state,run,open:show}=useSession()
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
  return <div className="panel stack">
    {!state.reviewing&&timeline&&<>
      <span className="muted">To play a recording, disconnect and select Open recording on the home screen.</span>
      <button type="button" onClick={()=>show("recording")}>Recording settings</button>
    </>}
    {!timeline&&!state.reviewing&&<><label>Mode<Dropdown label="Mode" disabled={!!state.recording} value={mode} onChange={setMode}
      options={[
        {value:"teaching",label:"Teaching · ZIP",icon:FileArchive},
        {value:"events",label:"Events · JSONL",icon:FileText},
        {value:"continuous",label:"Continuous · MCAP",icon:Video},
      ]}/></label>
      {mode!=="events"&&<div className="row">{["wide_angle","arm","depth"].map(source=><label key={source}>
        <input type="checkbox" checked={sources.includes(source)} disabled={!!state.recording}
        onChange={e=>setSources(e.target.checked?[...sources,source]:sources.filter(k=>k!==source))}/>{source}</label>)}</div>}
      {mode==="continuous"&&<><label>FPS<input type="number" min="1" max="30" value={fps} disabled={!!state.recording}
        onChange={e=>setFps(+e.target.value)}/></label>
        <span className="muted">Estimated {mb((state.recording&&info.rate)||fps*60*(sources.length*60000+(sources.includes("depth")?614400:0)))} / min · 640×480 Z16, 60 kB per JPEG</span></>}
      {state.recording?<button type="button" onClick={()=>record("stop")}><Square size={14}/>Finish · {mb(info.size)}</button>:
        <button type="button" className="primary" disabled={!state.connected} onClick={start}><Circle size={14}/>Start recording</button>}
      {state.recording&&<span>{info.observations?"Started as a viewer":"Started in control"} · {state.recording}</span>}
      <span className="muted">{info.path??"Events capture local commands. Use continuous mode to observe a script."}</span></>}
    {state.recording&&<div className="row"><input placeholder="Bookmark" value={label} onChange={e=>setLabel(e.target.value)}/>
      <button type="button" disabled={!label.trim()} onClick={()=>{void record("bookmark",{label});setLabel("")}}>Mark</button></div>}
    {state.reviewing&&!timeline&&<>
      <h2>Recording details</h2>
      <span className="muted">{review.path}</span>
      <span>{review.provenance}</span>
      <button type="button" onClick={()=>show("timeline")}>Show timeline</button>
    </>}
    {state.reviewing&&timeline&&<>
      <div className="row"><strong>Playback</strong><span className="mono">{Number(state.cursor??0).toFixed(2)} / {Number(review.duration).toFixed(2)} s</span></div>
      <div className="row">
        <button type="button" disabled={!review.duration} onClick={()=>setPlaying(!playing)}>
          {playing?<><Pause size={14}/>Pause</>:<><Play size={14}/>Play</>}
        </button>
        <Dropdown value={String(speed)} label="Playback speed" onChange={value=>setSpeed(+value)}
          options={[.25,.5,1,2].map(rate=>({value:String(rate),label:rate+"×"}))}/>
      </div>
      <Range label="Review time" min={0} max={review.duration} step={.001} value={state.cursor??0} onChange={jump}/>
      <div className="muted">Samples share a timeline. Sensor clocks can differ.</div>
      <span className="muted">{Object.entries(review.ages_ns??{}).map(([k,v])=>k+" "+(Number(v)/1e6).toFixed(0)+" ms").join(" · ")}</span>
      {Object.entries(review.gaps??{}).map(([k,v])=><div key={k} className="error">{k} · {String(v)}</div>)}
      <div className="row">{review.bookmarks?.map((b:any,i:number)=><button type="button" key={i} onClick={()=>jump(b.seconds)}>{b.label}</button>)}</div>
      {review.steps?.map((step:any,i:number)=><div className="row" key={i}>
        <input type="checkbox" checked={selected.includes(i)} onChange={e=>setSelected(e.target.checked?[...selected,i]:selected.filter(x=>x!==i))}/>
        <button type="button" onClick={()=>jump(step.seconds)}>{i+1} · {step.label}</button><span>{step.phase}</span></div>)}
      <label><input type="checkbox" checked={relative} onChange={e=>setRelative(e.target.checked)}/>Preserve relative movements</label>
      <button type="button" disabled={!selected.length||state.modified} onClick={async()=>{if(await record("convert",{indices:selected.slice().sort((a,b)=>a-b),relative}))show("sequence")}}>Create editable sequence</button>
      {review.warnings?.map((w:string,i:number)=><span className="error" key={i}>{w}</span>)}
      {review.event&&<details><summary>Recorded event</summary><pre>{JSON.stringify(review.event,null,2)}</pre></details>}
    </>}
  </div>
}
