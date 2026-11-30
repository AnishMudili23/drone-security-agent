import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Check, Plane, ShieldCheck, ShieldX, X } from "lucide-react";
import { api, errorText, type Incident } from "@/api/client";
import { Button } from "@/components/ui/button";
import { Card, CardBody, CardHeader } from "@/components/ui/card";
import { useConsole } from "@/lib/store";
import { cn } from "@/lib/cn";
import { zoneName } from "@/lib/format";

type PlanCheck = { ok?: boolean; problems?: string[]; battery_needed_pct?: number } | null | undefined;

function Check3({ label, ok, detail }: { label: string; ok: boolean | null; detail: string }) {
  return (
    <li className="flex items-start gap-3 border-b border-line/60 py-2 last:border-0">
      {ok === null ? <span className="mt-0.5 size-4 border border-muted" aria-label="not yet" />
        : ok ? <ShieldCheck className="mt-0.5 size-4 shrink-0 text-ok" aria-label="passed" />
          : <ShieldX className="mt-0.5 size-4 shrink-0 text-sev-critical" aria-label="vetoed" />}
      <div>
        <div className="font-mono text-[11px] font-bold uppercase tracking-wider">{label}</div>
        <div className={cn("text-sm", ok === false ? "text-sev-critical" : "text-muted")}>{detail}</div>
      </div>
    </li>
  );
}

/** Human-in-the-loop decision: proposed actions, why, the three safety checks, live drone status. */
export function ApprovalPanel({ incident, index }: { incident: Incident; index?: string }) {
  const qc = useQueryClient();
  const toast = useConsole((s) => s.toast);
  const drone = useQuery({ queryKey: ["drone"], queryFn: api.drone });
  const pending = incident.status === "awaiting_approval";
  const decide = useMutation({
    mutationFn: (approved: boolean) => api.decide(incident.incident_id, approved),
    onSuccess: (rec) => {
      qc.invalidateQueries();
      const flew = (rec.execution ?? []).some((x) => x.command === "fly_to" && x.ok);
      toast({ tone: rec.status === "executed" ? "ok" : "info", title: `Incident ${rec.status.replace(/_/g, " ")}`,
        body: rec.approval?.approved ? (flew ? "Drone dispatched." : "Safety vetoed at pre-flight: guard dispatched, no flight.")
          : "No drone action taken." });
    },
    onError: (e) => toast({ tone: "critical", title: "Decision failed", body: errorText(e) }),
  });
  const safety = (incident.safety ?? {}) as { capability?: string[] | null; plan_check?: PlanCheck; preflight?: string[] | null };
  const cap = safety.capability;
  const plan = safety.plan_check;
  const pre = safety.preflight;
  const st = drone.data?.status;
  return (
    <Card tone={pending ? "light" : "dark"}>
      <CardHeader index={index} title="Human approval"
        right={pending ? <span className="font-mono text-[10px] font-medium uppercase text-brand">decision needed</span> : null} />
      <CardBody className="space-y-4">
        <div>
          <div className="font-mono text-[10px] font-bold uppercase tracking-[0.14em] text-muted">Proposed actions</div>
          <div className="mt-2 flex flex-wrap gap-1.5">
            {(incident.proposed_actions ?? []).map((a, i) => (
              <span key={i} className={cn("inline-flex items-center gap-1 border px-2 py-0.5 font-mono text-[11px] font-bold",
                pending ? "border-brand/40 text-fg" : "border-line")}>
                {["fly_to", "hover", "orbit", "descend"].includes(a) && <Plane className="size-3" />}{a}
              </span>
            ))}
          </div>
        </div>
        <ul className={cn("border px-3", pending ? "border-brand/40 bg-raised" : "border-line")}>
          <Check3 label="1 · capability" ok={cap ? cap.length === 0 : null}
            detail={cap?.length ? cap.join("; ") : cap ? "link, battery and geofence ok" : "not run"} />
          <Check3 label="2 · plan check" ok={plan ? !!plan.ok : null}
            detail={plan ? (plan.ok ? `needs ~${plan.battery_needed_pct}% battery incl. return; under ceiling`
              : (plan.problems ?? []).join("; ")) : "no flight in plan"} />
          <Check3 label="3 · pre-flight" ok={pre ? pre.length === 0 : null}
            detail={pre ? (pre.length ? pre.join("; ") : "passed right before execution") : "runs after approval"} />
        </ul>
        {st && (
          <div className="grid grid-cols-3 gap-2 font-mono text-[11px]">
            <div><div className="opacity-60">BATTERY</div><b>{st.battery_pct.toFixed(0)}%</b></div>
            <div><div className="opacity-60">LINK</div><b>{st.link_ok ? "OK" : "DOWN"}</b></div>
            <div><div className="opacity-60">DRONE</div><b>{st.status} · {zoneName(st.zone)}</b></div>
          </div>
        )}
        {pending ? (
          <div className="flex gap-3">
            <Button variant="approve" size="lg" className="flex-1" disabled={decide.isPending}
              onClick={() => decide.mutate(true)}><Check className="size-4" />Approve</Button>
            <Button variant="danger" size="lg" className="flex-1" disabled={decide.isPending}
              onClick={() => decide.mutate(false)}><X className="size-4" />Reject</Button>
          </div>
        ) : (
          <div className="font-mono text-xs">
            Decision: <b>{incident.approval ? `${incident.approval.approved ? "approved" : "rejected"} by ${incident.approval.by}`
              : "none needed"}</b>
          </div>
        )}
      </CardBody>
    </Card>
  );
}
