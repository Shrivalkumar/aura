import { describe, expect, it } from "vitest";
import {
  acceptSeq,
  applyApprovalEvent,
  applyObservationEvent,
  applyTaskEvent,
  applyTaskListEvent,
  beforeAfter,
  mergeStep,
  parseEvent,
} from "./eventMerge";
import { approval, detail, step, task } from "../test/fixtures";
import type { ServerEvent } from "../types/api";

const ev = (type: string, data: object, task_id: string | null = "task-1", seq = 1): ServerEvent =>
  ({ seq, type, task_id, ts: "2026-12-14T12:00:05Z", data }) as ServerEvent;

describe("mergeStep", () => {
  it("inserts new steps in index order", () => {
    const out = mergeStep([step({ id: "a", index: 0 }), step({ id: "c", index: 2 })], step({ id: "b", index: 1 }));
    expect(out.map((s) => s.id)).toEqual(["a", "b", "c"]);
  });
  it("updates an existing step by id without duplicating", () => {
    const out = mergeStep([step({ id: "a", status: "running" })], step({ id: "a", status: "succeeded", duration_ms: 42 }));
    expect(out).toHaveLength(1);
    expect(out[0]).toMatchObject({ status: "succeeded", duration_ms: 42 });
  });
  it("ignores malformed steps and tolerates missing arrays", () => {
    expect(mergeStep(undefined, step({ id: "x" }))).toHaveLength(1);
    expect(mergeStep([step()], { foo: 1 } as never)).toHaveLength(1);
    expect(mergeStep(null, null)).toEqual([]);
  });
});

describe("applyTaskEvent", () => {
  it("merges task.step events into the matching task", () => {
    const d = detail({ steps: [step({ id: "s1", status: "running" })] });
    const next = applyTaskEvent(d, ev("task.step", { step: step({ id: "s1", status: "failed" }) }))!;
    expect(next.steps[0]!.status).toBe("failed");
    const next2 = applyTaskEvent(next, ev("task.step", { step: step({ id: "s2", index: 1 }) }))!;
    expect(next2.steps).toHaveLength(2);
    expect(next2.step_count).toBe(2);
  });
  it("patches status, error, plan and result", () => {
    let d = detail();
    d = applyTaskEvent(d, ev("task.status", { status: "failed", error: { code: "x", message: "boom" } }))!;
    expect(d.status).toBe("failed");
    expect(d.error?.message).toBe("boom");
    d = applyTaskEvent(d, ev("task.plan", { plan: { summary: "p", subtasks: [], assumptions: [], missing_information: [], version: 2 } }))!;
    expect(d.plan?.version).toBe(2);
    d = applyTaskEvent(d, ev("task.result", { result: { success: false, summary: "", completed: ["a"], incomplete: ["b"], verification: null } }))!;
    expect(d.result?.incomplete).toEqual(["b"]);
  });
  it("ignores events for other tasks but patches child tasks", () => {
    const d = detail({ children: [task({ id: "child", parent_id: "task-1", status: "running" })] });
    expect(applyTaskEvent(d, ev("task.status", { status: "failed" }, "other"))).toBe(d);
    const next = applyTaskEvent(d, ev("task.status", { status: "completed" }, "child"))!;
    expect(next.children[0]!.status).toBe("completed");
    expect(next.status).toBe("running");
  });
  it("ignores malformed payloads", () => {
    const d = detail();
    expect(applyTaskEvent(d, ev("task.status", {}))).toBe(d);
    expect(applyTaskEvent(d, ev("task.step", { step: null }))).toBe(d);
    expect(applyTaskEvent(undefined, ev("task.status", { status: "failed" }))).toBeUndefined();
  });
});

describe("applyTaskListEvent", () => {
  it("patches status in task lists", () => {
    const list = { items: [task({ id: "task-1" }), task({ id: "t2" })], total: 2 };
    const next = applyTaskListEvent(list, ev("task.status", { status: "paused" }))!;
    expect(next.items[0]!.status).toBe("paused");
    expect(applyTaskListEvent(list, ev("task.status", { status: "paused" }, "nope"))).toBe(list);
  });
});

describe("approvals", () => {
  it("adds requested and removes decided approvals", () => {
    let list = applyApprovalEvent([], ev("approval.requested", { approval: approval() }))!;
    expect(list).toHaveLength(1);
    list = applyApprovalEvent(list, ev("approval.requested", { approval: approval() }))!;
    expect(list).toHaveLength(1);
    list = applyApprovalEvent(list, ev("approval.decided", { approval: approval({ status: "approved" }) }))!;
    expect(list).toHaveLength(0);
  });
});

describe("observations & screenshots", () => {
  it("tracks the latest observation per task and step screenshots", () => {
    let m = applyObservationEvent({}, ev("task.observation", { url: "https://a.test", title: "A", screenshot_id: "sc1", active_app: null }));
    expect(m["task-1"]).toMatchObject({ url: "https://a.test", screenshot_id: "sc1" });
    m = applyObservationEvent(m, ev("task.step", { step: step({ screenshot_id: "sc2" }) }));
    expect(m["task-1"]).toMatchObject({ url: "https://a.test", screenshot_id: "sc2" });
  });
  it("computes before/after for the last action", () => {
    const steps = [
      step({ id: "o", index: 0, kind: "observe", screenshot_id: "before" }),
      step({ id: "a", index: 1, kind: "action", screenshot_id: null }),
      step({ id: "v", index: 2, kind: "verify", screenshot_id: "after" }),
    ];
    expect(beforeAfter(steps)).toMatchObject({ before: "before", after: "after" });
    expect(beforeAfter([])).toEqual({ action: null, before: null, after: null });
  });
});

describe("parseEvent / acceptSeq", () => {
  it("parses valid events and drops pong / garbage", () => {
    expect(parseEvent('{"type":"pong"}')).toBeNull();
    expect(parseEvent("not json")).toBeNull();
    expect(parseEvent('{"seq":3,"type":"task.status","task_id":"t","ts":"x","data":{"status":"running"}}')).toMatchObject({ seq: 3, type: "task.status" });
    expect(parseEvent('{"type":"hello"}')).toMatchObject({ seq: -1, data: {} });
  });
  it("drops duplicate sequence numbers and resets on hello", () => {
    const s = { lastSeq: -1 };
    expect(acceptSeq(s, ev("task.status", {}, "t", 5))).toBe(true);
    expect(acceptSeq(s, ev("task.status", {}, "t", 5))).toBe(false);
    expect(acceptSeq(s, ev("task.status", {}, "t", 4))).toBe(false);
    expect(acceptSeq(s, ev("hello", {}, null, 0))).toBe(true);
    expect(acceptSeq(s, ev("task.status", {}, "t", 1))).toBe(true);
  });
});
