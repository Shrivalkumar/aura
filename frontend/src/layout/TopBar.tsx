import { Link } from "react-router";
import { Activity, Moon, ShieldAlert, Sun } from "lucide-react";
import { useEvents } from "../features/events/EventProvider";
import { usePendingApprovals, useSystemStatus } from "../hooks/useApi";
import { KillSwitchButton } from "./KillSwitchButton";
import { Dot, type Tone } from "../components/Badge";
import { arr } from "../lib/safe";
import { cn } from "../lib/cn";
import type { Theme } from "../services/settings";

function ConnectionIndicator() {
  const { stream } = useEvents();
  const sys = useSystemStatus();
  const map: Record<string, [Tone, string]> = {
    open: ["ok", "Live"],
    connecting: ["warn", "Connecting"],
    reconnecting: ["warn", "Reconnecting"],
    closed: ["danger", "Offline"],
  };
  const [tone, label] = map[stream.state] ?? ["neutral", stream.state];
  const apiDown = !!sys.error && !sys.data;
  const retryIn = stream.nextRetryAt ? Math.max(0, Math.round((stream.nextRetryAt - Date.now()) / 1000)) : null;
  return (
    <div
      className="flex items-center gap-1.5 rounded-md border border-line px-2 py-1 text-[11px] text-muted"
      title={`Event stream: ${stream.state}${stream.attempts ? ` (attempt ${stream.attempts}${retryIn !== null ? `, retry in ~${retryIn}s` : ""})` : ""}. API: ${apiDown ? "unreachable" : "ok"}`}
      aria-label={`Connection: ${label}${apiDown ? ", API unreachable" : ""}`}
      role="status"
    >
      <Dot tone={apiDown ? "danger" : tone} pulse={stream.state !== "open"} />
      <span>{apiDown ? "API offline" : label}</span>
    </div>
  );
}

export function TopBar({ theme, onToggleTheme, onOpenApprovals }: { theme: Theme; onToggleTheme: () => void; onOpenApprovals: () => void }) {
  const sys = useSystemStatus();
  const pending = usePendingApprovals();
  const pendingCount = arr(pending.data).length;
  const running = sys.data?.running_tasks;

  return (
    <header className="flex h-12 shrink-0 items-center gap-3 border-b border-line bg-surface px-4">
      <ConnectionIndicator />
      <Link
        to="/"
        className="flex items-center gap-1.5 rounded-md border border-line px-2 py-1 text-[11px] text-muted hover:text-fg"
        aria-label={`${typeof running === "number" ? running : "unknown"} running tasks`}
      >
        <Activity className={cn("size-3.5", running ? "text-info" : "")} aria-hidden />
        <span className="font-mono text-fg">{typeof running === "number" ? running : "–"}</span>
        <span>running</span>
      </Link>
      <button
        type="button"
        onClick={onOpenApprovals}
        className={cn(
          "flex items-center gap-1.5 rounded-md border px-2 py-1 text-[11px]",
          pendingCount > 0 ? "border-warn/50 bg-warn-soft text-warn" : "border-line text-muted hover:text-fg",
        )}
        aria-label={`${pendingCount} pending approvals`}
      >
        <ShieldAlert className="size-3.5" aria-hidden />
        <span className="font-mono">{pendingCount}</span>
        <span>{pendingCount === 1 ? "approval" : "approvals"}</span>
      </button>
      <div className="ml-auto flex items-center gap-2">
        <button
          type="button"
          onClick={onToggleTheme}
          aria-label={`Switch to ${theme === "dark" ? "light" : "dark"} theme`}
          className="grid size-8 place-items-center rounded-md text-muted hover:bg-raised hover:text-fg"
        >
          {theme === "dark" ? <Sun className="size-4" /> : <Moon className="size-4" />}
        </button>
        <KillSwitchButton />
      </div>
    </header>
  );
}
