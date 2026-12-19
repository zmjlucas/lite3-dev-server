import { useContext, useEffect, useRef, useState, type MouseEvent } from "react";
import { Camera as Snapshot, Cctv, Maximize2, ScanLine, Video, VideoOff, ZoomIn, ZoomOut } from "lucide-react";
import Dropdown from "../Dropdown";
import { save } from "@tauri-apps/plugin-dialog";
import { call, frame, subscribe, type Message, type StudioState } from "../bridge/client";
import { useSession } from "../session";
import { useToast } from "../Toast";
import { paintDepth, unpack } from "./media";
import { CameraOptions, PanelZoom } from "../workspace/Workspace";
import "./camera.css";

const kinds = { wide: "wide_angle", armCamera: "arm", rgb: "depth", depth: "depth" } as const;
type CameraId = keyof typeof kinds;
type Stats = { frames: number; latency?: number; age: number; received: number; limit: number; sourceId?: string };

export default function Camera({ id, state }: {id: CameraId; state: StudioState}) {
  const { open, run } = useSession();
  const { notify } = useToast();
  const options = useContext(CameraOptions);
  const [visible, setVisible] = useState(!options);
  const [full, setFull] = useState(false);
  useEffect(() => options?.watchVisibility((shown, maximized) => {
    setVisible(shown);
    setFull(maximized);
  }), [options]);
  const [saved, setSaved] = useState(options?.initial ?? { source: "", zoom: 1 });
  const {zoom} = saved;
  const source = state.reviewing || !state.sources.some(item => item.id === saved.source) ? "" : saved.source;
  function change(next: Partial<typeof saved>) {
    const view = { ...saved, ...next };
    setSaved(view);
    options?.save(view);
  }
  const [error, setError] = useState("");
  const [stats, setStats] = useState<Stats>();
  const [now, setNow] = useState(0);
  const [point, setPoint] = useState<{ x: number; y: number }>();
  const canvas = useRef<HTMLCanvasElement>(null);
  const expand = useContext(PanelZoom);
  const sample = useRef<ReturnType<typeof unpack> | null>(null);
  const kind = kinds[id];
  const key = source || kind;
  const enabled = state.reviewing || (state.connected && state.cameraCompatible);

  useEffect(() => {
    setPoint(undefined);
    setStats(undefined);
    sample.current = null;
    setError("");
    if (!visible || !enabled) return;
    const token = crypto.randomUUID();
    let active = true;
    let drawing = false;
    let pending: Message | undefined;
    let start = performance.now();
    let displayed = 0;
    let fps = 0;
    let depth: ImageData | undefined;
    const tick = state.reviewing ? undefined : setInterval(() => setNow(performance.now()), 250);

    async function draw(message: Message) {
      if (message.error || message.bytes === 0) throw new Error(message.error || "Missing frame");
      const bytes = await frame(key);
      if (!active) return;
      const data = unpack(bytes, message.width, message.height, message.scale);
      const output = canvas.current!;
      const context = output.getContext("2d")!;
      if (id === "depth") {
        if (!data.hasDepth) throw new Error("Depth unavailable");
        if (!depth || depth.width !== data.width || depth.height !== data.height) {
          output.width = data.width;
          output.height = data.height;
          depth = context.createImageData(data.width, data.height);
        }
        paintDepth(data, depth);
        context.putImageData(depth, 0, 0);
      } else {
        const bitmap = await createImageBitmap(new Blob([data.image], { type: "image/jpeg" }));
        if (active) {
          if (output.width !== bitmap.width) output.width = bitmap.width;
          if (output.height !== bitmap.height) output.height = bitmap.height;
          context.drawImage(bitmap, 0, 0);
        }
        bitmap.close();
        if (!active) return;
      }
      sample.current = data;
      displayed++;
      const received = performance.now();
      if (received - start >= 1000) {
        fps = displayed * 1000 / (received - start);
        displayed = 0;
        start = received;
        window.dispatchEvent(new CustomEvent("studio-camera", { detail: { fps, latency: message.latency_ms } }));
      }
      setError("");
      setStats({
        received, frames: fps, age: message.age_s ?? 0, latency: message.latency_ms,
        limit: message.max_age_s ?? 1, sourceId: message.source_id,
      });
    }

    function failed(reason: unknown) {
      if (active) {
        sample.current = null;
        setStats(undefined);
        setError(String(reason));
      }
    }

    const stop = subscribe(async message => {
      if (message.media !== key) return;
      pending = message;
      if (drawing) return;
      drawing = true;
      while (pending && active) {
        const latest = pending;
        pending = undefined;
        await draw(latest).catch(failed);
      }
      drawing = false;
    });
    void call("subscribe", { token, kind, source_id: source || undefined }).catch(failed);
    return () => {
      active = false;
      clearInterval(tick);
      stop();
      void call("unsubscribe", { token }).catch(console.error);
    };
  }, [visible, enabled, state.reviewing, id, kind, key, source]);

  function inspect(event: MouseEvent<HTMLCanvasElement>) {
    const data = sample.current;
    if (!data?.hasDepth) return;
    const view = event.currentTarget;
    const bounds = view.getBoundingClientRect();
    const factor = Math.min(bounds.width / view.width, bounds.height / view.height);
    const x = Math.floor((event.clientX - bounds.left - bounds.width / 2) / (view.width * factor) * data.width + data.width / 2);
    const y = Math.floor((event.clientY - bounds.top - bounds.height / 2) / (view.height * factor) * data.height + data.height / 2);
    setPoint(x < 0 || x >= data.width || y < 0 || y >= data.height ? undefined : { x, y });
  }

  const age = stats ? stats.age + (state.reviewing ? 0 : Math.max(0, now - stats.received) / 1000) : 0;
  const stale = stats && age > stats.limit && !state.reviewing;
  const distance = point && sample.current?.distance(point.x, point.y);
  const Icon = id === "depth" ? ScanLine : VideoOff;
  const notice = !enabled ? state.connected ? "Camera protocol mismatch" : "Disconnected" : error || "Waiting for frame";
  const signal = state.reviewing ? "playback" : stale ? "stale" : stats ? "live" : "none";
  const signalLabel = state.reviewing ? "PLAYBACK" : stale ? "STALE" : stats ? "LIVE" : "NO SIGNAL";
  return <fieldset aria-label="Camera view" className={"camera" + (full ? " camera-full" : "")}
    onKeyDown={e => { if (e.key === "Escape") { expand(false); setFull(false); } }}>
    <div className="camera-bar">
      <Dropdown label="Camera source" disabled={state.reviewing} placeholder={state.reviewing ? "Playback" : undefined}
        value={source || stats?.sourceId} onChange={source => change({source})}
        options={state.sources.map(entry => ({
          value: entry.id, label: entry.label || entry.id,
          detail: entry.error || [entry.backend, entry.usb_port ? "USB " + entry.usb_port : entry.device].filter(Boolean).join(" · "),
          icon: entry.kind === "wide_angle" ? Cctv : entry.kind === "depth" ? ScanLine : Video,
        }))}/>
      <span className="camera-zoom mono" title="Zoom level">{zoom.toFixed(1)}×</span>
      <button type="button" title="Zoom out" aria-label="Zoom out" disabled={zoom <= 1} onClick={() => change({zoom: Math.max(1, zoom - .5)})}><ZoomOut size={13} strokeWidth={1.9}/></button>
      <button type="button" title="Zoom in" aria-label="Zoom in" disabled={zoom >= 5} onClick={() => change({zoom: Math.min(5, zoom + .5)})}><ZoomIn size={13} strokeWidth={1.9}/></button>
      <button type="button" title="Save RGB snapshot" aria-label="Save RGB snapshot" disabled={!stats || !!stale} onClick={async () => {
        const path = await save({ defaultPath: id + ".jpg", filters: [{name: "JPEG", extensions: ["jpg"]}] });
        if (path && (await run("snapshot", { key, path })) !== undefined) {
          notify("Snapshot saved", "ok");
        }
      }}><Snapshot size={13} strokeWidth={1.9}/></button>
      <button type="button" title={full ? "Exit full view (Esc)" : "Full view"} aria-label={full ? "Exit full view" : "Full view"}
        aria-pressed={full} onClick={() => { expand(!full); setFull(!full); }}><Maximize2 size={13} strokeWidth={1.9}/></button>
    </div>
    <div className="camera-view" data-signal={stats ? "on" : "off"}>
      <canvas ref={canvas} hidden={!stats} style={{ width: zoom * 100 + "%", height: zoom * 100 + "%" }}
        onMouseMove={inspect} onMouseLeave={() => setPoint(undefined)}/>
      {!stats && <>
        <div className="camera-reticle" aria-hidden="true"/>
        <div className="empty">
          <Icon size={24} strokeWidth={1.4}/>
          <span>{notice}</span>
          {!state.connected && !state.reviewing && id === "wide" &&
            <button type="button" onClick={() => open("connection")}>Open connection</button>}
        </div>
      </>}
    </div>
    <div className="camera-stats mono">
      <span className="camera-signal" data-signal={signal}>{signalLabel}</span>
      {stats && <>
        <span className="camera-stat">{age.toFixed(2)} s</span>
        {point ? <span className="camera-stat camera-probe">{point.x}, {point.y} · {distance ? distance.toFixed(3) + " m" : "No depth"}</span> :
          <>
            <span className="camera-stat">{stale ? "0" : stats.frames.toFixed(1)} fps</span>
            {stats.latency != null && <span className="camera-stat">{Math.round(stats.latency)} ms</span>}
          </>}
      </>}
      {id === "depth" && stats && <span className="scale"><span>0–5 m</span><i className="scale-bar" aria-hidden="true"/></span>}
    </div>
  </fieldset>;
}
