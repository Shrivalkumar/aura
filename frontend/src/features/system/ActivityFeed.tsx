import { Link } from "react-router";
import { Card, CardHeader } from "../../components/Card";
import { EmptyState } from "../../components/States";
import { RelativeTime } from "../../components/RelativeTime";
import { useEvents } from "../events/EventProvider";
import { obj, shortId, str } from "../../lib/safe";
import type { ServerEvent } from "../../types/api";
import { cn } from "../../lib/cn";

function describe(ev: ServerEvent): { text: string; tone: string } {
  const d = obj(ev.data);
  switch (ev.type) {
    case "task.status":
      return { text: `status → ${str(d.status, "?")}`, tone: d.status === "failed" ? "text-danger" : d.status === "completed" ? "text-ok" : "text-fg" };
    case "task.step": {
      const s = obj(d.step);
      return { text: `${str(s.kind, "step")} ${str(s.tool)} · ${str(s.status)}`.trim(), tone: s.status === "failed" ? "text-danger" : "text-fg" };
    }
    case "task.plan":
      return { text: "plan updated", tone: "text-fg" };
    case "task.result":
      return { text: obj(d.result).success ? "result: success" : "result: not achieved", tone: obj(d.result).success ? "text-ok" : "text-danger" };
    case "task.observation":
      return { text: `observed ${str(d.url) || str(d.active_app) || "screen"}`, tone: "text-muted" };
    case "approval.requested":
      return { text: `approval requested: ${str(obj(d.approval).tool)}`, tone: "text-warn" };
    case "approval.decided":
      return { text: `approval ${str(obj(d.approval).status)}: ${str(obj(d.approval).tool)}`, tone: "text-fg" };
    case "safety.killswitch":
      return { text: obj(d.killswitch).engaged ? "emergency stop engaged" : "emergency stop released", tone: obj(d.killswitch).engaged ? "text-danger" : "text-ok" };
    case "llm.call":
      return {
        text: `${str(d.provider)}/${str(d.model)} ${str(d.purpose)}${d.success === false ? ` failed (${str(d.error_code, "error")})` : ""}`,
        tone: d.success === false ? "text-danger" : "text-muted",
      };
    case "memory.updated":
      return { text: `memory ${str(d.action)} (${str(d.kind)})`, tone: "text-muted" };
    default:
      return { text: ev.type, tone: "text-muted" };
  }
}

export function ActivityFeed({ limit = 30 }: { limit?: number }) {
  const { recent, stream } = useEvents();
  const items = recent.filter((e) => e.type !== "task.observation").slice(0, limit);
  return (
    <Card>
      <CardHeader title="Live events" description={stream.state === "open" ? "Streaming from /api/ws" : "Event stream not connected"} />
      {items.length === 0 ? (
        <EmptyState
          title={stream.state === "open" ? "No events yet" : "Not connected"}
          description={stream.state === "open" ? "Events appear here as tasks run." : "Reconnecting automatically. Pages still refresh by polling."}
        />
      ) : (
        <ul className="max-h-[360px] divide-y divide-line overflow-y-auto" aria-live="polite">
          {items.map((ev, i) => {
            const { text, tone } = describe(ev);
            return (
              <li key={`${ev.seq}-${i}`} className="flex items-center gap-2 px-4 py-1.5 text-[11.5px]">
                <span className="w-[92px] shrink-0 font-mono text-[10px] text-subtle">{ev.type}</span>
                <span className={cn("min-w-0 flex-1 truncate", tone)}>{text}</span>
                {ev.task_id && (
                  <Link to={`/tasks/${ev.task_id}`} className="font-mono text-[10px] text-accent hover:underline">
                    {shortId(ev.task_id, 6)}
                  </Link>
                )}
                <span className="w-[56px] shrink-0 text-right text-[10px] text-subtle">
                  <RelativeTime ts={ev.ts} />
                </span>
              </li>
            );
          })}
        </ul>
      )}
    </Card>
  );
}
