import { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { useQueryClient, type QueryClient } from "@tanstack/react-query";
import { useEventStream, type EventStreamState } from "../../hooks/useEventStream";
import { qk } from "../../hooks/useApi";
import { wsUrl } from "../../services/api";
import { subscribeSettings, getApiToken } from "../../services/settings";
import {
  acceptSeq,
  applyApprovalEvent,
  applyObservationEvent,
  applyTaskEvent,
  applyTaskListEvent,
  type Observation,
  type SeqState,
} from "../../lib/eventMerge";
import { obj } from "../../lib/safe";
import type { Approval, Killswitch, SafetyStatus, ServerEvent, SystemStatus, TaskDetail, TaskList } from "../../types/api";

export interface EventContextValue {
  stream: EventStreamState;
  observations: Record<string, Observation>;
  /** Most recent events, newest first (bounded). */
  recent: ServerEvent[];
  /** Approvals that arrived over the socket and have not been dismissed from the toast stack. */
  incomingApprovals: Approval[];
  dismissApproval: (id: string) => void;
  serverVersion: string | null;
}

const EMPTY_STREAM: EventStreamState = { state: "closed", attempts: 0, lastMessageAt: null, nextRetryAt: null };

const EventContext = createContext<EventContextValue>({
  stream: EMPTY_STREAM,
  observations: {},
  recent: [],
  incomingApprovals: [],
  dismissApproval: () => {},
  serverVersion: null,
});

export const useEvents = () => useContext(EventContext);

const RECENT_LIMIT = 100;

/** Route one server event into the react-query cache. Exported for tests. */
export function routeEventToCache(qc: QueryClient, ev: ServerEvent): void {
  const d = obj(ev.data);
  switch (ev.type) {
    case "task.created":
      void qc.invalidateQueries({ queryKey: qk.tasksAll });
      void qc.invalidateQueries({ queryKey: qk.system });
      if (ev.task_id) {
        // A child task may belong to a task that is open in the inspector.
        qc.getQueriesData<TaskDetail>({ queryKey: ["task"] }).forEach(([key, data]) => {
          const next = applyTaskEvent(data, ev);
          if (next !== data) qc.setQueryData(key, next);
        });
      }
      break;
    case "task.status":
    case "task.plan":
    case "task.result":
    case "task.step": {
      qc.getQueriesData<TaskDetail>({ queryKey: ["task"] }).forEach(([key, data]) => {
        const next = applyTaskEvent(data, ev);
        if (next !== data) qc.setQueryData(key, next);
      });
      if (ev.type !== "task.step") {
        qc.getQueriesData<TaskList>({ queryKey: qk.tasksAll }).forEach(([key, data]) => {
          const next = applyTaskListEvent(data, ev);
          if (next !== data) qc.setQueryData(key, next);
        });
      }
      if (ev.type === "task.status") {
        void qc.invalidateQueries({ queryKey: qk.system });
        void qc.invalidateQueries({ queryKey: qk.tasksAll });
      }
      if (ev.type === "task.step") void qc.invalidateQueries({ queryKey: ["toolExecutions"] });
      break;
    }
    case "approval.requested":
    case "approval.decided":
      qc.setQueryData<Approval[]>(qk.approvals("pending"), (list) => applyApprovalEvent(list ?? [], ev));
      void qc.invalidateQueries({ queryKey: ["approvals"], predicate: (q) => q.queryKey[1] !== "pending" });
      break;
    case "safety.killswitch": {
      const ks = d.killswitch as Killswitch | undefined;
      if (ks && typeof ks === "object") {
        qc.setQueryData<SystemStatus>(qk.system, (s) => (s ? { ...s, killswitch: ks } : s));
        qc.setQueryData<SafetyStatus>(qk.safety, (s) => (s ? { ...s, killswitch: ks } : s));
      }
      void qc.invalidateQueries({ queryKey: qk.system });
      break;
    }
    case "llm.call":
      void qc.invalidateQueries({ queryKey: ["usage"] });
      break;
    case "memory.updated":
      void qc.invalidateQueries({ queryKey: ["memory"] });
      void qc.invalidateQueries({ queryKey: ["memorySearch"] });
      break;
    default:
      break;
  }
}

export function EventProvider({
  children,
  WebSocketImpl,
  enabled = true,
}: {
  children: ReactNode;
  WebSocketImpl?: typeof WebSocket;
  enabled?: boolean;
}) {
  const qc = useQueryClient();
  const seq = useRef<SeqState>({ lastSeq: -1 });
  const [observations, setObservations] = useState<Record<string, Observation>>({});
  const [recent, setRecent] = useState<ServerEvent[]>([]);
  const [incomingApprovals, setIncoming] = useState<Approval[]>([]);
  const [serverVersion, setServerVersion] = useState<string | null>(null);
  const [token, setToken] = useState(getApiToken);

  useEffect(() => subscribeSettings((s) => setToken(s.apiToken.trim())), []);

  const onEvent = useCallback(
    (ev: ServerEvent) => {
      if (!acceptSeq(seq.current, ev)) return;
      if (ev.type === "hello") {
        const v = obj(ev.data).version;
        setServerVersion(typeof v === "string" ? v : null);
        // We may have missed events while disconnected: resync everything visible.
        void qc.invalidateQueries();
        return;
      }
      setRecent((r) => [ev, ...r].slice(0, RECENT_LIMIT));
      if (ev.type === "task.observation" || ev.type === "task.step") {
        setObservations((m) => applyObservationEvent(m, ev));
      }
      if (ev.type === "approval.requested") {
        const a = obj(ev.data).approval as Approval | undefined;
        if (a && typeof a.id === "string") setIncoming((list) => [...list.filter((x) => x.id !== a.id), a]);
      }
      if (ev.type === "approval.decided") {
        const a = obj(ev.data).approval as Approval | undefined;
        if (a && typeof a.id === "string") setIncoming((list) => list.filter((x) => x.id !== a.id));
      }
      routeEventToCache(qc, ev);
    },
    [qc],
  );

  const stream = useEventStream({ url: () => wsUrl(), onEvent, enabled, WebSocketImpl, reconnectKey: token });

  const dismissApproval = useCallback((id: string) => setIncoming((l) => l.filter((a) => a.id !== id)), []);

  const value = useMemo<EventContextValue>(
    () => ({ stream, observations, recent, incomingApprovals, dismissApproval, serverVersion }),
    [stream, observations, recent, incomingApprovals, dismissApproval, serverVersion],
  );
  return <EventContext.Provider value={value}>{children}</EventContext.Provider>;
}
