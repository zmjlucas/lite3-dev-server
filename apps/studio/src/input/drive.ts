import { bindings } from "./bindings";

type Send = (method: string, args: Record<string, number>) => Promise<boolean>;

export class DriveInput {
  private enabled = false;
  private preparing = false;
  private held = "";
  private interval?: ReturnType<typeof setInterval>;
  private sending = false;
  private stopping = false;

  constructor(private send: Send, private focused: () => boolean) {}

  async enable() {
    this.preparing = true;
    const ready = await this.send("dog.prepare_drive", {});
    this.enabled = ready && this.preparing;
    this.preparing = false;
    return this.enabled;
  }

  press(code: string, repeat: boolean, speed: number, turn: number) {
    if (!this.enabled || this.held || repeat || this.stopping || !this.focused()) return;
    const direction = bindings[code as keyof typeof bindings];
    if (!direction) return;
    const [, , axis, sign] = direction;
    const magnitude = axis === "yaw" ? turn : speed;
    if (!Number.isFinite(magnitude) || magnitude <= 0) return;
    const args = { vx: 0, vy: 0, yaw: 0, ttl: 0.3 };
    args[axis] = sign * magnitude;
    this.held = code;
    const refresh = async () => {
      if (!this.focused()) return this.release(code);
      if (this.sending) return;
      this.sending = true;
      const ok = await this.send("dog.velocity", args);
      this.sending = false;
      if (!ok) this.release(code);
    };
    this.interval = setInterval(refresh, 90);
    void refresh();
  }

  release(code?: string) {
    if (!this.held || (code && this.held !== code)) return;
    this.held = "";
    clearInterval(this.interval);
    this.stopping = true;
    void this.send("dog.end_drive", {}).finally(() => { this.stopping = false; });
  }

  disable() {
    this.preparing = false;
    this.enabled = false;
    this.release();
  }
}
