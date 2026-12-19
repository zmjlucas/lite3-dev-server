import { useLayoutEffect, useRef, useState } from "react";
import {
  ArrowRight,
  Camera,
  Check,
  ChevronLeft,
  CircleDot,
  Eye,
  LayoutGrid,
  Monitor,
  Network,
  ShieldCheck,
} from "lucide-react";
import "./tutorial.css";

function paletteShortcut(): string {
  const platform = typeof navigator !== "undefined" ? navigator.platform : "";
  return /Mac|iPhone|iPad|iPod/i.test(platform) ? "⌘K" : "Ctrl+K";
}

const welcome = [
  {
    title: "Welcome to Lite3 Studio",
    icon: Monitor,
    text: "Watch the cameras, check the dog and arm, and record a session. You can arrange panels to fit your screen.",
  },
  {
    title: "Choose a connection profile",
    icon: Network,
    text: "A profile contains the address and route to your robot. Check the address on the home screen. Use Edit profile to change it.",
  },
  {
    title: "Start as a viewer",
    icon: Eye,
    text: "Connect as viewer lets you watch live data. To send motion commands, select Take control and confirm. A short tour starts after your first connection.",
  },
];

const tour = [
  {
    title: "Arrange your workspace",
    icon: LayoutGrid,
    anchor: ".preset-strip",
    fallback: ".topbar",
    text: "",
  },
  {
    title: "Choose a camera",
    icon: Camera,
    anchor: ".camera-bar",
    fallback: '.sidebar [data-panel="wide"]',
    text: "Select a camera tab, then choose a source in its toolbar. Use the camera icon in the side bar to open Wide Angle.",
  },
  {
    title: "Control and emergency stop",
    icon: ShieldCheck,
    anchor: ".topbar .control-actions",
    fallback: ".topbar",
    text: "Take control asks for confirmation. Use Stop and release to give up control. E-STOP requests an emergency stop. Check that the robot has stopped.",
  },
  {
    title: "Record and review",
    icon: CircleDot,
    anchor: "footer [data-panel=recording]",
    fallback: "footer",
    text: "Select Record to choose a format and start a recording. Finish the recording and disconnect. Select Open recording on the home screen for playback.",
  },
];

export type TutorialStage = "welcome" | "workspace";

type Props = { stage: TutorialStage; viewMenu: boolean; replay: boolean; close(): void };

export function Tutorial({ stage, viewMenu, replay, close }: Props) {
  const key = `lite3.tutorial.${stage}`;
  const [seen, setSeen] = useState(() => localStorage.getItem(key) === "done");
  const [index, setIndex] = useState(0);
  const dialog = useRef<HTMLDialogElement>(null);
  const guide = useRef<HTMLElement>(null);
  const intro = stage === "welcome";
  const steps = intro ? welcome : tour;
  const { title, text, icon: Icon } = steps[index];
  const last = index === steps.length - 1;
  const visible = replay || !seen;
  const shortcut = paletteShortcut();
  const body = !intro && index === 0
    ? `Switch between Monitor, Control, Teach, and Review in the top bar, add views with + Panel, or drag any tab to rearrange. Press ${shortcut} to jump quickly${viewMenu ? " or use the View menu" : ""}. Control changes the layout; use Take control for a control lease.`
    : text;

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
    const card = guide.current;
    if (!card) return;
    const panel = card;
    // Keep the tour non-modal so that the operator always has access to E-STOP.
    const selectors = [tour[index].anchor, tour[index].fallback, '.sidebar [data-panel="wide"]'];
    let anchor: HTMLElement | undefined;
    for (const selector of selectors) {
      const match = Array.from(document.querySelectorAll<HTMLElement>(selector)).find(item => item.offsetWidth > 0);
      if (match) {
        anchor = match;
        break;
      }
    }
    if (!anchor) return;
    const target = anchor;
    target.classList.add("tour-highlight");
    function position() {
      const rect = target.getBoundingClientRect();
      const left = Math.min(rect.left, window.innerWidth - panel.offsetWidth - 12);
      const below = rect.bottom + 12;
      const above = rect.top - panel.offsetHeight - 12;
      panel.style.left = `${Math.max(12, left)}px`;
      panel.style.top = `${below + panel.offsetHeight <= window.innerHeight - 32 ? below : Math.max(52, above)}px`;
    }
    const observer = new ResizeObserver(position);
    observer.observe(target);
    observer.observe(panel);
    window.addEventListener("resize", position);
    position();
    return () => {
      observer.disconnect();
      window.removeEventListener("resize", position);
      target.classList.remove("tour-highlight");
    };
  }, [index, intro, visible]);

  if (!visible) return null;
  const content = <>
    {intro ? <div className="intro-art" aria-hidden="true">
      <div className="intro-screen">
        <div className="intro-topbar">
          <span className="intro-brand" />
          <span className="intro-presets"><i className="active" /><i /><i /></span>
          <span className="intro-top-actions"><i /><i /></span>
        </div>
        <div className="intro-sidebar">
          <i /><i /><i /><i />
          <i className="intro-sidebar-end" />
        </div>
        <div className="intro-stage">
          <div className="intro-stage-tabs"><i /></div>
          <div className="intro-stage-body">
            <Icon size={26} strokeWidth={1.4} />
          </div>
        </div>
        <div className="intro-telemetry">
          <div className="intro-stage-tabs" />
          <div className="intro-kpis"><span /><span /></div>
          <div className="intro-metrics">
            <span><i /><b /></span>
            <span><i /><b /></span>
            <span><i /><b /></span>
            <span><i /><b /></span>
          </div>
        </div>
        <div className="intro-statusbar"><i /><i /></div>
      </div>
    </div> : <div className="tour-head">
      <span className="tour-icon" aria-hidden="true"><Icon size={15} strokeWidth={1.8} /></span>
      <span className="mono muted">{index + 1} / {steps.length}</span>
    </div>}
    <div className="tutorial-copy" aria-live="polite">
      <h2 id="tutorial-title">{title}</h2>
      <p>{body}</p>
    </div>
    <div className="tutorial-actions">
      <button type="button" className="skip-guide" onClick={finish}>Skip</button>
      {intro && <span className="mono muted">{index + 1} / {steps.length}</span>}
      <div className="tutorial-space" />
      {index > 0 && <button type="button" onClick={() => setIndex(index - 1)}>
        <ChevronLeft size={14} aria-hidden="true" />Back
      </button>}
      <button type="button" className="primary" onClick={last ? finish : () => setIndex(index + 1)}>
        {last
          ? <>{intro ? "Get started" : "Done"}<Check size={14} aria-hidden="true" /></>
          : <>Next<ArrowRight size={14} aria-hidden="true" /></>}
      </button>
    </div>
  </>;
  return intro
    ? <dialog className="tutorial welcome" aria-labelledby="tutorial-title" ref={dialog} onCancel={finish}>{content}</dialog>
    : <aside role="dialog" className="tutorial workspace-tour" aria-labelledby="tutorial-title" ref={guide}
        onKeyDown={e => { if (e.key === "Escape") finish(); }}>{content}</aside>;
}
