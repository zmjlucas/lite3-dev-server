import { useLayoutEffect, useRef, useState } from "react";
import {
  ArrowRight, Camera, Check, ChevronLeft, CircleDot, Eye, LayoutGrid, Monitor, Network, ShieldCheck, Video,
} from "lucide-react";
import "./tutorial.css";

const welcome = [
  { title: "Welcome to Lite3 Studio", icon: Monitor,
    text: "Watch the cameras, check the dog and arm, and record a session. You can arrange panels to fit your screen." },
  { title: "Choose a connection profile", icon: Network,
    text: "A profile contains the address and route to your robot. Check the address on the home screen. Use Edit profile to change it." },
  { title: "Start as a viewer", icon: Eye,
    text: "Connect as viewer lets you watch live data. To send motion commands, select Take control and confirm. A short tour starts after your first connection." },
];
const tour = [
  { title: "Arrange your workspace", icon: LayoutGrid, anchor: ".layout-bar",
    text: "Choose a layout such as Monitor or Control. Drag a tab to move a panel. Use + Panel to add another view." },
  { title: "Choose a camera", icon: Camera, anchor: ".camera-bar",
    text: "Select a camera tab, then choose a source in its toolbar. Use the camera icon in the side bar to open Wide Angle." },
  { title: "Control and emergency stop", icon: ShieldCheck, anchor: ".topbar .control-actions",
    text: "Take control asks for confirmation. Use Stop and release to give up control. E-STOP requests an emergency stop. Check that the robot has stopped." },
  { title: "Record and review", icon: CircleDot, anchor: "footer [data-panel=recording]",
    text: "Select Record to choose a format and start a recording. Finish the recording and disconnect. Select Open recording on the home screen for playback." },
];

export type TutorialStage = "welcome" | "workspace";

type Props = { stage: TutorialStage; viewMenu: boolean; replay: boolean; close(): void };

export function Tutorial({ stage, viewMenu, replay, close }: Props) {
  const key = "lite3.tutorial." + stage;
  const [seen, setSeen] = useState(() => localStorage.getItem(key) === "done");
  const [index, setIndex] = useState(0);
  const dialog = useRef<HTMLDialogElement>(null);
  const guide = useRef<HTMLElement>(null);
  const intro = stage === "welcome";
  const steps = intro ? welcome : tour;
  const { title, text, icon: Icon } = steps[index];
  const menuTip = !intro && index === 0 && viewMenu;
  const last = index === steps.length - 1;
  const visible = replay || !seen;

  function finish() {
    localStorage.setItem(key, "done");
    setSeen(true);
    setIndex(0);
    close();
  }

  useLayoutEffect(() => {
    if (!visible) return;
    if (intro) {
      dialog.current?.showModal();
      return;
    }
    const card = guide.current!;
    // Keep the tour non-modal so that the operator always has access to E-STOP.
    const anchors = Array.from(document.querySelectorAll<HTMLElement>(menuTip ? ".studio-grid" : tour[index].anchor));
    const anchor = anchors.find(item => item.offsetWidth > 0) ??
      document.querySelector<HTMLElement>('.sidebar [data-panel="wide"]')!;
    anchor.classList.add("tour-highlight");
    function position() {
      const rect = anchor.getBoundingClientRect();
      const left = Math.min(rect.left, window.innerWidth - card.offsetWidth - 14);
      const below = rect.bottom + 12;
      const above = rect.top - card.offsetHeight - 12;
      card.style.left = Math.max(14, left) + "px";
      card.style.top = (below + card.offsetHeight < window.innerHeight ? below : Math.max(64, above)) + "px";
    }
    const observer = new ResizeObserver(position);
    observer.observe(anchor);
    observer.observe(card);
    window.addEventListener("resize", position);
    position();
    return () => {
      observer.disconnect();
      window.removeEventListener("resize", position);
      anchor.classList.remove("tour-highlight");
    };
  }, [index, intro, visible, menuTip]);

  if (!visible) return null;
  const content = <>
    {intro ? <div className="intro-art" aria-hidden="true">
      <div className="intro-screen">
        <div><i/><i/><i/></div>
        <div className="intro-view"><Icon size={38} strokeWidth={1.6}/></div>
        <div className="intro-data"><Video size={15}/><span/><span/><span/></div>
      </div>
    </div> : <Icon className="accent" size={20}/>}
    <div className="tutorial-copy" aria-live="polite">
      <h2 id="tutorial-title">{title}</h2>
      <p>{menuTip
        ? "Choose a preset from View. Control changes the layout. To request a control lease, select Take control. Use View → Add Panel to open a panel, then drag its tab to move it."
        : text}</p>
    </div>
    <div className="tutorial-actions">
      <button type="button" className="skip-guide" onClick={finish}>Skip</button>
      <span className="muted">{index + 1} of {steps.length}</span>
      <div className="tutorial-space"/>
      {index > 0 && <button type="button" onClick={() => setIndex(index - 1)}><ChevronLeft size={14}/>Back</button>}
      <button type="button" className="primary" onClick={last ? finish : () => setIndex(index + 1)}>
        {last ? <>{intro ? "Get started" : "Done"}<Check size={14}/></> : <>Next<ArrowRight size={14}/></>}
      </button>
    </div>
  </>;
  return intro
    ? <dialog className="tutorial welcome" aria-labelledby="tutorial-title" ref={dialog} onCancel={finish}>{content}</dialog>
    : <aside role="dialog" className="tutorial workspace-tour" aria-labelledby="tutorial-title" ref={guide}
        onKeyDown={e => { if (e.key === "Escape") finish(); }}>{content}</aside>;
}
