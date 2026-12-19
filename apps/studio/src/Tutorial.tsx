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
    text: "Monitor cameras and telemetry, control the dog and R5 arm, and record or replay sessions.",
  },
  {
    title: "Pick a robot profile",
    icon: Network,
    text: "Choose a saved connection profile on the home screen, or click Edit profile to configure host and route.",
  },
  {
    title: "View first, control when ready",
    icon: Eye,
    text: "Connect opens in read-only viewing mode. Click Take control in the top bar whenever you're ready to move the robot.",
  },
];

const tour = [
  {
    title: "Switch workspaces & float tabs",
    icon: LayoutGrid,
    anchor: ".preset-strip",
    fallback: ".topbar",
    text: "",
  },
  {
    title: "Cameras & smooth zoom",
    icon: Camera,
    anchor: ".camera-bar",
    fallback: '.sidebar [data-panel="wide"]',
    text: "Pick a camera source, scroll over the feed to zoom, drag to pan, and hover to inspect coordinates or depth.",
  },
  {
    title: "Control & E-STOP",
    icon: ShieldCheck,
    anchor: ".topbar .control-actions",
    fallback: ".topbar",
    text: "Click Take control to enable motion, Release when finished, and E-STOP at any time for an immediate stop.",
  },
  {
    title: "Record & replay",
    icon: CircleDot,
    anchor: "footer [data-panel=recording]",
    fallback: "footer",
    text: "Start a recording from the status bar, then open it from the home screen to scrub and convert steps into sequences.",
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
    ? `Switch between Monitor, Control, Teach, and Review here, add panels with + Panel, or drag tabs to dock and float. Press ${shortcut} to jump anywhere${viewMenu ? " or use the View menu" : ""}.`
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
