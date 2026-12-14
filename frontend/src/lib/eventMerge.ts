/**
 * Pure merge logic for WebSocket events. Kept free of React so it can be unit-tested.
 * Every function tolerates malformed events and returns the input unchanged when it
 * cannot apply the event.
 */
import type {
  Approval,
  ObservationData,
  ServerEvent,
  Step,
  Task,
  TaskDetail,
  TaskList,
  TaskStatus,
} from "../types/api";
import { arr, obj } from "./safe";

export function isServerEvent(v: unknown): v is ServerEvent {
  if (!v || typeof v !== "object") return false;
  const e = v as Record<string, unknown>;
  return typeof e.type === "string" && (e.data === undefined || typeof e.data === "object");
}

/** Parse a raw WebSocket message. Returns null for pong / invalid payloads. */
export function parseEvent(raw: unknown): ServerEvent | null {
  if (typeof raw !== "string") return null;
  let v: unknown;
  try {
    v = JSON.parse(raw);
  } catch {
    return null;
  }
  if (!isServerEvent(v)) return null;
  if (v.type === "pong") return null;
  return {
    seq: typeof v.seq === "number" ? v.seq : -1,
    type: v.type,
    task_id: typeof v.task_id === "string" ? v.task_id : null,
    ts: typeof v.ts === "string" ? v.ts : new Date().toISOString(),
    data: obj(v.data),
  } as ServerEvent;
}

/**
 * Sequence tracking: drop duplicate/old events (e.g. replay after reconnect),
 * but reset when the server says hello (it may have restarted and reset `seq`).
 */
export interface SeqState {
  lastSeq: number;
}
export function acceptSeq(state: SeqState, ev: ServerEvent): boolean {
  if (ev.type === "hello") {
    state.lastSeq = typeof ev.seq === "number" && ev.seq >= 0 ? ev.seq : -1;
    return true;
  }
  if (typeof ev.seq !== "number" || ev.seq < 0) return true; // no seq info: accept
  if (ev.seq <= state.lastSeq) return false;
  state.lastSeq = ev.seq;
  return true;
}

function stepOrder(a: Step, b: Step): number {
  const ai = typeof a.index === "number" ? a.index : Number.MAX_SAFE_INTEGER;
  const bi = typeof b.index === "number" ? b.index : Number.MAX_SAFE_INTEGER;
  if (ai !== bi) return ai - bi;
  return String(a.created_at ?? "").localeCompare(String(b.created_at ?? ""));
}

/** Merge a step into a list by id (update in place, otherwise insert), keeping index order. */
export function mergeStep(steps: Step[] | null | undefined, step: Step | null | undefined): Step[] {
  const list = arr<Step>(steps);
  if (!step || typeof step !== "object" || typeof step.id !== "string") return list;
  const i = list.findIndex((s) => s.id === step.id);
  if (i >= 0) {
    const next = list.slice();
    next[i] = { ...list[i], ...step } as Step;
    return next;
  }
  return [...list, step].sort(stepOrder);
}

function patchTask<T extends Task>(task: T, ev: ServerEvent): T {
  const d = obj(ev.data);
  switch (ev.type) {
    case "task.status": {
      if (typeof d.status !== "string") return task;
      const next: T = { ...task, status: d.status as TaskStatus, updated_at: ev.ts ?? task.updated_at };
      if ("error" in d) next.error = (d.error as Task["error"]) ?? null;
      return next;
    }
    case "task.plan":
      return d.plan && typeof d.plan === "object" ? { ...task, plan: d.plan as Task["plan"] } : task;
    case "task.result":
      return d.result && typeof d.result === "object" ? { ...task, result: d.result as Task["result"] } : task;
    default:
      return task;
  }
}

/** Apply an event to a task detail (the Task Inspector cache entry). */
export function applyTaskEvent(detail: TaskDetail | undefined, ev: ServerEvent): TaskDetail | undefined {
  if (!detail || !ev.task_id) return detail;

  if (ev.task_id !== detail.id) {
    // Child task (delegation) updates: patch the child summary in place.
    const children = arr<Task>(detail.children);
    const ci = children.findIndex((c) => c.id === ev.task_id);
    if (ci < 0) {
      if (ev.type === "task.created") {
        const t = obj(ev.data).task as Task | undefined;
        if (t && t.parent_id === detail.id) return { ...detail, children: [...children, t] };
      }
      return detail;
    }
    const nextChildren = children.slice();
    nextChildren[ci] = patchTask(children[ci] as Task, ev);
    return { ...detail, children: nextChildren };
  }

  if (ev.type === "task.step") {
    const step = obj(ev.data).step as Step | undefined;
    if (!step || typeof step.id !== "string") return detail;
    const steps = mergeStep(detail.steps, step);
    return { ...detail, steps, step_count: Math.max(detail.step_count ?? 0, steps.length) };
  }
  return patchTask(detail, ev);
}

/** Apply status/result/plan events to a cached task list page. */
export function applyTaskListEvent(list: TaskList | undefined, ev: ServerEvent): TaskList | undefined {
  if (!list || !ev.task_id) return list;
  const items = arr<Task>(list.items);
  const i = items.findIndex((t) => t.id === ev.task_id);
  if (i < 0) return list;
  const patched = patchTask(items[i] as Task, ev);
  if (patched === items[i]) return list;
  const next = items.slice();
  next[i] = patched;
  return { ...list, items: next };
}

/** Maintain the pending-approvals list: add/replace pending ones, drop decided ones. */
export function applyApprovalEvent(list: Approval[] | undefined, ev: ServerEvent): Approval[] | undefined {
  if (ev.type !== "approval.requested" && ev.type !== "approval.decided") return list;
  const approval = obj(ev.data).approval as Approval | undefined;
  if (!approval || typeof approval.id !== "string") return list;
  const current = arr<Approval>(list);
  const without = current.filter((a) => a.id !== approval.id);
  const status = approval.status ?? (ev.type === "approval.requested" ? "pending" : "approved");
  if (status === "pending") return [...without, { ...approval, status }];
  return without;
}

export interface Observation extends ObservationData {
  ts: string;
}

/** Latest observation per task. */
export function applyObservationEvent(
  map: Record<string, Observation>,
  ev: ServerEvent,
): Record<string, Observation> {
  if (!ev.task_id) return map;
  if (ev.type === "task.observation") {
    const d = obj(ev.data);
    const prev = map[ev.task_id];
    return {
      ...map,
      [ev.task_id]: {
        url: typeof d.url === "string" ? d.url : (prev?.url ?? null),
        title: typeof d.title === "string" ? d.title : (prev?.title ?? null),
        screenshot_id: typeof d.screenshot_id === "string" ? d.screenshot_id : (prev?.screenshot_id ?? null),
        active_app: typeof d.active_app === "string" ? d.active_app : (prev?.active_app ?? null),
        ts: ev.ts,
      },
    };
  }
  if (ev.type === "task.step") {
    const step = obj(obj(ev.data).step);
    if (typeof step.screenshot_id === "string") {
      const prev = map[ev.task_id];
      return {
        ...map,
        [ev.task_id]: {
          url: prev?.url ?? null,
          title: prev?.title ?? null,
          active_app: prev?.active_app ?? null,
          screenshot_id: step.screenshot_id,
          ts: ev.ts,
        },
      };
    }
  }
  return map;
}

/** Screenshots in step order, for before/after comparison. */
export function screenshotSteps(steps: Step[] | null | undefined): Step[] {
  return arr<Step>(steps)
    .filter((s) => typeof s.screenshot_id === "string" && s.screenshot_id)
    .sort(stepOrder);
}

/**
 * Before/after for the most recent action: "after" is the screenshot attached to
 * (or following) the last action step; "before" is the latest screenshot captured
 * before that action.
 */
export function beforeAfter(steps: Step[] | null | undefined): {
  action: Step | null;
  before: string | null;
  after: string | null;
} {
  const sorted = arr<Step>(steps).slice().sort(stepOrder);
  let ai = -1;
  for (let i = sorted.length - 1; i >= 0; i--) {
    if (sorted[i]?.kind === "action") {
      ai = i;
      break;
    }
  }
  if (ai < 0) return { action: null, before: null, after: null };
  const action = sorted[ai] as Step;
  let before: string | null = null;
  for (let i = ai - 1; i >= 0; i--) {
    const sid = sorted[i]?.screenshot_id;
    if (sid) {
      before = sid;
      break;
    }
  }
  let after: string | null = action.screenshot_id ?? null;
  if (!after) {
    for (let i = ai + 1; i < sorted.length; i++) {
      const sid = sorted[i]?.screenshot_id;
      if (sid) {
        after = sid;
        break;
      }
    }
  }
  return { action, before, after };
}
