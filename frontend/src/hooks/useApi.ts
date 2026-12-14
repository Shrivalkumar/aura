import { QueryClient, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { api, isApiError } from "../services/api";
import type { CreateTaskBody, JsonObject, MemoryIn, MemoryKind, TaskDetail } from "../types/api";
import { TERMINAL_TASK_STATUSES } from "../types/api";

export const qk = {
  health: ["health"] as const,
  system: ["system"] as const,
  tasks: (p: { status?: string; limit?: number; offset?: number } = {}) => ["tasks", p] as const,
  tasksAll: ["tasks"] as const,
  task: (id: string) => ["task", id] as const,
  approvals: (status = "pending") => ["approvals", status] as const,
  safety: ["safety"] as const,
  audit: (p: { task_id?: string; limit?: number } = {}) => ["audit", p] as const,
  tools: ["tools"] as const,
  toolExecutions: (p: { limit?: number; tool?: string } = {}) => ["toolExecutions", p] as const,
  providers: ["providers"] as const,
  usage: (limit = 50) => ["usage", limit] as const,
  routing: ["routing"] as const,
  memory: (p: { kind?: MemoryKind; include_superseded?: boolean } = {}) => ["memory", p] as const,
  memorySearch: (p: { q: string; kind?: MemoryKind }) => ["memorySearch", p] as const,
  skills: ["skills"] as const,
};

export function createQueryClient(): QueryClient {
  return new QueryClient({
    defaultOptions: {
      queries: {
        staleTime: 5_000,
        refetchOnWindowFocus: false,
        retry: (count, err) => {
          if (isApiError(err) && err.status >= 400 && err.status < 500) return false;
          return count < 1;
        },
        retryDelay: 800,
      },
      mutations: { retry: false },
    },
  });
}

// ------------------------------------------------------------ queries

export const useHealth = () => useQuery({ queryKey: qk.health, queryFn: api.health, refetchInterval: 30_000 });
export const useSystemStatus = () =>
  useQuery({ queryKey: qk.system, queryFn: api.systemStatus, refetchInterval: 15_000 });

export const useTasks = (p: { status?: string; limit?: number; offset?: number } = {}, live = false) =>
  useQuery({ queryKey: qk.tasks(p), queryFn: () => api.listTasks(p), refetchInterval: live ? 5_000 : 30_000 });

/** Task detail. Falls back to polling while the task is active and the event stream is down. */
export const useTask = (id: string | undefined, streamOpen: boolean) =>
  useQuery({
    queryKey: qk.task(id ?? ""),
    queryFn: () => api.getTask(id as string),
    enabled: !!id,
    refetchInterval: (q) => {
      const d = q.state.data as TaskDetail | undefined;
      if (!d) return false;
      if (TERMINAL_TASK_STATUSES.includes(d.status)) return false;
      return streamOpen ? 30_000 : 3_000;
    },
  });

export const usePendingApprovals = () =>
  useQuery({ queryKey: qk.approvals("pending"), queryFn: () => api.listApprovals("pending"), refetchInterval: 15_000 });
export const useApprovals = (status: string) =>
  useQuery({ queryKey: qk.approvals(status), queryFn: () => api.listApprovals(status || undefined) });

export const useSafety = () => useQuery({ queryKey: qk.safety, queryFn: api.safetyStatus });
export const useAudit = (p: { task_id?: string; limit?: number }) =>
  useQuery({ queryKey: qk.audit(p), queryFn: () => api.audit(p), refetchInterval: 20_000 });

export const useTools = () => useQuery({ queryKey: qk.tools, queryFn: api.listTools });
export const useToolExecutions = (p: { limit?: number; tool?: string }) =>
  useQuery({ queryKey: qk.toolExecutions(p), queryFn: () => api.toolExecutions(p), refetchInterval: 20_000 });

export const useProviders = () => useQuery({ queryKey: qk.providers, queryFn: api.providers });
export const useUsage = (limit = 50) =>
  useQuery({ queryKey: qk.usage(limit), queryFn: () => api.usage(limit), refetchInterval: 30_000 });
export const useRouting = () => useQuery({ queryKey: qk.routing, queryFn: api.routing });

export const useMemoryList = (p: { kind?: MemoryKind; include_superseded?: boolean }) =>
  useQuery({ queryKey: qk.memory(p), queryFn: () => api.listMemory(p) });
export const useMemorySearch = (p: { q: string; kind?: MemoryKind }) =>
  useQuery({ queryKey: qk.memorySearch(p), queryFn: () => api.searchMemory(p), enabled: p.q.trim().length > 0 });

export const useSkills = () => useQuery({ queryKey: qk.skills, queryFn: api.listSkills });

// ------------------------------------------------------------ mutations

export function useCreateTask() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (body: CreateTaskBody) => api.createTask(body),
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: qk.tasksAll });
      void qc.invalidateQueries({ queryKey: qk.system });
    },
  });
}

export function useTaskControl() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: ({ id, action }: { id: string; action: "pause" | "resume" | "cancel" }) =>
      action === "pause" ? api.pauseTask(id) : action === "resume" ? api.resumeTask(id) : api.cancelTask(id),
    onSuccess: (task, { id }) => {
      if (task && typeof task === "object") {
        qc.setQueryData<TaskDetail>(qk.task(id), (d) => (d ? { ...d, ...task, steps: d.steps, checkpoints: d.checkpoints, children: d.children } : d));
      }
      void qc.invalidateQueries({ queryKey: qk.task(id) });
      void qc.invalidateQueries({ queryKey: qk.tasksAll });
      void qc.invalidateQueries({ queryKey: qk.system });
    },
  });
}

export function useDeleteTask() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (id: string) => api.deleteTask(id),
    onSuccess: () => void qc.invalidateQueries({ queryKey: qk.tasksAll }),
  });
}

export function useDecideApproval() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: ({ id, approved, note }: { id: string; approved: boolean; note?: string }) =>
      api.decideApproval(id, approved, note),
    onSuccess: (_a, { id }) => {
      qc.setQueryData(qk.approvals("pending"), (list: unknown) =>
        Array.isArray(list) ? list.filter((a: { id?: string }) => a?.id !== id) : list,
      );
      void qc.invalidateQueries({ queryKey: ["approvals"] });
    },
  });
}

export function useEmergencyStop() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (reason?: string) => api.emergencyStop(reason),
    onSettled: () => {
      void qc.invalidateQueries({ queryKey: qk.system });
      void qc.invalidateQueries({ queryKey: qk.safety });
      void qc.invalidateQueries({ queryKey: qk.tasksAll });
    },
  });
}

export function useRelease() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: () => api.release(),
    onSettled: () => {
      void qc.invalidateQueries({ queryKey: qk.system });
      void qc.invalidateQueries({ queryKey: qk.safety });
    },
  });
}

export function useProviderHealth() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (name: string) => api.providerHealth(name),
    onSuccess: (p) => {
      if (p && typeof p === "object" && typeof p.name === "string") {
        qc.setQueryData(qk.providers, (list: unknown) =>
          Array.isArray(list) ? list.map((x: { name?: string }) => (x?.name === p.name ? p : x)) : list,
        );
      }
      void qc.invalidateQueries({ queryKey: qk.system });
    },
  });
}

export function useTestPrompt() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (b: { prompt: string; purpose?: string }) => api.testPrompt(b),
    onSettled: () => void qc.invalidateQueries({ queryKey: ["usage"] }),
  });
}

export function useAddMemory() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (b: MemoryIn) => api.addMemory(b),
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: ["memory"] });
      void qc.invalidateQueries({ queryKey: ["memorySearch"] });
    },
  });
}

export function useDeleteMemory() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (id: string) => api.deleteMemory(id),
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: ["memory"] });
      void qc.invalidateQueries({ queryKey: ["memorySearch"] });
    },
  });
}

export function useSkillActions() {
  const qc = useQueryClient();
  const invalidate = () => void qc.invalidateQueries({ queryKey: qk.skills });
  return {
    propose: useMutation({
      mutationFn: ({ task_id, name }: { task_id: string; name?: string }) => api.proposeSkill(task_id, name),
      onSuccess: invalidate,
    }),
    validate: useMutation({
      mutationFn: ({ id, inputs }: { id: string; inputs?: JsonObject }) => api.validateSkill(id, inputs),
      onSuccess: invalidate,
    }),
    run: useMutation({
      mutationFn: ({ id, inputs }: { id: string; inputs: JsonObject }) => api.runSkill(id, inputs),
      onSuccess: () => {
        invalidate();
        void qc.invalidateQueries({ queryKey: qk.tasksAll });
      },
    }),
    remove: useMutation({ mutationFn: (id: string) => api.deleteSkill(id), onSuccess: invalidate }),
  };
}
