import type { Approval, Step, SystemStatus, Task, TaskDetail } from "../types/api";

export const NOW = "2026-12-14T12:00:00Z";

export function task(p: Partial<Task> = {}): Task {
  return {
    id: "task-1",
    objective: "Open example.com",
    status: "running",
    parent_id: null,
    agent_role: "operator",
    options: { environment: "browser" },
    plan: null,
    result: null,
    error: null,
    step_count: 0,
    replan_count: 0,
    created_at: NOW,
    updated_at: NOW,
    started_at: NOW,
    finished_at: null,
    ...p,
  };
}

export function detail(p: Partial<TaskDetail> = {}): TaskDetail {
  return { ...task(), steps: [], checkpoints: [], children: [], ...p };
}

export function step(p: Partial<Step> = {}): Step {
  return {
    id: "s1",
    task_id: "task-1",
    index: 0,
    subtask_id: null,
    kind: "action",
    tool: "browser.click",
    args: { selector: "#go" },
    rationale: "Click the go button",
    status: "running",
    permission_decision: "allow",
    output: null,
    error: null,
    verification: null,
    attempt: 1,
    duration_ms: null,
    screenshot_id: null,
    created_at: NOW,
    ...p,
  };
}

export function approval(p: Partial<Approval> = {}): Approval {
  return {
    id: "ap-1",
    task_id: "task-1",
    step_id: "s1",
    tool: "fs.write_file",
    args: { path: "notes.md" },
    permissions: ["WRITE"],
    reason: "Writes a file in the workspace",
    status: "pending",
    decided_by: null,
    decision_note: null,
    created_at: NOW,
    decided_at: null,
    ...p,
  };
}

export function system(p: Partial<SystemStatus> = {}): SystemStatus {
  return {
    version: "0.1.0",
    killswitch: { engaged: false, reason: null, since: null },
    providers: [],
    tools: { count: 0, categories: {} },
    computer: { browser: { available: true, detail: "" }, desktop: { available: false, detail: "not supported" } },
    memory: { backend: "lexical", embeddings: false, detail: "" },
    sandboxed: true,
    workspace_dirs: [],
    running_tasks: 0,
    ...p,
  };
}
