import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import type { ReactNode } from "react";
import { MemoryRouter } from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";
import type { AgentMessage, FootageFrame, Incident } from "@/api/client";
import { AgentTimeline } from "@/components/AgentTimeline";
import { ApprovalPanel } from "@/components/ApprovalPanel";
import { FrameView } from "@/components/FrameView";
import { Markdown } from "@/components/Markdown";
import { SeverityBadge } from "@/components/ui/badge";
import { isVeto, safetyStage } from "@/lib/format";
import { SiteMap } from "@/components/SiteMap";
import { VideoProcessor } from "@/components/VideoProcessor";
import { useConsole, type LiveEvent } from "@/lib/store";
import { Assistant } from "@/pages/Assistant";
import { Approvals } from "@/pages/Incidents";
import { IncidentTable } from "@/pages/Incidents";

const mocks = vi.hoisted(() => ({
  decide: vi.fn(),
  drone: vi.fn(),
  ask: vi.fn(),
  site: vi.fn(),
  incidents: vi.fn(),
  videoSources: vi.fn(),
  videoJobs: vi.fn(),
  videoJob: vi.fn(),
  startVideo: vi.fn(),
}));
vi.mock("@/api/client", async (orig) => {
  const real = await orig<typeof import("@/api/client")>();
  return { ...real, api: { ...real.api, decide: mocks.decide, drone: mocks.drone, ask: mocks.ask, site: mocks.site,
    incidents: mocks.incidents, videoSources: mocks.videoSources, videoJobs: mocks.videoJobs, videoJob: mocks.videoJob,
    startVideo: mocks.startVideo } };
});

function wrap(ui: ReactNode) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(<QueryClientProvider client={qc}><MemoryRouter>{ui}</MemoryRouter></QueryClientProvider>);
}

// messages exactly as the backend writes them (multi_agent.py)
const MSGS: AgentMessage[] = [
  { from: "supervisor", to: "perception, tracking, telemetry", content: "-> perception, tracking, telemetry (in parallel)", ts: "2026-11-26T13:14:32.818" },
  { from: "perception", to: "supervisor", content: "Observed: Person climbing at perimeter fence (confidence high).", ts: "2026-11-26T13:14:32.819" },
  { from: "safety", to: "supervisor", content: "Drone can respond: battery 67%, ~392 min flight time, link ok.", ts: "2026-11-26T13:14:32.824" },
  { from: "safety", to: "supervisor", content: "Plan check passed: needs ~7.5% battery incl. return, altitudes under ceiling, targets inside geofence.", ts: "2026-11-26T13:14:32.828" },
  { from: "human", to: "supervisor", content: "APPROVED by guard-1", ts: "2026-11-26T13:17:37.219" },
  { from: "safety", to: "supervisor", content: "VETO at pre-flight (state changed since approval): battery 26% < 30% flight minimum", ts: "2026-11-26T13:17:37.224" },
];

const INCIDENT: Incident = {
  incident_id: "INC-abc123", alert_id: "ALR-0002", rule_id: "INTRUSION", alert: "Possible intrusion: person climbing perimeter fence, 02:30.",
  ts: "2026-11-25T02:30:00", zone: "perimeter_fence", threat: "critical", status: "awaiting_approval",
  proposed_actions: ["fly_to", "hover", "spotlight_on", "record", "notify"], approval: null,
  safety: { capability: [], plan_check: { ok: true, problems: [], battery_needed_pct: 7.5 }, preflight: null },
  trace: [], messages: MSGS.slice(0, 4), execution: [],
};

beforeEach(() => {
  mocks.decide.mockReset();
  mocks.drone.mockResolvedValue({ status: { drone_id: "dock-01", zone: "dock", battery_pct: 84, altitude_m: 0, status: "docked",
    link_ok: true, spotlight: false, recording: false, flight_ready: true, est_flight_minutes: 533 }, audit: [], fail_next: 0 });
  mocks.ask.mockReset();
});

describe("design system", () => {
  it("severity is never colour alone: icon + text label", () => {
    render(<SeverityBadge severity="critical" />);
    const badge = screen.getByLabelText("severity critical");
    expect(badge).toHaveTextContent("critical");
    expect(badge.querySelector("svg")).not.toBeNull();
  });
});

describe("safety helpers", () => {
  it("names Safety's checkpoint from the backend wording", () => {
    expect(safetyStage(MSGS[2].content)).toBe("capability");
    expect(safetyStage(MSGS[3].content)).toBe("plan check");
    expect(safetyStage(MSGS[5].content)).toBe("pre-flight");
    expect(isVeto(MSGS[5].content)).toBe(true);
    expect(isVeto(MSGS[3].content)).toBe(false);
  });
});

describe("AgentTimeline", () => {
  it("numbers real agent steps, names safety stages, marks vetoes, hides the supervisor", () => {
    render(<AgentTimeline messages={MSGS} pending={false} />);
    const steps = within(screen.getByLabelText("agent execution")).getAllByRole("listitem");
    expect(screen.getByText(/run in parallel/i)).toBeInTheDocument();
    expect(screen.getByText("Safety agent · plan check")).toBeInTheDocument();
    expect(screen.getByText("Safety agent · pre-flight")).toBeInTheDocument();
    expect(screen.getAllByLabelText("veto")).toHaveLength(1);
    expect(screen.getByText("13:17:37.224")).toBeInTheDocument();  // backend timestamp, not client time
    expect(steps.length).toBe(1 + 5);  // parallel note + 5 non-supervisor messages
    expect(screen.queryByText(/human approval required/i)).toBeNull();
  });

  it("shows the pending human step while waiting", () => {
    render(<AgentTimeline messages={MSGS.slice(0, 4)} pending />);
    expect(screen.getByText(/human approval required/i)).toBeInTheDocument();
  });
});

describe("ApprovalPanel", () => {
  it("shows the three safety checks and sends the decision to the backend", async () => {
    mocks.decide.mockResolvedValue({ ...INCIDENT, status: "executed", approval: { approved: true, by: "console-operator" },
      execution: [{ command: "fly_to", ok: true }] });
    wrap(<ApprovalPanel incident={INCIDENT} />);
    expect(screen.getByText("1 · capability")).toBeInTheDocument();
    expect(screen.getByText(/needs ~7.5% battery/)).toBeInTheDocument();
    expect(screen.getByText("runs after approval")).toBeInTheDocument();
    await waitFor(() => expect(screen.getByText("84%")).toBeInTheDocument());  // live drone status
    fireEvent.click(screen.getByRole("button", { name: /approve/i }));
    await waitFor(() => expect(mocks.decide).toHaveBeenCalledWith("INC-abc123", true));
  });

  it("reject sends approved=false; decided incidents have no buttons", async () => {
    mocks.decide.mockResolvedValue({ ...INCIDENT, status: "rejected_by_human" });
    const { unmount } = wrap(<ApprovalPanel incident={INCIDENT} />);
    fireEvent.click(screen.getByRole("button", { name: /reject/i }));
    await waitFor(() => expect(mocks.decide).toHaveBeenCalledWith("INC-abc123", false));
    unmount();
    wrap(<ApprovalPanel incident={{ ...INCIDENT, status: "executed", approval: { approved: true, by: "guard-1" } }} />);
    expect(screen.queryByRole("button", { name: /approve/i })).toBeNull();
    expect(screen.getByText("approved by guard-1")).toBeInTheDocument();
  });
});

describe("IncidentTable", () => {
  it("lists incidents with threat and status", () => {
    wrap(<IncidentTable rows={[INCIDENT]} empty="none" />);
    expect(screen.getByText(INCIDENT.alert!)).toBeInTheDocument();
    expect(screen.getByLabelText("severity critical")).toBeInTheDocument();
    expect(screen.getByText("Awaiting approval")).toBeInTheDocument();
  });
});

describe("FrameView", () => {
  const frame: FootageFrame = {
    index: 1, name: "f.jpg", image_url: "/footage-image/f.jpg", width: 1000, height: 500, ts: "2026-11-25T23:30:00",
    caption: "", boxes: [{ cls: "person", raw: "person", conf: 0.91, box: [10, 10, 100, 200] }],
    detections: [{ object_type: "person", label: "Person", entity_id: "P001" }], alerts: [], truth: {},
  };
  it("labels a box with its tracking id only when the pairing is unambiguous", () => {
    const { container, rerender } = render(<FrameView frame={frame} />);
    expect(container.textContent).toContain("P001 · person 91%");
    rerender(<FrameView frame={{ ...frame, boxes: [...frame.boxes, { cls: "person", raw: "person", conf: 0.6, box: [200, 10, 260, 200] }] }} />);
    expect(container.textContent).not.toContain("P001");
  });
});

describe("Markdown", () => {
  it("renders report structure and never injects HTML", () => {
    const { container } = render(<Markdown text={"# Report\n## Vehicles\n| Id | Vehicle |\n|---|---|\n| V003 | Blue Ford F150 |\n- <script>alert(1)</script> **bold**"} />);
    expect(screen.getByText("Vehicles")).toBeInTheDocument();
    expect(screen.getByText("Blue Ford F150")).toBeInTheDocument();
    expect(container.querySelector("script")).toBeNull();
    expect(container.textContent).toContain("<script>alert(1)</script>");
    expect(container.querySelector("b")).toHaveTextContent("bold");
  });
});

describe("Assistant", () => {
  it("shows the answer, the tool calls and the retrieved evidence", async () => {
    mocks.ask.mockResolvedValue({ answer: "The blue Ford F150 entered twice, at 11:58 and 18:30.", mode: "llm",
      tool_calls: ['get_entity_history({"query": "blue ford f150"})'],
      evidence: [{ tool: "get_entity_history", args: { query: "blue ford f150" }, output: "V003 blue ford f150: entered 2x (11:58, 18:30)" }] });
    wrap(<Assistant />);
    fireEvent.change(screen.getByLabelText("question"), { target: { value: "How many times did the blue Ford F150 enter today?" } });
    fireEvent.click(screen.getByRole("button", { name: /^ask$/i }));
    expect(await screen.findByText(/entered twice, at 11:58 and 18:30/)).toBeInTheDocument();
    expect(screen.getByText("LLM agent")).toBeInTheDocument();
    expect(screen.getByText(/Retrieved evidence \(1\)/)).toBeInTheDocument();
    expect(screen.getByText(/entered 2x \(11:58, 18:30\)/)).toBeInTheDocument();
    expect(mocks.ask).toHaveBeenCalledWith("How many times did the blue Ford F150 enter today?", expect.anything());
  });
});

describe("SiteMap (zone board)", () => {
  it("orders zones north to south, marks the drone and alert counts", async () => {
    const z = (key: string, lat: number, lon: number, alerts = 0, restricted = "never") =>
      ({ key, name: key.replace("_", " "), lat, lon, restricted, adjacent: [], alerts, serious_alerts: alerts ? 1 : 0 });
    mocks.site.mockResolvedValue({ property_name: "p", center: { lat: 0, lon: 0 }, geofence_radius_m: 400, max_altitude_m: 120,
      night_hours: "22:00-05:00", drone_zone: "main_gate", drone_status: "investigating",
      zones: [z("main_gate", 0, 0, 4), z("warehouse", 3, -1, 2, "always"), z("garage", 2, 1, 0, "night"),
        z("driveway", -1, 0)] });
    wrap(<SiteMap />);
    const tiles = await screen.findAllByRole("listitem");
    // rows of 3, north first; each row west -> east; the southernmost zone starts the next row
    expect(tiles.map((t) => t.textContent?.split(/RESTRICTED|OPEN/i)[0].replace("DRONE", "").trim().toLowerCase())).toEqual(
      ["warehouse", "main gate", "garage", "driveway"]);
    expect(within(tiles[1]).getByLabelText("drone here")).toBeInTheDocument();
    expect(within(tiles[1]).getByText("4 alerts")).toBeInTheDocument();
    expect(within(tiles[2]).getByText(/restricted at night/i)).toBeInTheDocument();
  });
});

describe("Approvals", () => {
  it("puts the decision for every pending incident on the page", async () => {
    mocks.incidents.mockResolvedValue([INCIDENT, { ...INCIDENT, incident_id: "INC-def456", alert: "Unknown Black SUV" }]);
    wrap(<Approvals />);
    expect(await screen.findByText(/Waiting for a decision · 2/)).toBeInTheDocument();
    expect(screen.getAllByRole("button", { name: /approve/i })).toHaveLength(2);
  });
});

describe("live feed seeding", () => {
  it("merges history from GET /events without duplicates, newest first", () => {
    const ev = (seq: number) => ({ seq, type: "frame", data: { frame_id: seq, ts: "", zone: "", altitude_m: 0,
      battery_pct: 0, status: "", description: "", logs: [] } }) as LiveEvent;
    useConsole.setState({ feed: [ev(5)] });
    useConsole.getState().seed([ev(3), ev(4), ev(5)]);
    expect(useConsole.getState().feed.map((e) => e.seq)).toEqual([5, 4, 3]);
  });
});

describe("VideoProcessor", () => {
  it("starts a job and shows processed frames with tracking ids, alerts and incident links", async () => {
    const frame = { index: 1, name: "f.jpg", image_url: "/videos/VID-1/frames/1.jpg", width: 160, height: 120,
      ts: "2026-11-25T23:40:00", offset_s: 0, caption: "One person walking at night.",
      boxes: [{ cls: "person", raw: "person", conf: 0.91, box: [10, 10, 50, 100] }],
      detections: [{ object_type: "person", label: "Person in jacket", entity_id: "P001", verified: true, source: "vlm" }],
      alerts: [{ alert_id: "ALR-0001", rule_id: "NIGHT_PERSON", severity: "high", message: "Person detected at night" }],
      incidents: [{ incident_id: "INC-1", status: "awaiting_approval" }], timings: { yolo_s: 0.4, vlm_s: 7.7, pipeline_s: 0.2 } };
    const job = { job_id: "VID-1", source: "night.mp4", status: "done", every_s: 4, max_frames: 6, zone: "main_gate",
      start: "2026-11-25T23:40:00", total: 1, done: 1, stage: "done", alerts: frame.alerts, incidents: frame.incidents,
      error: null, annotated: true, seconds: 9.1, frames: [frame] };
    mocks.videoSources.mockResolvedValue([{ name: "night.mp4", size_mb: 2, duration_s: 22, uploaded: false }]);
    mocks.videoJobs.mockResolvedValue([job]);
    mocks.videoJob.mockResolvedValue(job);
    mocks.startVideo.mockResolvedValue({ ...job, status: "queued", done: 0, frames: [] });
    const { container } = wrap(<VideoProcessor />);
    expect(await screen.findByText("One person walking at night.")).toBeInTheDocument();
    expect(container.textContent).toContain("P001 · person 91%");          // box labelled with the tracking id
    expect(screen.getByText("Person detected at night")).toBeInTheDocument();
    expect(screen.getByText("INC-1 →").closest("a")).toHaveAttribute("href", "/incidents/INC-1");
    expect(screen.getByText(/annotated video/i).closest("a")).toHaveAttribute("href", "/videos/VID-1/annotated.mp4");
    fireEvent.click(screen.getByRole("button", { name: /^process$/i }));
    await waitFor(() => expect(mocks.startVideo).toHaveBeenCalledWith(expect.objectContaining({ source: "night.mp4", zone: "main_gate" })));
  });

  it("plays the original clip; clicking a timeline event seeks there and the boxes and analysis follow", async () => {
    const mk = (index: number, offset_s: number, caption: string, extra = {}) => ({ index, name: `f${index}.jpg`,
      image_url: `/videos/VID-2/frames/${index}.jpg`, width: 160, height: 120, ts: `2026-11-25T23:40:0${index}`, offset_s,
      caption, boxes: [], detections: [], alerts: [], incidents: [], timings: { yolo_s: 0.1, vlm_s: 5, pipeline_s: 0.1 }, ...extra });
    const f2 = mk(2, 8, "A person climbs the fence.", {
      boxes: [{ cls: "person", raw: "person", conf: 0.8, box: [20, 20, 60, 110] }],
      detections: [{ object_type: "person", label: "person", action: "climbing", entity_id: "P002", verified: true, source: "vlm" }],
      alerts: [{ alert_id: "ALR-9", rule_id: "FENCE_CLIMB", severity: "critical", message: "Climbing at the fence" }] });
    const job = { job_id: "VID-2", source: "walk.mp4", status: "done", every_s: 4, max_frames: 6, zone: "perimeter_fence",
      start: "2026-11-25T23:40:00", total: 2, done: 2, stage: "done", alerts: f2.alerts, incidents: [], error: null,
      annotated: false, seconds: 10, frames: [mk(1, 0, "Empty fence line."), f2] };
    vi.spyOn(HTMLMediaElement.prototype, "pause").mockImplementation(() => undefined);  // jsdom has no media
    mocks.videoSources.mockResolvedValue([{ name: "walk.mp4", size_mb: 2, duration_s: 12, uploaded: false }]);
    mocks.videoJobs.mockResolvedValue([job]);
    mocks.videoJob.mockResolvedValue(job);
    const { container } = wrap(<VideoProcessor />);
    await screen.findByLabelText("event timeline");
    const video = container.querySelector("video")!;
    expect(video).toHaveAttribute("src", "/videos/VID-2/source.mp4");              // the real clip, not an animation
    expect(screen.getByText(/simulated live monitoring/i)).toBeInTheDocument();
    expect(screen.getByTestId("overlay-source")).toHaveTextContent("analysed frame 1");
    fireEvent.click(screen.getByText("P002 person · climbing"));                    // timeline event at 8 s
    expect(video.currentTime).toBe(8);
    await waitFor(() => expect(screen.getByTestId("overlay-source")).toHaveTextContent("analysed frame 2 @ 8.0 s"));
    expect(container.textContent).toContain("P002 · person 80%");                  // its box over the video
    expect(screen.getByText("A person climbs the fence.")).toBeInTheDocument();     // analysis panel followed
    expect(screen.getByText(/FENCE_CLIMB \(critical\)/)).toBeInTheDocument();
  });
});
