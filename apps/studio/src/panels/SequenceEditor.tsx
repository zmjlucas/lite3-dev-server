import {useState} from "react"
import {open, save} from "@tauri-apps/plugin-dialog"
import {ArrowDown, ArrowUp, ChevronRight, FilePlus, FolderOpen, Pause, Play, Plus, RotateCcw, Save, StepForward, Trash2} from "lucide-react"
import {useSession, permissions} from "../session"
import {useArmOptions} from "../arm/ArmSettings"
import {Confirm} from "../TopBar"
import Dropdown from "../Dropdown"
import "./sequence.css"

type Angle = {unit:"deg"|"rad",value:number}
type Parameter = Angle | number | boolean | string
type Step = {method:string, args:Record<string,Parameter>,group?:string,pose?:string}
type Doc = {version:number,steps:Step[],poses:Record<string,Record<string,Angle>>,constraints:object}
const dog = ["stand_up","lie_down","move_forward","move_backward","move_left","move_right","turn_left","turn_right","stand_still","toggle_crawl","set_autonomous"]
const moves = dog.slice(2,8).map(name=>"dog."+name)
const methods = [...dog.map(name=>"dog."+name),"arm.move_to","arm.jog","arm.set_adaptive_elasticity","wait","checkpoint"]
const joints = ["base","shoulder","elbow","wrist","hand"]
const filters = [{name:"Lite3 sequence",extensions:["json"]}]
const deg = (value:number):Angle=>({unit:"deg",value})
const format = (v:Parameter) => typeof v==="object" ? v.value+(v.unit==="deg"?"°":" rad"):String(v)

function makeStep(method:string, target:Record<string,number>, step:number): Step {
  if (method==="wait") return {method,args:{seconds:1}}
  if (method==="checkpoint") return {method,args:{label:"Check position"}}
  const args:Step["args"]=method.startsWith("arm.")?{}:{timeout:30}
  if(moves.includes(method)) Object.assign(args,{duration:1,speed:.1})
  if(method==="dog.stand_still") args.duration=1
  if(method.includes("set_")) args.enabled=true
  if(method==="arm.jog") args.elbow=deg(step)
  if(method==="arm.move_to") for (const [key,v] of Object.entries(target)) args[key]=deg(v)
  return {method,args}
}

function Properties({step,apply}:{step:Step, apply:(step:Step)=>void}) {
  const [draft, setDraft] = useState<Step>(step)
  function set(key:string,value?:Parameter) {
    const args = {...draft.args}
    if(value===undefined) delete args[key]
    else args[key]=value
    setDraft({...draft,args})
  }
  return <div className="stack step-fields">
    <strong>{step.pose??step.method}</strong>
    {Object.entries(draft.args).map(([key,v])=><div className="step-parameter" key={key}>{key.replaceAll("_"," ")}
      {typeof v==="boolean"? <input aria-label={key} type="checkbox" checked={v} onChange={e=>set(key,e.target.checked)}/> :
        <input aria-label={key} type={typeof v==="string"?"text":"number"} step="any" value={typeof v==="object"?v.value:v}
          onChange={e=>set(key,typeof v==="object"?{...v,value:+e.target.value}:typeof v==="number"?+e.target.value:e.target.value)}/>}
      {typeof v==="object" && <span>{v.unit}</span>}
      {joints.includes(key) && <button type="button" title="Remove joint" onClick={()=>set(key)}><Trash2 size={12}/></button>}
    </div>)}
    {step.method==="arm.move_to" && !step.pose && <div className="row">{joints.filter(j=>!(j in draft.args)).map(j=>
      <button type="button" key={j} onClick={()=>set(j,deg(0))}>+ {j}</button>)}</div>}
    {moves.includes(step.method) && <label>Continuous group<input placeholder="Separate movement" value={draft.group??""}
      onChange={e=>setDraft({...draft,group:e.target.value||undefined})}/></label>}
    <button type="button" onClick={()=>apply(draft)}>Apply changes</button>
  </div>
}

export default function SequenceEditor() {
  const {state,run,open:show} = useSession()
  const {defaults:armDefaults}=useArmOptions()
  const doc:Doc=state.sequence??{version:1,steps:[],poses:{},constraints:{}}
  const [index,select]=useState(0)
  const [method,choose]=useState("dog.stand_up")
  const [replace,setReplace]=useState<{op:string,path?:string}>()
  const evidence=state.evidence
  const selected=doc.steps[index]
  const running=evidence?.phase==="running"
  const blocked=permissions(state).blocked
  const file=(op:string,args:object={})=>run("files",{op,...args,...(op==="open"?{arm_defaults:armDefaults}:{})})
  async function change(steps:Step[],next=index) {
    const updated=await file("edit",{data:{...doc,steps},arm_defaults:steps.length>doc.steps.length?armDefaults:undefined})
    if(updated) select(Math.max(0,Math.min(steps.length-1,next)))
  }
  function add(step:Step){void change([...doc.steps,step],doc.steps.length)}
  function reorder(delta:number) {
    const steps=[...doc.steps]
    steps.splice(index,1)
    if(delta) steps.splice(index+delta,0,selected)
    void change(steps,index+delta)
  }
  async function saveAs(){
    const path=await save({defaultPath:state.path||"motion.sequence.json",filters})
    if(path) await file("save",{path})
  }
  async function load(op:string,path?:string){
    if(op==="open" && !path) path=await open({filters})??undefined
    if(op==="open"&&!path)return
    if(state.modified) setReplace({op,path})
    else if(await file(op,{path})) select(0)
  }
  return <div className="panel sequence-editor stack">
    <div className="row">
      <button type="button" title="New" onClick={()=>load("new")}><FilePlus size={14}/>New</button>
      <button type="button" onClick={()=>load("open")}><FolderOpen size={14}/>Open</button>
      {!!state.recent?.length && <Dropdown label="Recent files" value="" placeholder="Recent"
        onChange={path=>load("open",path)} options={state.recent.map(path=>({
          value:path,label:path.split(/[\\/]/).pop()||path,detail:path,icon:FolderOpen,
        }))}/>}
      <button type="button" onClick={()=>state.path?file("save"):saveAs()}><Save size={14}/>Save</button>
      <button type="button" onClick={saveAs}>Save as…</button>
      <button type="button" onClick={()=>show("python")}>Python <ChevronRight size={12}/></button>
      <span className="muted">{state.modified?"● ":""}{state.path?.split(/[\\/]/).pop()??"Untitled"}</span>
    </div>
    <div className="row">
      <Dropdown label="Step method" value={method} onChange={choose}
        options={methods.map(value=>({value,label:value}))}/>
      <button type="button" disabled={running||(method==="arm.move_to"&&!Object.keys(state.target).length)} onClick={()=>add(makeStep(method,state.target,armDefaults.step))}><Plus size={14}/>Add step</button>
      <button type="button" disabled={!selected||!index||running} title="Move up" onClick={()=>reorder(-1)}><ArrowUp size={14}/></button>
      <button type="button" disabled={!selected||index+1===doc.steps.length||running} title="Move down" onClick={()=>reorder(1)}><ArrowDown size={14}/></button>
      <button type="button" disabled={!selected||running} title="Remove step" onClick={()=>reorder(0)}><Trash2 size={14}/></button>
      {method==="arm.move_to"&&!Object.keys(state.target).length && <span className="muted">Sync or set an arm target first.</span>}
    </div>
    {Object.keys(doc.poses).length>0 && <div className="row"><span className="muted">Saved poses</span>
      {Object.keys(doc.poses).map(p=><button type="button" key={p} onClick={()=>add({method:"arm.move_to",pose:p,args:{}})}>+ {p}</button>)}</div>}
    <div className="steps">
      <div className="step-list">{doc.steps.length===0?<div className="empty">Add a device step, a wait or a checkpoint.</div>:
        doc.steps.map((step,i)=><button type="button" key={i} className={i===index?"chosen":""} onClick={()=>select(i)}>
          <span className="mono">{String(i+1).padStart(2,"0")}</span>
          <span>{step.pose??step.method}{step.group?" · "+step.group:""}</span>
          <small>{Object.entries(step.args).filter(([k])=>k!=="timeout").map(([k,v])=>k+" "+format(v)).join(" · ")}</small>
          <span>{evidence?.trace[i]?.phase??(evidence?.next_index===i?"▶":"")}</span>
        </button>)}</div>
      {selected && <Properties key={index+JSON.stringify(selected)} step={selected}
        apply={s=>void change(doc.steps.map((item,i)=>i===index?s:item))}/>}
    </div>
    {evidence?.trace[index] && <details><summary>Step {index+1} outcome · {evidence.trace[index].phase}</summary>
      <pre>{JSON.stringify(evidence.trace[index],null,2)}</pre></details>}
    <div className="row">
      {evidence?.phase==="checkpoint"?<button type="button" onClick={()=>file("confirm")}>Confirm checkpoint</button>:
        <><button type="button" disabled={!!blocked||!selected} onClick={()=>file("step")}><StepForward size={14}/>Step</button>
          <button type="button" className="primary" disabled={!!blocked||!selected} onClick={()=>file("run")}><Play size={14}/>Run</button></>}
      <button type="button" disabled={!running} onClick={()=>file("pause")}><Pause size={14}/>Pause</button>
      <button type="button" disabled={running||!evidence} onClick={()=>file("rewind")} title="Return to step 1"><RotateCcw size={14}/></button>
      <span className="muted">{evidence?.reason??evidence?.phase??blocked??""}</span>
    </div>
    {replace && <Confirm title="Discard unsaved edits?" accept="Discard" close={()=>setReplace(undefined)}
      submit={()=>{void file(replace.op,{path:replace.path});select(0);setReplace(undefined)}}>The current sequence has unsaved changes.</Confirm>}
  </div>
}
