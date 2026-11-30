export const hhmm = (iso?: string | null) => (iso ? iso.slice(11, 16) : "--:--");
export const clock = (iso?: string | null) => (iso ? iso.slice(11, 23) : "");

export const zoneName = (z?: string | null) => (z ? z.replace(/_/g, " ") : "");

export const AGENTS: Record<string, { label: string; short: string; role: string }> = {
  supervisor: { label: "Supervisor", short: "SUP", role: "routes on shared state" },
  perception: { label: "Perception agent", short: "PER", role: "evidence quality" },
  tracking: { label: "Tracking / memory agent", short: "MEM", role: "seen before?" },
  telemetry: { label: "Telemetry agent", short: "TEL", role: "drone position" },
  security_analyst: { label: "Security analyst", short: "SEC", role: "threat level" },
  safety: { label: "Safety agent", short: "SAF", role: "can it fly?" },
  response: { label: "Response agent", short: "RSP", role: "what to do" },
  human: { label: "Human operator", short: "HUM", role: "approve / reject" },
  executor: { label: "Executor", short: "EXE", role: "drone API" },
};

/** Which of Safety's three checkpoints a message belongs to (from the message wording the backend writes). */
export function safetyStage(content: string): "capability" | "plan check" | "pre-flight" {
  const c = content.toLowerCase();
  if (c.startsWith("plan check") || c.startsWith("veto plan")) return "plan check";
  if (c.includes("pre-flight")) return "pre-flight";
  return "capability";
}

export const isVeto = (content: string) => /VETO|REJECTED/.test(content);
