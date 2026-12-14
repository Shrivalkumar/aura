import { screen, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { App } from "../App";
import { detail, step, system, task } from "../test/fixtures";
import { mockFetch, networkDown, renderApp } from "../test/utils";

const ROUTES = ["/", "/live", "/tasks/task-1", "/memory", "/skills", "/tools", "/models", "/safety", "/settings"];

const EMPTY = {
  "/api/health": { status: "ok", checks: {}, version: "0.1.0" },
  "/api/system/status": system(),
  "/api/tasks": { items: [], total: 0 },
  "/api/approvals": [],
  "/api/safety/status": {
    killswitch: { engaged: false, reason: null, since: null },
    permission_levels: [],
    sandboxed: true,
    workspace_dirs: [],
    command_allowlist: [],
    browser_blocked_domains: [],
  },
  "/api/audit": [],
  "/api/tools": [],
  "/api/tools/executions": [],
  "/api/llm/providers": [],
  "/api/llm/usage": { totals: { calls: 0, failures: 0, input_tokens: 0, output_tokens: 0, rate_limited: 0 }, by_provider: [], recent: [] },
  "/api/llm/routing": [],
  "/api/memory": [],
  "/api/skills": [],
};

describe("pages with backend down", () => {
  it.each(ROUTES)("%s renders an error state, not a crash", async (route) => {
    networkDown();
    renderApp(<App />, { route });
    // the shell is always there, including the kill switch
    expect(screen.getByRole("button", { name: /halt all agent activity/i })).toBeInTheDocument();
    expect(screen.getByRole("navigation", { name: "Main" })).toBeInTheDocument();
    if (route !== "/settings") {
      const alerts = await screen.findAllByRole("alert", {}, { timeout: 3000 });
      expect(alerts.some((a) => /backend unreachable|cannot reach|unavailable/i.test(a.textContent ?? ""))).toBe(true);
    }
  });
});

describe("pages with an empty backend", () => {
  it("command center shows empty states", async () => {
    mockFetch(EMPTY);
    renderApp(<App />, { route: "/" });
    expect(await screen.findByText("No active tasks")).toBeInTheDocument();
    expect(screen.getByText("No finished tasks yet")).toBeInTheDocument();
    expect(await screen.findByText("none configured")).toBeInTheDocument();
  });

  it.each([
    ["/memory", "No preference memories"],
    ["/skills", "No skills yet"],
    ["/tools", "No tools registered"],
    ["/models", "No providers"],
    ["/safety", "Nothing waiting for you"],
    ["/live", "No task is running"],
  ])("%s shows its empty state", async (route, text) => {
    mockFetch(EMPTY);
    renderApp(<App />, { route });
    expect(await screen.findByText(text)).toBeInTheDocument();
  });

  it("survives malformed payloads ({} everywhere)", async () => {
    const garbage = Object.fromEntries(Object.keys(EMPTY).map((k) => [k, {}]));
    for (const route of ROUTES) {
      mockFetch({ ...garbage, "/api/tasks/task-1": { id: "task-1" } });
      const { unmount } = renderApp(<App />, { route });
      await screen.findAllByRole("navigation");
      await new Promise((r) => setTimeout(r, 20));
      unmount();
    }
  });
});

describe("task inspector", () => {
  it("renders plan, timeline, and an honest result", async () => {
    mockFetch({
      ...EMPTY,
      "/api/tasks/task-1": detail({
        status: "completed",
        finished_at: "2026-12-14T12:01:00Z",
        plan: {
          summary: "Open the site and read the heading",
          version: 1,
          assumptions: [],
          missing_information: [],
          subtasks: [
            { id: "st1", title: "Navigate", description: "", depends_on: [], priority: 1, preconditions: [], postconditions: ["page loaded"], status: "done", assigned_agent: null, max_steps: 5 },
            { id: "st2", title: "Read heading", description: "", depends_on: ["st1"], priority: 1, preconditions: [], postconditions: [], status: "failed", assigned_agent: null, max_steps: 5 },
          ],
        },
        steps: [
          step({ id: "a", index: 0, kind: "plan", tool: null, status: "succeeded", rationale: "Two subtasks" }),
          step({ id: "b", index: 1, status: "failed", attempt: 2, verification: { status: "failed", detail: "heading not found" } }),
        ],
        result: { success: false, summary: "Could not read the heading", completed: ["Opened example.com"], incomplete: ["Read heading"], verification: null },
        children: [task({ id: "child-1", parent_id: "task-1", objective: "Sub-agent job", status: "completed" })],
      }),
    });
    renderApp(<App />, { route: "/tasks/task-1" });
    expect(await screen.findByText("Objective not achieved")).toBeInTheDocument();
    const result = screen.getByRole("region", { name: "Task result" });
    expect(within(result).getByText("Opened example.com")).toBeInTheDocument();
    expect(within(result).getByText("Read heading")).toBeInTheDocument();
    const timeline = screen.getByRole("list", { name: "Execution timeline" });
    expect(within(timeline).getByText("attempt 2")).toBeInTheDocument();
    expect(within(timeline).getByText(/heading not found/)).toBeInTheDocument();
    expect(screen.getByText("Navigate")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /delete/i })).toBeInTheDocument();
  });

  it("shows not found for a missing task", async () => {
    mockFetch(EMPTY);
    renderApp(<App />, { route: "/tasks/nope" });
    expect(await screen.findByText("Not available")).toBeInTheDocument();
  });
});

describe("models page", () => {
  it("renders unknown cost instead of inventing one", async () => {
    mockFetch({
      ...EMPTY,
      "/api/llm/usage": {
        totals: { calls: 2, failures: 1, input_tokens: 100, output_tokens: 20, rate_limited: 1 },
        by_provider: [{ provider: "openai", model: "gpt-x", calls: 2, failures: 1, input_tokens: 100, output_tokens: 20, avg_duration_ms: 900, estimated_cost_usd: null }],
        recent: [
          { id: "c1", ts: "2026-12-14T12:00:00Z", task_id: null, provider: "openai", model: "gpt-x", purpose: "plan", operation: "chat", input_tokens: 50, output_tokens: 10, duration_ms: 800, retries: 1, success: false, error_code: "rate_limited", estimated_cost_usd: null, routing_reason: "primary" },
        ],
      },
    });
    renderApp(<App />, { route: "/models" });
    expect((await screen.findAllByText("unknown")).length).toBeGreaterThanOrEqual(2);
    expect(screen.getByText("rate_limited")).toBeInTheDocument();
  });
});
