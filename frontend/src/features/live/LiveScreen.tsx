import { useMemo, useState } from "react";
import { AppWindow, Globe, ImageOff, LoaderCircle, MousePointerClick, Pin, X } from "lucide-react";
import type { Step, TaskDetail } from "../../types/api";
import { TERMINAL_TASK_STATUSES } from "../../types/api";
import { useEvents } from "../events/EventProvider";
import { useScreenshot } from "../../hooks/useScreenshot";
import { beforeAfter, screenshotSteps } from "../../lib/eventMerge";
import { errorMessage } from "../../services/api";
import { arr } from "../../lib/safe";
import { cn } from "../../lib/cn";
import { RelativeTime } from "../../components/RelativeTime";
import { StatusPill } from "../../components/Badge";

type Mode = "live" | "before" | "after";

function argSummary(args: Step["args"]): string {
  if (!args || typeof args !== "object") return "";
  const parts: string[] = [];
  for (const [k, v] of Object.entries(args)) {
    if (parts.length >= 3) break;
    const s = typeof v === "string" ? v : JSON.stringify(v);
    parts.push(`${k}=${s && s.length > 48 ? `${s.slice(0, 48)}…` : s}`);
  }
  return parts.join("  ");
}

export function LiveScreen({
  task,
  pinnedId,
  onClearPin,
  compact,
}: {
  task: TaskDetail;
  pinnedId?: string | null;
  onClearPin?: () => void;
  compact?: boolean;
}) {
  const { observations } = useEvents();
  const [mode, setMode] = useState<Mode>("live");
  const obs = observations[task.id];
  const steps = arr<Step>(task.steps);

  const shots = useMemo(() => screenshotSteps(steps), [steps]);
  const ba = useMemo(() => beforeAfter(steps), [steps]);
  const latestId = obs?.screenshot_id ?? shots[shots.length - 1]?.screenshot_id ?? null;

  const shownId = pinnedId ?? (mode === "before" ? ba.before : mode === "after" ? ba.after : latestId);
  const shot = useScreenshot(shownId);

  const active = !TERMINAL_TASK_STATUSES.includes(task.status);
  const current: Step | undefined =
    steps.find((s) => s.status === "running" || s.status === "awaiting_approval") ??
    (mode === "live" ? [...steps].reverse().find((s) => s.kind === "action") : (ba.action ?? undefined));

  const env = task.options?.environment ?? "browser";
  const location = obs?.url ?? null;
  const app = obs?.active_app ?? null;

  return (
    <div className="overflow-hidden rounded-lg border border-line bg-surface">
      {/* Location bar */}
      <div className="flex items-center gap-2 border-b border-line bg-raised/50 px-3 py-1.5">
        {env === "desktop" ? <AppWindow className="size-3.5 text-muted" aria-hidden /> : <Globe className="size-3.5 text-muted" aria-hidden />}
        <span className="min-w-0 flex-1 truncate font-mono text-[11px] text-fg" title={location ?? undefined}>
          {location ?? app ?? <span className="text-subtle">{active ? "waiting for observation…" : "no location recorded"}</span>}
        </span>
        {app && location && <span className="truncate font-mono text-[11px] text-muted">{app}</span>}
        {obs?.ts && (
          <span className="text-[10px] text-subtle">
            <RelativeTime ts={obs.ts} />
          </span>
        )}
      </div>

      {/* Mode switch */}
      {!compact || ba.action ? (
        <div className="flex items-center gap-2 border-b border-line px-3 py-1.5">
          <div role="radiogroup" aria-label="Screenshot view" className="flex rounded-md border border-line bg-sunken p-0.5">
            {(["live", "before", "after"] as Mode[]).map((m) => {
              const disabled = m !== "live" && !(m === "before" ? ba.before : ba.after);
              return (
                <button
                  key={m}
                  type="button"
                  role="radio"
                  aria-checked={!pinnedId && mode === m}
                  disabled={disabled}
                  onClick={() => {
                    onClearPin?.();
                    setMode(m);
                  }}
                  className={cn(
                    "h-5 rounded px-2 text-[11px] disabled:opacity-40",
                    !pinnedId && mode === m ? "bg-raised text-fg" : "text-muted hover:text-fg",
                  )}
                >
                  {m === "live" ? "Latest" : m === "before" ? "Before last action" : "After last action"}
                </button>
              );
            })}
          </div>
          {pinnedId && (
            <span className="inline-flex items-center gap-1 rounded border border-accent/40 bg-accent-soft px-1.5 text-[11px] text-accent">
              <Pin className="size-3" aria-hidden /> pinned from timeline
              <button type="button" aria-label="Unpin screenshot" onClick={onClearPin} className="hover:text-fg">
                <X className="size-3" />
              </button>
            </span>
          )}
          <span className="ml-auto">
            <StatusPill status={task.status} />
          </span>
        </div>
      ) : null}

      {/* Screen */}
      <div className={cn("relative grid place-items-center bg-sunken", compact ? "aspect-[16/10]" : "aspect-video")}>
        {env === "none" ? (
          <p className="px-6 text-center text-xs text-muted">This task runs without a computer environment, so there is nothing to show.</p>
        ) : shot.url ? (
          <img src={shot.url} alt={`Screenshot of ${location ?? "the agent's screen"}`} className="h-full w-full object-contain" />
        ) : shot.loading ? (
          <LoaderCircle className="size-5 animate-spin text-subtle" aria-label="Loading screenshot" />
        ) : shot.error ? (
          <div className="px-6 text-center text-xs text-muted">
            <ImageOff className="mx-auto mb-2 size-5 text-subtle" aria-hidden />
            Screenshot unavailable: {errorMessage(shot.error)}
          </div>
        ) : (
          <div className="px-6 text-center text-xs text-muted">
            <ImageOff className="mx-auto mb-2 size-5 text-subtle" aria-hidden />
            {active ? "No screenshot yet. It appears after the agent's first observation." : "No screenshots were captured for this task."}
          </div>
        )}

        {current && current.tool && env !== "none" && (
          <div className="absolute inset-x-2 bottom-2 rounded-md border border-line-strong bg-surface/90 px-2.5 py-1.5 backdrop-blur">
            <div className="flex items-center gap-2">
              <MousePointerClick className={cn("size-3.5 shrink-0", current.status === "running" ? "pulse text-info" : "text-muted")} aria-hidden />
              <span className="font-mono text-[11px] text-accent">{current.tool}</span>
              <span className="min-w-0 flex-1 truncate font-mono text-[11px] text-muted">{argSummary(current.args)}</span>
              <StatusPill status={current.status} />
            </div>
            {!compact && current.rationale && <p className="mt-1 truncate text-[11px] text-muted">{current.rationale}</p>}
          </div>
        )}
      </div>
    </div>
  );
}
