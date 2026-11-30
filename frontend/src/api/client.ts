/** Typed REST client. Types come from src/api/schema.d.ts, generated from the FastAPI OpenAPI schema
 * (`python scripts/export_openapi.py && npm run gen:api`), so the frontend cannot drift from the backend. */
import axios from "axios";
import type { components } from "./schema";

type S = components["schemas"];
export type Alert = S["AlertOut"];
export type Incident = S["IncidentOut"];
export type AgentMessage = S["AgentMessage"];
export type Overview = S["OverviewOut"];
export type DroneInfo = S["DroneOut"];
export type DroneStatus = S["DroneStatusOut"];
export type Entity = S["EntityOut"];
export type TelemetryPoint = S["TelemetryPoint"];
export type Scenario = S["ScenarioOut"];
export type AskAnswer = S["AskOut"];
export type FootageClip = S["FootageClip"];
export type FootageFrame = S["FootageFrame"];
export type Site = S["SiteOut"];
export type SiteZone = S["SiteZone"];
export type EventRow = S["EventOut"];

export interface VideoSource { name: string; size_mb: number; duration_s: number | null; uploaded: boolean }
export interface VideoFrame {
  index: number; name: string; image_url: string; width: number | null; height: number | null; ts: string;
  offset_s: number; caption: string; boxes: Record<string, unknown>[]; detections: Record<string, unknown>[];
  alerts: { alert_id: string; rule_id: string; severity: string; message: string }[];
  incidents: { incident_id: string; status: string }[]; timings: { yolo_s: number; vlm_s: number; pipeline_s: number };
}
export interface VideoJob {
  job_id: string; source: string; status: "queued" | "running" | "done" | "failed"; every_s: number; max_frames: number;
  zone: string; start: string; total: number; done: number; stage: string; frames?: VideoFrame[];
  alerts: { alert_id: string; rule_id: string; severity: string; message: string }[];
  incidents: { incident_id: string; status: string }[]; error: string | null; annotated: boolean; seconds: number;
  warnings?: string[];
  summary?: string;
  summary_llm?: string;
}

export interface VideoMoment { job_id: string; source: string; index: number; offset_s: number }

export interface Explanation { alert_id: string; explanation: string; evidence: Record<string, unknown> }
export interface DetectionRow {
  frame_id: number; ts: string; entity_id: string | null; object_type: string; label: string;
  action: string | null; zone: string; log_line: string;
}
export interface SearchHit { frame_id: number; ts: string; zone: string; text?: string; description?: string; score?: number }
export interface Health {
  status: string; dependencies: Record<string, boolean>; frames_processed: number; property: string;
  durable_incidents: boolean; llm_model: string | null; demo_replay?: boolean;
}

export const http = axios.create({ baseURL: "", timeout: 180_000 });

// API_KEY on the server -> a 401 asks the operator for the key (stored as the dsa_key cookie, which the browser
// also sends with <img> and WebSocket requests)
http.interceptors.response.use(undefined, (e) => {
  if (axios.isAxiosError(e) && e.response?.status === 401) {
    import("@/lib/store").then(({ useConsole }) => useConsole.getState().setNeedKey(true));
  }
  return Promise.reject(e);
});

export function setApiKey(key: string) {
  document.cookie = `dsa_key=${encodeURIComponent(key)}; path=/; SameSite=Strict`;
}

/** Learned normality (GET /anomalies, GET /baseline): context from past days, never an alert. */
export type Anomaly = {
  anomaly_id: string; ts: string; last_seen: string; sightings: number; frame_id: number; entity_id: string | null;
  label: string; zone: string; zones: string[]; summary: string; score: number; p: number; days: number;
  kind: string; alert_ids: string[]; caught_by_rules: boolean;
};
export type BaselineProfile = {
  days: number; first_day: string | null; last_day: string | null; kinds: string[];
  rows: { zone: string; hours: number[] }[]; regular_vehicles: [string, number][];
};

export const api = {
  health: () => http.get<Health>("/health").then((r) => r.data),
  overview: () => http.get<Overview>("/overview").then((r) => r.data),
  scenario: () => http.get<Scenario>("/scenario").then((r) => r.data),
  step: (n: number) => http.post<Scenario>("/scenario/step", { n }).then((r) => r.data),
  runAll: () => http.post<Scenario>("/scenario/run").then((r) => r.data),
  reset: () => http.post<Scenario>("/scenario/reset").then((r) => r.data),
  alerts: (params?: { min_severity?: string; start?: string; end?: string }) =>
    http.get<Alert[]>("/alerts", { params }).then((r) => r.data),
  explain: (id: string) => http.get<Explanation>(`/alerts/${id}/explain`).then((r) => r.data),
  incidents: () => http.get<Incident[]>("/incidents").then((r) => r.data),
  incident: (id: string) => http.get<Incident>(`/incidents/${id}`).then((r) => r.data),
  decide: (id: string, approved: boolean, by = "console-operator", note = "") =>
    http.post<Incident>(`/incidents/${id}/decision`, { approved, by, note }).then((r) => r.data),
  drone: () => http.get<DroneInfo>("/drone").then((r) => r.data),
  inject: (body: { battery_pct?: number; link_ok?: boolean; fail_next?: number }) =>
    http.post<DroneInfo>("/drone/inject", body).then((r) => r.data),
  telemetry: () => http.get<TelemetryPoint[]>("/telemetry").then((r) => r.data),
  entities: () => http.get<Entity[]>("/entities").then((r) => r.data),
  query: (params: Record<string, string | undefined>) =>
    http.get<DetectionRow[]>("/query", { params }).then((r) => r.data),
  search: (q: string, k = 5) => http.get<SearchHit[]>("/search", { params: { q, k } }).then((r) => r.data),
  ask: (question: string) => http.post<AskAnswer>("/ask", { question }).then((r) => r.data),
  anomalies: () => http.get<Anomaly[]>("/anomalies").then((r) => r.data),
  baseline: (kind?: string[]) => http.get<BaselineProfile>("/baseline", { params: { kind }, paramsSerializer: { indexes: null } }).then((r) => r.data),
  report: () => http.get<{ report: string }>("/report").then((r) => r.data.report),
  site: () => http.get<Site>("/site").then((r) => r.data),
  events: (limit = 200) => http.get<EventRow[]>("/events", { params: { limit } }).then((r) => r.data),
  videoSources: () => http.get<VideoSource[]>("/videos/sources").then((r) => r.data),
  videoJobs: () => http.get<VideoJob[]>("/videos").then((r) => r.data),
  videoJob: (id: string) => http.get<VideoJob>(`/videos/${id}`).then((r) => r.data),
  videoLocate: (incidentId: string) =>
    http.get<VideoMoment>(`/videos/locate/${incidentId}`).then((r) => r.data),
  startVideo: (body: { source: string; every_s: number; max_frames: number; zone: string; start?: string }) =>
    http.post<VideoJob>("/videos", body).then((r) => r.data),
  uploadVideo: (file: File) => {
    const fd = new FormData();
    fd.append("file", file);
    return http.post<{ name: string }>("/videos/upload", fd).then((r) => r.data);
  },
  footageClips: () => http.get<FootageClip[]>("/footage").then((r) => r.data),
  footage: (clip: string) => http.get<FootageFrame[]>(`/footage/${clip}`).then((r) => r.data),
};

/** Human-readable error for toasts (FastAPI puts the reason in `detail`). */
export function errorText(e: unknown): string {
  if (axios.isAxiosError(e)) {
    const d = e.response?.data as { detail?: unknown } | undefined;
    return typeof d?.detail === "string" ? d.detail : e.message;
  }
  return String(e);
}
