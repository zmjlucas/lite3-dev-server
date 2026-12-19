import {
  useCallback,
  useContext,
  useEffect,
  useRef,
  useState,
  type MouseEvent,
  type PointerEvent,
} from "react";
import { Camera as Snapshot, Cctv, Maximize2, ScanLine, Video, VideoOff, ZoomIn, ZoomOut } from "lucide-react";
import Dropdown from "../Dropdown";
import { save } from "@tauri-apps/plugin-dialog";
import { call, frame, subscribe, type Message, type StudioState } from "../bridge/client";
import { useSession } from "../session";
import { useToast } from "../Toast";
import { paintDepth, unpack } from "./media";
import { CameraOptions, PanelZoom } from "../workspace/Workspace";
import {
  clampZoom,
  formatZoom,
  MAX_ZOOM,
  MIN_ZOOM,
  snapshotFilename,
  stepZoom,
  type CameraId,
} from "./cameraZoom";
import "./camera.css";

const kinds = { wide: "wide_angle", armCamera: "arm", rgb: "depth", depth: "depth" } as const;
type Stats = { frames: number; latency?: number; age: number; received: number; limit: number; sourceId?: string };

export default function Camera({ id, state }: { id: CameraId; state: StudioState }) {
  const { open, run } = useSession();
  const { notify } = useToast();
  const options = useContext(CameraOptions);
  const [visible, setVisible] = useState(!options);
  const [full, setFull] = useState(false);
  useEffect(() => options?.watchVisibility((shown, maximized) => {
    setVisible(shown);
    setFull(maximized);
  }), [options]);

  const [saved, setSaved] = useState(() => ({
    source: options?.initial?.source ?? "",
    zoom: clampZoom(options?.initial?.zoom ?? 1),
  }));
  const { zoom } = saved;
  const [zoomText, setZoomText] = useState(() => formatZoom(saved.zoom));
  const [editingZoom, setEditingZoom] = useState(false);
  const [pan, setPan] = useState({ x: 0, y: 0 });
  const [dragging, setDragging] = useState(false);
  const dragOrigin = useRef<{ x: number; y: number; panX: number; panY: number } | null>(null);
  const stageRef = useRef<HTMLDivElement>(null);
  const zoomRef = useRef(zoom);
  zoomRef.current = zoom;
  const panRef = useRef(pan);
  panRef.current = pan;
  const savedRef = useRef(saved);
  savedRef.current = saved;

  const source = state.reviewing || !state.sources.some(item => item.id === saved.source) ? "" : saved.source;

  const clampPan = useCallback((nextX: number, nextY: number, nextZoom: number) => {
    if (nextZoom <= MIN_ZOOM) return { x: 0, y: 0 };
    const rect = stageRef.current?.getBoundingClientRect();
    if (!rect) return { x: nextX, y: nextY };
    const maxX = ((nextZoom - 1) * rect.width) / 2;
    const maxY = ((nextZoom - 1) * rect.height) / 2;
    return {
      x: Math.max(-maxX, Math.min(maxX, nextX)),
      y: Math.max(-maxY, Math.min(maxY, nextY)),
    };
  }, []);

  const change = useCallback((next: Partial<typeof saved>) => {
    const view = {
      ...savedRef.current,
      ...next,
      zoom: clampZoom(next.zoom ?? savedRef.current.zoom),
    };
    setSaved(view);
    options?.save(view);
    setPan(prev => clampPan(prev.x, prev.y, view.zoom));
  }, [clampPan, options]);

  useEffect(() => {
    if (!editingZoom) setZoomText(formatZoom(zoom));
  }, [zoom, editingZoom]);

  // Smooth cursor-anchored scroll-wheel zoom while hovering the camera stage.
  useEffect(() => {
    const stage = stageRef.current;
    if (!stage) return;
    function onWheel(event: WheelEvent) {
      if (!stage) return;
      event.preventDefault();
      const prevZoom = zoomRef.current;
      const factor = Math.exp(-event.deltaY * 0.0025);
      const nextZoom = clampZoom(prevZoom * factor);
      if (nextZoom === prevZoom) return;
      const rect = stage.getBoundingClientRect();
      const dx = event.clientX - (rect.left + rect.width / 2);
      const dy = event.clientY - (rect.top + rect.height / 2);
      const ratio = nextZoom / prevZoom;
      const nextPan = clampPan(
        dx - (dx - panRef.current.x) * ratio,
        dy - (dy - panRef.current.y) * ratio,
        nextZoom,
      );
      setPan(nextPan);
      const view = { ...savedRef.current, zoom: nextZoom };
      setSaved(view);
      options?.save(view);
    }
    stage.addEventListener("wheel", onWheel, { passive: false });
    return () => stage.removeEventListener("wheel", onWheel);
  }, [clampPan, options]);

  const [error, setError] = useState("");
  const [stats, setStats] = useState<Stats>();
  const [now, setNow] = useState(0);
  const [point, setPoint] = useState<{ x: number; y: number; depthX: number; depthY: number }>();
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
    const view = event.currentTarget;
    if (!stats || !view.width || !view.height) {
      setPoint(undefined);
      return;
    }
    const bounds = view.getBoundingClientRect();
    const factor = Math.min(bounds.width / view.width, bounds.height / view.height);
    const drawW = view.width * factor;
    const drawH = view.height * factor;
    if (drawW <= 0 || drawH <= 0) return;
    const relX = (event.clientX - (bounds.left + (bounds.width - drawW) / 2)) / drawW;
    const relY = (event.clientY - (bounds.top + (bounds.height - drawH) / 2)) / drawH;
    const x = Math.floor(relX * view.width);
    const y = Math.floor(relY * view.height);
    if (x < 0 || x >= view.width || y < 0 || y >= view.height) {
      setPoint(undefined);
      return;
    }
    const data = sample.current;
    const depthX = data?.hasDepth ? Math.max(0, Math.min(data.width - 1, Math.floor(relX * data.width))) : x;
    const depthY = data?.hasDepth ? Math.max(0, Math.min(data.height - 1, Math.floor(relY * data.height))) : y;
    setPoint({ x, y, depthX, depthY });
  }

  function handlePointerDown(event: PointerEvent<HTMLDivElement>) {
    if (event.button !== 0 || zoom <= MIN_ZOOM) return;
    event.currentTarget.setPointerCapture(event.pointerId);
    dragOrigin.current = { x: event.clientX, y: event.clientY, panX: pan.x, panY: pan.y };
    setDragging(true);
  }

  function handlePointerMove(event: PointerEvent<HTMLDivElement>) {
    const origin = dragOrigin.current;
    if (!origin) return;
    setPan(clampPan(origin.panX + (event.clientX - origin.x), origin.panY + (event.clientY - origin.y), zoom));
  }

  function handlePointerUp(event: PointerEvent<HTMLDivElement>) {
    if (!dragOrigin.current) return;
    dragOrigin.current = null;
    setDragging(false);
    if (event.currentTarget.hasPointerCapture(event.pointerId)) {
      event.currentTarget.releasePointerCapture(event.pointerId);
    }
  }

  function commitZoomInput() {
    setEditingZoom(false);
    const parsed = Number.parseFloat(zoomText.replace(/×|x/gi, "").trim());
    if (Number.isFinite(parsed)) {
      change({ zoom: parsed });
    } else {
      setZoomText(formatZoom(zoom));
    }
  }

  const age = stats ? stats.age + (state.reviewing ? 0 : Math.max(0, now - stats.received) / 1000) : 0;
  const stale = stats && age > stats.limit && !state.reviewing;
  const hasDepth = !!sample.current?.hasDepth;
  const distance = point && hasDepth ? sample.current?.distance(point.depthX, point.depthY) : undefined;
  const Icon = id === "depth" ? ScanLine : VideoOff;
  const notice = !enabled ? state.connected ? "Camera version mismatch" : "Disconnected" : error || "Waiting for frame";
  const signal = state.reviewing ? "playback" : stale ? "stale" : stats ? "live" : "none";
  const signalLabel = state.reviewing ? "PLAYBACK" : stale ? "STALE" : stats ? "LIVE" : "NO SIGNAL";

  return (
    <fieldset
      aria-label="Camera view"
      className={"camera" + (full ? " camera-full" : "")}
      onKeyDown={e => {
        if (e.key === "Escape") {
          expand(false);
          setFull(false);
        }
      }}
    >
      <div className="camera-bar">
        <Dropdown
          label="Camera source"
          disabled={state.reviewing}
          placeholder={state.reviewing ? "Playback" : undefined}
          value={source || stats?.sourceId}
          onChange={nextSource => change({ source: nextSource })}
          options={state.sources.map(entry => ({
            value: entry.id,
            label: entry.label || entry.id,
            detail:
              entry.error ||
              [entry.backend, entry.usb_port ? "USB " + entry.usb_port : entry.device].filter(Boolean).join(" · "),
            icon: entry.kind === "wide_angle" ? Cctv : entry.kind === "depth" ? ScanLine : Video,
          }))}
        />
        <div className="camera-zoom-wrap" title="Scroll to zoom, double-click image to reset">
          <input
            type="text"
            inputMode="decimal"
            className="camera-zoom mono"
            aria-label="Zoom level"
            value={zoomText}
            onFocus={event => {
              setEditingZoom(true);
              event.currentTarget.select();
            }}
            onChange={event => setZoomText(event.target.value)}
            onBlur={commitZoomInput}
            onKeyDown={event => {
              if (event.key === "Enter") {
                event.preventDefault();
                commitZoomInput();
                event.currentTarget.blur();
              } else if (event.key === "Escape") {
                setEditingZoom(false);
                setZoomText(formatZoom(zoom));
                event.currentTarget.blur();
              }
            }}
          />
          <span className="camera-zoom-unit mono" aria-hidden="true">×</span>
        </div>
        <button
          type="button"
          title="Zoom out"
          aria-label="Zoom out"
          disabled={zoom <= MIN_ZOOM}
          onClick={() => change({ zoom: stepZoom(zoom, -1) })}
        >
          <ZoomOut size={13} strokeWidth={1.9} />
        </button>
        <button
          type="button"
          title="Zoom in"
          aria-label="Zoom in"
          disabled={zoom >= MAX_ZOOM}
          onClick={() => change({ zoom: stepZoom(zoom, 1) })}
        >
          <ZoomIn size={13} strokeWidth={1.9} />
        </button>
        <button
          type="button"
          title="Save snapshot"
          aria-label="Save snapshot"
          disabled={!stats || !!stale}
          onClick={async () => {
            const path = await save({
              defaultPath: snapshotFilename(id),
              filters: [{ name: "JPEG", extensions: ["jpg"] }],
            });
            if (path && (await run("snapshot", { key, path })) !== undefined) {
              notify("Snapshot saved", "ok");
            }
          }}
        >
          <Snapshot size={13} strokeWidth={1.9} />
        </button>
        <button
          type="button"
          title={full ? "Exit full view (Esc)" : "Full view"}
          aria-label={full ? "Exit full view" : "Full view"}
          aria-pressed={full}
          onClick={() => {
            expand(!full);
            setFull(!full);
          }}
        >
          <Maximize2 size={13} strokeWidth={1.9} />
        </button>
      </div>
      <div
        ref={stageRef}
        className={"camera-view" + (zoom > MIN_ZOOM ? " zoomed" : "") + (dragging ? " dragging" : "")}
        data-signal={stats ? "on" : "off"}
        onPointerDown={handlePointerDown}
        onPointerMove={handlePointerMove}
        onPointerUp={handlePointerUp}
        onPointerCancel={handlePointerUp}
      >
        <canvas
          ref={canvas}
          hidden={!stats}
          style={{ transform: `translate(${pan.x}px, ${pan.y}px) scale(${zoom})` }}
          onMouseMove={inspect}
          onMouseLeave={() => setPoint(undefined)}
          onDoubleClick={() => {
            setPan({ x: 0, y: 0 });
            change({ zoom: 1 });
          }}
        />
        {!stats && (
          <>
            <div className="camera-reticle" aria-hidden="true" />
            <div className="empty">
              <Icon size={24} strokeWidth={1.4} />
              <span>{notice}</span>
              {!state.connected && !state.reviewing && id === "wide" && (
                <button type="button" onClick={() => open("connection")}>Connection</button>
              )}
            </div>
          </>
        )}
      </div>
      <div className="camera-stats mono">
        <span className="camera-signal" data-signal={signal}>{signalLabel}</span>
        {stats && (
          <>
            <span className="camera-stat">{age.toFixed(2)} s</span>
            {point ? (
              <span className="camera-stat camera-probe">
                {point.x}, {point.y}
                {hasDepth ? ` · ${distance ? `${distance.toFixed(3)} m` : "No depth"}` : ""}
              </span>
            ) : (
              <>
                <span className="camera-stat">{stale ? "0" : stats.frames.toFixed(1)} fps</span>
                {stats.latency != null && <span className="camera-stat">{Math.round(stats.latency)} ms</span>}
              </>
            )}
          </>
        )}
        {id === "depth" && stats && (
          <span className="scale">
            <span>0–5 m</span>
            <i className="scale-bar" aria-hidden="true" />
          </span>
        )}
      </div>
    </fieldset>
  );
}
