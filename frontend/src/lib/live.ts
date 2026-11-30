/** Live connection to the backend's /ws event stream. Events update the feed, raise toasts for serious
 * alerts and new approvals, and invalidate the cached queries they affect (no polling, no client-side
 * simulation: everything shown comes from backend events). Reconnects with back-off. */
import { useQueryClient } from "@tanstack/react-query";
import { useEffect } from "react";
import { api } from "@/api/client";
import { useConsole, type LiveEvent } from "./store";

const AFFECTS: Record<string, string[][]> = {
  frame: [["overview"], ["scenario"], ["telemetry"], ["entities"], ["drone"], ["site"], ["anomalies"]],
  alert: [["alerts"], ["overview"], ["site"]],
  incident: [["incidents"], ["incident"], ["overview"]],
  drone: [["drone"], ["overview"], ["site"]],
  video: [["videos"], ["video"]],
  anomaly: [["anomalies"]],
  reset: [[]],
};

export function useLiveEvents() {
  const qc = useQueryClient();
  useEffect(() => {
    let ws: WebSocket | null = null;
    let last = 0;
    let retry = 0;
    let stopped = false;
    let timer: ReturnType<typeof setTimeout> | undefined;
    let pending = new Set<string>();
    let flush: ReturnType<typeof setTimeout> | undefined;
    const { setConnected, push, toast, clearFeed, seed } = useConsole.getState();
    let seeded = false;

    const invalidate = (keys: string[][]) => {
      keys.forEach((k) => pending.add(JSON.stringify(k)));
      clearTimeout(flush);
      flush = setTimeout(() => {  // batch: a 153-frame replay should not trigger 153 refetch storms
        const keysNow = [...pending].map((k) => JSON.parse(k) as string[]);
        pending = new Set();
        keysNow.forEach((k) => qc.invalidateQueries({ queryKey: k.length ? k : undefined }));
      }, 150);
    };

    const connect = () => {
      const proto = location.protocol === "https:" ? "wss" : "ws";
      ws = new WebSocket(`${proto}://${location.host}/ws`);
      ws.onopen = () => {
        retry = 0;
        setConnected(true);
        if (last) ws?.send(JSON.stringify({ since: last }));
      };
      ws.onmessage = (m) => {
        const e = JSON.parse(m.data) as LiveEvent | { type: "hello"; seq: number };
        if (e.type === "hello") {
          if (!last) last = e.seq;
          if (!seeded) {  // show what already happened before this page was opened
            seeded = true;
            api.events(300).then((rows) => seed(rows.filter((r) => r.type !== "reset") as LiveEvent[])).catch(() => {});
          }
          return;
        }
        last = e.seq;
        if (e.type === "reset") clearFeed();
        else push(e);
        if (e.type === "alert" && ["critical", "high"].includes(e.data.severity)) {
          toast({ tone: e.data.severity as "critical" | "high", title: `${e.data.severity} · ${e.data.rule_id}`,
            body: e.data.message });
        }
        if (e.type === "incident" && e.data.status === "awaiting_approval") {
          toast({ tone: "info", title: "Human approval required", body: e.data.alert,
            to: `/incidents/${e.data.incident_id}` });
        }
        invalidate(AFFECTS[e.type] ?? []);
      };
      ws.onclose = (ev) => {
        setConnected(false);
        if (ev.code === 4401) useConsole.getState().setNeedKey(true);  // API key required
        if (!stopped) timer = setTimeout(connect, Math.min(8000, 500 * 2 ** retry++));
      };
    };
    connect();
    return () => {
      stopped = true;
      clearTimeout(timer);
      clearTimeout(flush);
      ws?.close();
    };
  }, [qc]);
}
