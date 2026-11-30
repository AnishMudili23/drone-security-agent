import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { AnimatePresence, motion } from "framer-motion";
import {
  Bot, Brain, Cctv, FastForward, FileText, Gauge, Plane, RotateCcw, Search, ShieldAlert, StepForward, UserCheck, X,
} from "lucide-react";
import type { ReactNode } from "react";
import { NavLink, useNavigate } from "react-router-dom";
import { useState } from "react";
import { api, errorText, setApiKey } from "@/api/client";
import { Modal } from "@/components/ui/modal";
import { Button } from "@/components/ui/button";
import { cn } from "@/lib/cn";
import { useConsole } from "@/lib/store";

const NAV = [
  { to: "/", label: "Operations", icon: Gauge, end: true },
  { to: "/live", label: "Live monitoring", icon: Cctv },
  { to: "/drone", label: "Drone", icon: Plane },
  { to: "/incidents", label: "Incidents", icon: ShieldAlert },
  { to: "/approvals", label: "Approvals", icon: UserCheck },
  { to: "/agents", label: "Agent intelligence", icon: Brain },
  { to: "/search", label: "History", icon: Search },
  { to: "/assistant", label: "Assistant", icon: Bot },
  { to: "/reports", label: "Reports", icon: FileText },
];

function Brand() {
  return (
    <div className="flex items-center gap-3 border-b border-line px-5 py-5">
      <div className="relative size-8 border-[3px] border-brand"><div className="absolute inset-[7px] bg-brand" /></div>
      <div className="font-display text-[16px] font-normal leading-[1.15] tracking-[-0.01em] text-fg">Drone<br />Security<br />Analyst</div>
    </div>
  );
}

function Toasts() {
  const { toasts, dismiss } = useConsole();
  const nav = useNavigate();
  const tone = { critical: "border-sev-critical", high: "border-sev-high", info: "border-brand", ok: "border-ok" };
  return (
    <div className="pointer-events-none fixed right-4 bottom-4 z-50 flex w-[360px] max-w-[calc(100vw-2rem)] flex-col gap-3"
      aria-live="polite">
      <AnimatePresence>
        {toasts.map((t) => (
          <motion.div key={t.id} layout initial={{ x: 40, opacity: 0 }} animate={{ x: 0, opacity: 1 }} exit={{ x: 40, opacity: 0 }}
            className={cn("pointer-events-auto border bg-panel p-3 shadow-hard", tone[t.tone], t.to && "cursor-pointer")}
            onClick={() => t.to && nav(t.to)}>
            <div className="flex items-start justify-between gap-2">
              <div className="font-mono text-[11px] font-bold uppercase tracking-wider">{t.title}</div>
              <button aria-label="Dismiss" onClick={(e) => { e.stopPropagation(); dismiss(t.id); }}
                className="text-muted hover:text-fg"><X className="size-3.5" /></button>
            </div>
            {t.body && <p className="mt-1 text-sm text-fg/85">{t.body}</p>}
          </motion.div>
        ))}
      </AnimatePresence>
    </div>
  );
}

function KeyPrompt() {
  const { needKey, setNeedKey } = useConsole();
  const qc = useQueryClient();
  const [key, setKey] = useState("");
  return (
    <Modal open={needKey} onClose={() => setNeedKey(false)} title="API key required">
      <form className="space-y-4" onSubmit={(e) => {
        e.preventDefault();
        setApiKey(key);
        setNeedKey(false);
        qc.invalidateQueries();
        location.reload();  // reconnect the event stream with the key cookie
      }}>
        <p className="text-sm text-muted">This server has API_KEY set. Enter it to use the console (stored as a cookie for this site).</p>
        <input aria-label="API key" type="password" value={key} onChange={(e) => setKey(e.target.value)} autoFocus
          className="h-10 w-full border border-line bg-canvas px-3 font-mono text-sm text-fg focus:border-brand focus:outline-none" />
        <Button type="submit" disabled={!key}>Unlock</Button>
      </form>
    </Modal>
  );
}

function ReplayControls() {
  const qc = useQueryClient();
  const toast = useConsole((s) => s.toast);
  const sc = useQuery({ queryKey: ["scenario"], queryFn: api.scenario });
  const go = useMutation({
    mutationFn: (kind: "step" | "all" | "reset") => (kind === "step" ? api.step(20) : kind === "all" ? api.runAll() : api.reset()),
    onSuccess: () => qc.invalidateQueries(),
    onError: (e) => toast({ tone: "critical", title: "Replay failed", body: errorText(e) }),
  });
  const pos = sc.data?.pos ?? 0;
  const total = sc.data?.total ?? 1;
  return (
    <div className="flex flex-wrap items-center gap-3">
      <div className="hidden min-w-[150px] sm:block">
        <div className="mb-1 font-mono text-[10px] uppercase tracking-[0.18em] text-muted">Patrol replay {pos}/{total}</div>
        <div className="h-2 border border-line"><div className="h-full bg-brand" style={{ width: `${(pos / total) * 100}%` }} /></div>
      </div>
      <Button size="sm" variant="secondary" disabled={go.isPending || pos >= total} onClick={() => go.mutate("step")}>
        <StepForward className="size-3.5" />Step 20
      </Button>
      <Button size="sm" disabled={go.isPending || pos >= total} onClick={() => go.mutate("all")}>
        <FastForward className="size-3.5" />Run day
      </Button>
      <Button size="sm" variant="ghost" disabled={go.isPending} onClick={() => go.mutate("reset")} aria-label="Reset">
        <RotateCcw className="size-3.5" />
      </Button>
    </div>
  );
}

export function Layout({ children }: { children: ReactNode }) {
  const connected = useConsole((s) => s.connected);
  const health = useQuery({ queryKey: ["health"], queryFn: api.health, refetchInterval: 30_000 });
  const pending = useQuery({ queryKey: ["incidents"], queryFn: api.incidents })
    .data?.filter((i) => i.status === "awaiting_approval").length ?? 0;
  return (
    <div className="grid-bg flex min-h-full">
      <aside className="sticky top-0 hidden h-screen w-60 shrink-0 flex-col border-r border-line bg-sidebar lg:flex">
        <Brand />
        <nav className="flex-1 space-y-0.5 p-3" aria-label="main">
          {NAV.map(({ to, label, icon: Icon, end }) => (
            <NavLink key={to} to={to} end={end} className={({ isActive }) => cn(
              "flex items-center gap-3 border px-3 py-2 font-mono text-[11px] font-medium uppercase tracking-[0.1em] transition-colors",
              isActive ? "border-brand/40 bg-brand/10 text-brand" : "border-transparent text-muted hover:border-line-strong hover:text-fg")}>
              <Icon className="size-4" />
              <span className="flex-1">{label}</span>
              {to === "/approvals" && pending > 0 &&
                <span className="border border-ink bg-sev-critical px-1.5 text-[10px] text-ink">{pending}</span>}
            </NavLink>
          ))}
        </nav>
        <div className="border-t border-line p-4 font-mono text-[10px] uppercase leading-relaxed tracking-wider text-muted">
          <div>{health.data?.property ?? "…"}</div>
          <div className="mt-1">Agent: {health.data?.llm_model ?? "offline router"}</div>
        </div>
      </aside>
      <div className="flex min-w-0 flex-1 flex-col">
        <header className="sticky top-0 z-30 flex flex-wrap items-center justify-between gap-3 border-b border-line bg-canvas/95 px-4 py-3 backdrop-blur sm:px-8">
          <div className="flex items-center gap-3 font-mono text-[11px] font-bold uppercase tracking-[0.18em]">
            <span className={cn("size-2.5", connected ? "animate-pulse bg-ok" : "bg-sev-critical")} aria-hidden />
            {connected ? "Live · event stream connected" : "Offline · reconnecting"}
          </div>
          <ReplayControls />
        </header>
        {health.data?.demo_replay && (
          <div role="note" className="border-b border-brand/40 bg-brand/10 px-4 py-2 font-mono text-[11px] leading-relaxed text-fg sm:px-8">
            <b className="text-brand">HOSTED DEMO ·</b> no GPU here. The Qwen2.5-VL captions and YOLO boxes were recorded on an
            RTX 3050 laptop and are replayed through the real pipeline (parser, tracking, rules, agents, approval). The
            assistant uses its offline router. Live models run locally: see the README.
          </div>
        )}
        <nav className="flex gap-1 overflow-x-auto border-b border-line px-3 py-2 lg:hidden" aria-label="main mobile">
          {NAV.map(({ to, label, end }) => (
            <NavLink key={to} to={to} end={end} className={({ isActive }) => cn("shrink-0 border px-2 py-1 font-mono text-[10px] uppercase",
              isActive ? "border-brand/40 bg-brand/10 text-brand" : "border-line text-muted")}>{label}</NavLink>
          ))}
        </nav>
        <main className="mx-auto w-full max-w-[1400px] flex-1 px-4 py-8 sm:px-8">{children}</main>
      </div>
      <Toasts />
      <KeyPrompt />
    </div>
  );
}
