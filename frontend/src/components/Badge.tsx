import type { ReactNode } from "react";
import { cn } from "../lib/cn";

export type Tone = "ok" | "warn" | "danger" | "info" | "neutral" | "accent" | "violet" | "orange";

const tones: Record<Tone, string> = {
  ok: "bg-ok-soft text-ok border-ok/30",
  warn: "bg-warn-soft text-warn border-warn/30",
  danger: "bg-danger-soft text-danger border-danger/30",
  info: "bg-info-soft text-info border-info/30",
  neutral: "bg-neutral-soft text-muted border-line",
  accent: "bg-accent-soft text-accent border-accent/30",
  violet: "bg-violet-soft text-violet border-violet/30",
  orange: "bg-orange-soft text-orange border-orange/30",
};
const dots: Record<Tone, string> = {
  ok: "bg-ok",
  warn: "bg-warn",
  danger: "bg-danger",
  info: "bg-info",
  neutral: "bg-subtle",
  accent: "bg-accent",
  violet: "bg-violet",
  orange: "bg-orange",
};

export function Badge({
  tone = "neutral",
  children,
  className,
  mono,
  title,
}: {
  tone?: Tone;
  children: ReactNode;
  className?: string;
  mono?: boolean;
  title?: string;
}) {
  return (
    <span
      title={title}
      className={cn(
        "inline-flex h-5 items-center gap-1 rounded border px-1.5 text-[11px] font-medium leading-none whitespace-nowrap",
        mono && "font-mono",
        tones[tone],
        className,
      )}
    >
      {children}
    </span>
  );
}

export function Dot({ tone, pulse, className }: { tone: Tone; pulse?: boolean; className?: string }) {
  return <span aria-hidden className={cn("inline-block size-1.5 shrink-0 rounded-full", dots[tone], pulse && "pulse", className)} />;
}

/** Map any task/step/subtask/approval/skill status string to a meaningful tone. */
export function statusTone(status: string | null | undefined): Tone {
  switch (status) {
    case "completed":
    case "succeeded":
    case "done":
    case "passed":
    case "approved":
    case "validated":
    case "allow":
    case "ok":
      return "ok";
    case "running":
    case "planning":
    case "in_progress":
      return "info";
    case "waiting_approval":
    case "awaiting_approval":
    case "needs_approval":
    case "pending":
    case "proposed":
      return "warn";
    case "failed":
    case "denied":
    case "deny":
    case "rejected":
      return "danger";
    case "interrupted":
      return "orange";
    case "paused":
      return "violet";
    default:
      return "neutral";
  }
}

const LIVE = new Set(["running", "planning", "in_progress", "awaiting_approval", "waiting_approval"]);

export function StatusPill({ status, className }: { status: string | null | undefined; className?: string }) {
  const s = status || "unknown";
  const tone = statusTone(s);
  return (
    <span
      role="status"
      aria-label={`Status: ${s.replace(/_/g, " ")}`}
      data-tone={tone}
      className={cn(
        "inline-flex h-5 items-center gap-1.5 rounded-full border px-2 text-[11px] font-medium leading-none whitespace-nowrap",
        tones[tone],
        className,
      )}
    >
      <Dot tone={tone} pulse={LIVE.has(s)} />
      {s.replace(/_/g, " ")}
    </span>
  );
}

const permissionTones: Record<string, Tone> = {
  READ: "info",
  WRITE: "warn",
  EXECUTE: "orange",
  EXTERNAL: "violet",
  SENSITIVE: "danger",
};

export function PermissionBadge({ permission }: { permission: string }) {
  const p = String(permission ?? "").toUpperCase();
  return (
    <Badge tone={permissionTones[p] ?? "neutral"} mono title={`Permission: ${p}`}>
      {p || "?"}
    </Badge>
  );
}
