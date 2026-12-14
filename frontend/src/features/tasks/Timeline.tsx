import { useEffect, useMemo, useRef, useState } from "react";
import {
  Camera,
  CheckCircle2,
  Eye,
  Flag,
  GitBranch,
  ListChecks,
  MousePointerClick,
  RefreshCw,
  StickyNote,
  XCircle,
  MinusCircle,
  type LucideIcon,
} from "lucide-react";
import type { Plan, Step, StepKind } from "../../types/api";
import { Badge, StatusPill, statusTone } from "../../components/Badge";
import { JsonView } from "../../components/JsonView";
import { RelativeTime } from "../../components/RelativeTime";
import { EmptyState } from "../../components/States";
import { formatDuration } from "../../lib/format";
import { arr } from "../../lib/safe";
import { cn } from "../../lib/cn";

const KIND_ICON: Record<StepKind, LucideIcon> = {
  plan: ListChecks,
  action: MousePointerClick,
  verify: CheckCircle2,
  replan: RefreshCw,
  delegate: GitBranch,
  finish: Flag,
  note: StickyNote,
  observe: Eye,
};

const NODE_TONE: Record<string, string> = {
  ok: "border-ok text-ok bg-ok-soft",
  info: "border-info text-info bg-info-soft",
  warn: "border-warn text-warn bg-warn-soft",
  danger: "border-danger text-danger bg-danger-soft",
  neutral: "border-line-strong text-muted bg-raised",
  orange: "border-orange text-orange bg-orange-soft",
  violet: "border-violet text-violet bg-violet-soft",
  accent: "border-accent text-accent bg-accent-soft",
};

function VerificationLine({ v }: { v: Step["verification"] }) {
  if (!v || typeof v !== "object") return null;
  const Icon = v.status === "passed" ? CheckCircle2 : v.status === "failed" ? XCircle : MinusCircle;
  const tone = v.status === "passed" ? "text-ok" : v.status === "failed" ? "text-danger" : "text-muted";
  return (
    <div className="flex items-start gap-1.5 text-xs">
      <Icon className={cn("mt-0.5 size-3.5 shrink-0", tone)} aria-hidden />
      <span>
        <span className={cn("font-medium", tone)}>Verification {v.status ?? "unknown"}</span>
        {v.detail && <span className="text-muted"> — {v.detail}</span>}
      </span>
    </div>
  );
}

export function TimelineStep({
  step,
  subtaskTitle,
  onShowScreenshot,
  defaultOpen,
}: {
  step: Step;
  subtaskTitle?: string;
  onShowScreenshot?: (id: string) => void;
  defaultOpen?: boolean;
}) {
  const [open, setOpen] = useState(!!defaultOpen);
  const kind = (step.kind ?? "note") as StepKind;
  const Icon = KIND_ICON[kind] ?? StickyNote;
  const tone = statusTone(step.status);
  const hasDetails = !!(step.args || step.output || step.error);

  return (
    <li className="relative pl-10" data-step-id={step.id}>
      <span
        className={cn(
          "absolute top-1.5 left-0 grid size-7 place-items-center rounded-full border",
          NODE_TONE[tone] ?? NODE_TONE.neutral,
          step.status === "running" && "pulse",
        )}
        aria-hidden
      >
        <Icon className="size-3.5" />
      </span>
      <div className="rounded-md border border-line bg-surface">
        <div className="flex flex-wrap items-center gap-x-2 gap-y-1 px-3 py-2">
          <span className="font-mono text-[11px] text-subtle">#{step.index ?? "?"}</span>
          <span className="text-xs font-medium capitalize text-fg">{kind}</span>
          {step.tool && <span className="font-mono text-xs text-accent">{step.tool}</span>}
          <StatusPill status={step.status} />
          {step.permission_decision && step.permission_decision !== "allow" && (
            <Badge tone={statusTone(step.permission_decision)} mono>
              {step.permission_decision.replace(/_/g, " ")}
            </Badge>
          )}
          {(step.attempt ?? 1) > 1 && (
            <Badge tone="orange" mono title="Retry attempt">
              attempt {step.attempt}
            </Badge>
          )}
          {subtaskTitle && (
            <span className="max-w-[220px] truncate text-[11px] text-subtle" title={subtaskTitle}>
              ↳ {subtaskTitle}
            </span>
          )}
          <span className="ml-auto flex items-center gap-3 text-[11px] text-subtle">
            {step.screenshot_id && onShowScreenshot && (
              <button
                type="button"
                onClick={() => onShowScreenshot(step.screenshot_id as string)}
                className="inline-flex items-center gap-1 hover:text-fg"
                aria-label={`Show screenshot for step ${step.index}`}
              >
                <Camera className="size-3.5" /> screenshot
              </button>
            )}
            <span className="font-mono">{formatDuration(step.duration_ms)}</span>
            <RelativeTime ts={step.created_at} />
          </span>
        </div>
        {(step.rationale || step.verification || step.error || hasDetails) && (
          <div className="space-y-2 border-t border-line px-3 py-2">
            {step.rationale && (
              <p className="text-xs leading-relaxed text-fg">
                <span className="mr-1.5 text-[11px] text-subtle">Rationale</span>
                {step.rationale}
              </p>
            )}
            <VerificationLine v={step.verification} />
            {step.error && (
              <div className="rounded border border-danger/30 bg-danger-soft px-2 py-1.5 text-xs text-danger">
                <span className="font-mono">{step.error.code ?? "error"}</span>
                {step.error.message ? `: ${step.error.message}` : ""}
              </div>
            )}
            {hasDetails && (
              <button
                type="button"
                className="text-[11px] text-muted hover:text-fg"
                aria-expanded={open}
                onClick={() => setOpen((o) => !o)}
              >
                {open ? "Hide" : "Show"} arguments & output
              </button>
            )}
            {open && (
              <div className="grid gap-2 xl:grid-cols-2">
                <JsonView value={step.args} label="Arguments" maxHeight={240} />
                <JsonView value={step.output} label="Output" maxHeight={240} />
                {step.error?.details && Object.keys(step.error.details).length > 0 && (
                  <JsonView value={step.error.details} label="Error details" maxHeight={200} />
                )}
              </div>
            )}
          </div>
        )}
      </div>
    </li>
  );
}

const ALL_KINDS: StepKind[] = ["plan", "action", "verify", "replan", "delegate", "finish", "observe", "note"];

export function Timeline({
  steps,
  plan,
  live,
  onShowScreenshot,
}: {
  steps: Step[];
  plan: Plan | null | undefined;
  live: boolean;
  onShowScreenshot?: (id: string) => void;
}) {
  const [hidden, setHidden] = useState<Set<StepKind>>(new Set());
  const [follow, setFollow] = useState(true);
  const endRef = useRef<HTMLDivElement>(null);
  const subtaskTitles = useMemo(() => {
    const m: Record<string, string> = {};
    arr(plan?.subtasks).forEach((s) => {
      if (s && typeof s.id === "string") m[s.id] = s.title;
    });
    return m;
  }, [plan]);

  const list = arr<Step>(steps);
  const visible = list.filter((s) => !hidden.has(s.kind));
  const counts = useMemo(() => {
    const c: Partial<Record<StepKind, number>> = {};
    list.forEach((s) => (c[s.kind] = (c[s.kind] ?? 0) + 1));
    return c;
  }, [list]);

  // Follow new steps as they stream in (not on first render, so opening a task keeps the header in view).
  const prevLen = useRef(list.length);
  useEffect(() => {
    const grew = list.length > prevLen.current;
    prevLen.current = list.length;
    if (grew && live && follow) endRef.current?.scrollIntoView?.({ block: "nearest", behavior: "smooth" });
  }, [list.length, live, follow]);

  if (list.length === 0) {
    return (
      <EmptyState
        title={live ? "Waiting for the first step" : "No steps recorded"}
        description={live ? "Steps appear here as the agent plans and acts." : "This task finished without recording any steps."}
      />
    );
  }

  return (
    <div>
      <div className="mb-3 flex flex-wrap items-center gap-1.5">
        {ALL_KINDS.filter((k) => counts[k]).map((k) => {
          const on = !hidden.has(k);
          return (
            <button
              key={k}
              type="button"
              aria-pressed={on}
              onClick={() =>
                setHidden((h) => {
                  const n = new Set(h);
                  if (n.has(k)) n.delete(k);
                  else n.add(k);
                  return n;
                })
              }
              className={cn(
                "inline-flex h-6 items-center gap-1 rounded-md border px-2 text-[11px] capitalize",
                on ? "border-line-strong text-fg" : "border-line text-subtle line-through",
              )}
            >
              {k} <span className="font-mono text-subtle">{counts[k]}</span>
            </button>
          );
        })}
        {live && (
          <label className="ml-auto inline-flex items-center gap-1.5 text-[11px] text-muted">
            <input type="checkbox" checked={follow} onChange={(e) => setFollow(e.target.checked)} className="accent-[var(--accent)]" />
            Follow live
          </label>
        )}
      </div>
      <ol className="relative space-y-2.5 before:absolute before:top-2 before:bottom-2 before:left-[13px] before:w-px before:bg-line" aria-label="Execution timeline">
        {visible.map((s, i) => (
          <TimelineStep
            key={s.id}
            step={s}
            subtaskTitle={s.subtask_id ? subtaskTitles[s.subtask_id] : undefined}
            onShowScreenshot={onShowScreenshot}
            defaultOpen={i === visible.length - 1 && s.status === "failed"}
          />
        ))}
      </ol>
      <div ref={endRef} />
    </div>
  );
}
