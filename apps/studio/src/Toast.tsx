import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useRef,
  useState,
  type ReactNode,
} from "react";
import { AlertTriangle, CheckCircle2, Info, X } from "lucide-react";
import "./toast.css";

export type ToastTone = "info" | "ok" | "warn";

type ToastItem = {
  id: number;
  message: string;
  tone: ToastTone;
};

type ToastContextValue = {
  notify(message: string, tone?: ToastTone): void;
};

const ToastContext = createContext<ToastContextValue>({
  notify: () => {},
});

const maxVisibleToasts = 3;
const dismissDelayMs = 2800;

const toneIcons = {
  info: Info,
  ok: CheckCircle2,
  warn: AlertTriangle,
} as const;

export function ToastProvider({ children }: { children: ReactNode }) {
  const [toasts, setToasts] = useState<ToastItem[]>([]);
  const nextId = useRef(1);
  const timers = useRef(new Map<number, ReturnType<typeof setTimeout>>());

  const clearTimer = useCallback((id: number) => {
    const timer = timers.current.get(id);
    if (timer !== undefined) {
      clearTimeout(timer);
      timers.current.delete(id);
    }
  }, []);

  const dismiss = useCallback((id: number) => {
    clearTimer(id);
    setToasts(prev => prev.filter(item => item.id !== id));
  }, [clearTimer]);

  const notify = useCallback((message: string, tone: ToastTone = "info") => {
    const id = nextId.current++;
    setToasts(prev => {
      const next = [...prev, { id, message, tone }];
      if (next.length > maxVisibleToasts) {
        const evicted = next.slice(0, next.length - maxVisibleToasts);
        for (const item of evicted) clearTimer(item.id);
        return next.slice(-maxVisibleToasts);
      }
      return next;
    });
    const timer = setTimeout(() => dismiss(id), dismissDelayMs);
    timers.current.set(id, timer);
  }, [clearTimer, dismiss]);

  useEffect(() => {
    const activeTimers = timers.current;
    return () => {
      for (const timer of activeTimers.values()) clearTimeout(timer);
      activeTimers.clear();
    };
  }, []);

  const value = useMemo(() => ({ notify }), [notify]);

  return (
    <ToastContext.Provider value={value}>
      {children}
      <div className="toast-stack" aria-live="polite" aria-atomic="false">
        {toasts.map(({ id, message, tone }) => {
          const Icon = toneIcons[tone];
          return (
            <div key={id} className={`toast-card toast-${tone}`} role="status">
              <Icon size={15} strokeWidth={1.9} className="toast-icon" aria-hidden="true" />
              <span className="toast-message">{message}</span>
              <button
                type="button"
                className="toast-close"
                aria-label="Dismiss notification"
                title="Dismiss"
                onClick={() => dismiss(id)}
              >
                <X size={13} strokeWidth={1.9} />
              </button>
            </div>
          );
        })}
      </div>
    </ToastContext.Provider>
  );
}

export function useToast(): ToastContextValue {
  return useContext(ToastContext);
}
