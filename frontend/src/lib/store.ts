/** Client state: WebSocket connection, the live event feed and toasts. Server data lives in TanStack Query. */
import { create } from "zustand";

export type LiveEvent =
  | { seq: number; type: "frame"; data: { frame_id: number; ts: string; zone: string; altitude_m: number;
      battery_pct: number; status: string; description: string; logs: string[] } }
  | { seq: number; type: "alert"; data: { alert_id: string; rule_id: string; severity: string; message: string;
      ts?: string; timestamp?: string; zone: string } }
  | { seq: number; type: "incident"; data: { incident_id: string; status: string; alert?: string; threat?: string } }
  | { seq: number; type: "drone" | "reset" | "video"; data: Record<string, unknown> };

export interface Toast { id: number; tone: "critical" | "high" | "info" | "ok"; title: string; body?: string; to?: string }

interface ConsoleState {
  connected: boolean;
  needKey: boolean;
  setNeedKey: (v: boolean) => void;
  feed: LiveEvent[];
  toasts: Toast[];
  setConnected: (v: boolean) => void;
  push: (e: LiveEvent) => void;
  seed: (events: LiveEvent[]) => void;
  clearFeed: () => void;
  toast: (t: Omit<Toast, "id">) => void;
  dismiss: (id: number) => void;
}

let toastId = 0;

export const useConsole = create<ConsoleState>((set) => ({
  connected: false,
  needKey: false,
  setNeedKey: (needKey) => set({ needKey }),
  feed: [],
  toasts: [],
  setConnected: (connected) => set({ connected }),
  push: (e) => set((s) => ({ feed: [e, ...s.feed].slice(0, 300) })),
  // history from GET /events (oldest first) for a client that opened after the events happened
  seed: (events) => set((s) => {
    const have = new Set(s.feed.map((x) => x.seq));
    const older = events.filter((e) => !have.has(e.seq)).reverse();
    return { feed: [...s.feed, ...older].sort((a, b) => b.seq - a.seq).slice(0, 300) };
  }),
  clearFeed: () => set({ feed: [] }),
  toast: (t) => {
    const id = ++toastId;
    set((s) => ({ toasts: [...s.toasts, { ...t, id }].slice(-4) }));
    setTimeout(() => set((s) => ({ toasts: s.toasts.filter((x) => x.id !== id) })), 6000);
  },
  dismiss: (id) => set((s) => ({ toasts: s.toasts.filter((x) => x.id !== id) })),
}));
