import { motion } from "framer-motion";
import type { AgentMessage } from "@/api/client";
import { AGENTS, isVeto } from "@/lib/format";

/** The LangGraph topology (multi_agent.py) with the path this incident actually took highlighted.
 * Edges light up in execution order (animated stroke); vetoed agents are outlined red; unvisited nodes stay dim. */
const W = 760;
const H = 300;
const NODES: Record<string, { x: number; y: number }> = {
  perception: { x: 90, y: 60 },
  tracking: { x: 90, y: 150 },
  telemetry: { x: 90, y: 240 },
  supervisor: { x: 260, y: 150 },
  security_analyst: { x: 420, y: 60 },
  safety: { x: 420, y: 150 },
  response: { x: 420, y: 240 },
  human: { x: 600, y: 90 },
  executor: { x: 600, y: 210 },
};

export function AgentGraph({ messages }: { messages: AgentMessage[] }) {
  const order: string[] = [];
  messages.forEach((m) => { if (m.from !== "supervisor") order.push(m.from); });
  const visited = new Set(order);
  const vetoed = new Set(messages.filter((m) => isVeto(m.content)).map((m) => m.from));
  return (
    <svg viewBox={`0 0 ${W} ${H}`} className="h-auto w-full" role="img"
      aria-label={`agent graph; execution order: ${order.join(", ")}`}>
      {/* every worker reports back to the supervisor (static edges) */}
      {Object.entries(NODES).filter(([k]) => k !== "supervisor").map(([k, p]) => (
        <line key={k} x1={NODES.supervisor.x} y1={NODES.supervisor.y} x2={p.x} y2={p.y}
          stroke="var(--color-line)" strokeWidth={2} strokeDasharray="4 6" />
      ))}
      {/* the path actually executed, drawn in order */}
      {order.map((k, i) => {
        const p = NODES[k];
        if (!p) return null;
        return (
          <motion.line key={`${k}-${i}`} x1={NODES.supervisor.x} y1={NODES.supervisor.y} x2={p.x} y2={p.y}
            stroke={vetoed.has(k) && k === "safety" ? "var(--color-sev-critical)" : "var(--color-brand)"} strokeWidth={3}
            initial={{ pathLength: 0, opacity: 0 }} animate={{ pathLength: 1, opacity: 1 }}
            transition={{ delay: i * 0.18, duration: 0.35 }} />
        );
      })}
      {Object.entries(NODES).map(([k, p]) => {
        const on = k === "supervisor" || visited.has(k);
        const veto = vetoed.has(k);
        const visits = order.filter((x) => x === k).length;
        return (
          <g key={k} transform={`translate(${p.x - 62},${p.y - 22})`} opacity={on ? 1 : 0.35}>
            <rect width={124} height={44} fill={k === "supervisor" ? "var(--color-brand)" : "var(--color-panel)"}
              stroke={veto ? "var(--color-sev-critical)" : on ? "var(--color-fg)" : "var(--color-line)"} strokeWidth={2} />
            <text x={62} y={19} textAnchor="middle" fontFamily="var(--font-mono)" fontSize={11} fontWeight={700}
              fill={k === "supervisor" ? "var(--color-ink)" : "var(--color-fg)"}>
              {AGENTS[k]?.label.split(" ")[0].toUpperCase()}
            </text>
            <text x={62} y={34} textAnchor="middle" fontFamily="var(--font-mono)" fontSize={9.5}
              fill={k === "supervisor" ? "var(--color-ink)" : "var(--color-muted)"}>
              {visits > 1 ? `${visits} checks` : AGENTS[k]?.role}
            </text>
          </g>
        );
      })}
    </svg>
  );
}
