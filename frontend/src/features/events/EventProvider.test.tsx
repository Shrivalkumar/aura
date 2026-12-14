import { act, screen, within } from "@testing-library/react";
import { beforeEach, describe, expect, it } from "vitest";
import { App } from "../../App";
import { routeEventToCache } from "./EventProvider";
import { qk } from "../../hooks/useApi";
import { detail, step, system } from "../../test/fixtures";
import { FakeWebSocket, mockFetch, renderApp, testQueryClient } from "../../test/utils";
import type { ServerEvent, SystemStatus, TaskDetail } from "../../types/api";

const ev = (seq: number, type: string, data: object, task_id: string | null = "task-1") =>
  ({ seq, type, task_id, ts: "2026-12-14T12:00:01Z", data }) as ServerEvent;

describe("routeEventToCache", () => {
  it("updates task detail and system caches", () => {
    const qc = testQueryClient();
    qc.setQueryData(qk.task("task-1"), detail());
    qc.setQueryData(qk.system, system());
    routeEventToCache(qc, ev(1, "task.step", { step: step({ id: "n1" }) }));
    routeEventToCache(qc, ev(2, "safety.killswitch", { killswitch: { engaged: true, reason: "x", since: null } }, null));
    expect(qc.getQueryData<TaskDetail>(qk.task("task-1"))!.steps).toHaveLength(1);
    expect(qc.getQueryData<SystemStatus>(qk.system)!.killswitch.engaged).toBe(true);
  });
});

describe("live timeline", () => {
  beforeEach(() => FakeWebSocket.reset());

  it("merges task.step events into the open task by step id", async () => {
    mockFetch({
      "/api/system/status": system(),
      "/api/approvals": [],
      "/api/tasks/task-1": detail({ steps: [step({ id: "s1", index: 0, tool: "browser.navigate", status: "running" })] }),
    });
    renderApp(<App />, { route: "/tasks/task-1", ws: true });
    const timeline = await screen.findByRole("list", { name: "Execution timeline" });
    expect(within(timeline).getAllByRole("listitem")).toHaveLength(1);
    act(() => FakeWebSocket.last().open());
    act(() => FakeWebSocket.last().emit(ev(1, "task.step", { step: step({ id: "s1", index: 0, tool: "browser.navigate", status: "succeeded" }) })));
    act(() => FakeWebSocket.last().emit(ev(2, "task.step", { step: step({ id: "s2", index: 1, tool: "browser.extract", status: "running" }) })));
    const items = await within(timeline).findAllByRole("listitem");
    expect(items).toHaveLength(2);
    expect(within(items[0]!).getByText("succeeded")).toBeInTheDocument();
    expect(within(items[1]!).getByText("browser.extract")).toBeInTheDocument();
    act(() => FakeWebSocket.last().emit(ev(3, "task.status", { status: "paused" })));
    expect(await screen.findByRole("button", { name: /^resume$/i })).toBeInTheDocument();
  });
});
