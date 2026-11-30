import { lazy, Suspense } from "react";
import { Route, Routes } from "react-router-dom";
import { Layout } from "@/components/Layout";
import { useLiveEvents } from "@/lib/live";
import { Operations } from "@/pages/Operations";

// Operations is the landing screen; the rest load on first visit (keeps the first paint small).
const LiveMonitoring = lazy(() => import("@/pages/LiveMonitoring").then((m) => ({ default: m.LiveMonitoring })));
const DroneIntelligence = lazy(() => import("@/pages/DroneIntelligence").then((m) => ({ default: m.DroneIntelligence })));
const Incidents = lazy(() => import("@/pages/Incidents").then((m) => ({ default: m.Incidents })));
const Approvals = lazy(() => import("@/pages/Incidents").then((m) => ({ default: m.Approvals })));
const Investigation = lazy(() => import("@/pages/Investigation").then((m) => ({ default: m.Investigation })));
const AgentIntelligence = lazy(() => import("@/pages/AgentIntelligence").then((m) => ({ default: m.AgentIntelligence })));
const History = lazy(() => import("@/pages/History").then((m) => ({ default: m.History })));
const Assistant = lazy(() => import("@/pages/Assistant").then((m) => ({ default: m.Assistant })));
const Reports = lazy(() => import("@/pages/Reports").then((m) => ({ default: m.Reports })));

export function App() {
  useLiveEvents();
  return (
    <Layout>
      <Suspense fallback={<p className="font-mono text-xs uppercase text-muted">Loading…</p>}>
        <Routes>
          <Route path="/" element={<Operations />} />
          <Route path="/live" element={<LiveMonitoring />} />
          <Route path="/drone" element={<DroneIntelligence />} />
          <Route path="/incidents" element={<Incidents />} />
          <Route path="/incidents/:id" element={<Investigation />} />
          <Route path="/approvals" element={<Approvals />} />
          <Route path="/agents" element={<AgentIntelligence />} />
          <Route path="/search" element={<History />} />
          <Route path="/assistant" element={<Assistant />} />
          <Route path="/reports" element={<Reports />} />
          <Route path="*" element={<p className="font-mono text-muted">Not found.</p>} />
        </Routes>
      </Suspense>
    </Layout>
  );
}
