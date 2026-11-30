import { useQuery } from "@tanstack/react-query";
import { motion } from "framer-motion";
import { Plane } from "lucide-react";
import { api, type SiteZone } from "@/api/client";
import { cn } from "@/lib/cn";

/** The property as a zone board: one tile per zone from GET /site, arranged north → south and west → east by the
 * zones' configured GPS offsets (config/property.json). Each tile shows its restriction schedule, alert count and
 * whether the drone is there right now. A board rather than a scaled map: on this site five zones sit within
 * ~30 m of the gate, so a to-scale drawing makes their labels collide. */
function arrange(zones: SiteZone[], cols: number): SiteZone[] {
  const byLat = [...zones].sort((a, b) => b.lat - a.lat);  // north first
  const rows: SiteZone[][] = [];
  for (let i = 0; i < byLat.length; i += cols) rows.push(byLat.slice(i, i + cols).sort((a, b) => a.lon - b.lon));
  return rows.flat();
}

export function SiteMap() {
  const site = useQuery({ queryKey: ["site"], queryFn: api.site });
  const s = site.data;
  if (!s) return <div className="min-h-[240px]" />;
  const tiles = arrange(s.zones, 3);
  return (
    <div>
      <div className="mb-2 flex flex-wrap justify-between gap-2 px-1 font-mono text-[10px] uppercase tracking-wider text-muted">
        <span>N ↑ · geofence {Math.round(s.geofence_radius_m)} m · ceiling {Math.round(s.max_altitude_m)} m</span>
        <span>night {s.night_hours}</span>
      </div>
      <div className="grid grid-cols-3 gap-2" role="list" aria-label="site zones">
        {tiles.map((z) => {
          const here = z.key === s.drone_zone;
          const restricted = z.restricted !== "never";
          return (
            <motion.div key={z.key} role="listitem" layout
              className={cn("relative min-h-[78px] overflow-hidden border p-2.5", here && "pt-7",
                here ? "border-brand bg-brand/10" : z.serious_alerts ? "border-sev-critical" : "border-line",
                restricted && "bg-[repeating-linear-gradient(135deg,rgb(236_125_66/.14)_0_6px,transparent_6px_12px)]")}>
              <div className="font-mono text-[11px] font-bold uppercase leading-tight tracking-wider">{z.name}</div>
              <div className={cn("mt-1 font-mono text-[9px] uppercase tracking-wider", restricted ? "text-sev-high" : "text-muted")}>
                {z.restricted === "always" ? "restricted" : z.restricted === "night" ? "restricted at night" : "open"}
              </div>
              {z.alerts > 0 && (
                <span className={cn("mt-2 inline-block whitespace-nowrap border border-ink px-1.5 font-mono text-[10px] font-bold text-ink",
                  z.serious_alerts ? "bg-sev-critical" : "bg-brand")}>
                  {z.alerts} alert{z.alerts === 1 ? "" : "s"}
                </span>
              )}
              {here && (
                <motion.span layoutId="drone-marker" title="dock-01 is here" aria-label="drone here"
                  className="absolute top-0 right-0 flex items-center gap-1 border-b border-l border-ink bg-brand px-1.5 py-0.5 font-mono text-[9px] font-bold text-ink">
                  <Plane className="size-3" />DRONE
                </motion.span>
              )}
            </motion.div>
          );
        })}
      </div>
    </div>
  );
}
