import { useState } from "react";
import { Octagon, RotateCcw } from "lucide-react";
import { useEmergencyStop, useRelease, useSystemStatus } from "../hooks/useApi";
import { ConfirmDialog } from "../components/Modal";
import { errorMessage } from "../services/api";
import { cn } from "../lib/cn";
import { RelativeTime } from "../components/RelativeTime";

/**
 * Global emergency stop. Engaging is one click (no confirmation: speed matters);
 * releasing asks for confirmation. Always rendered, even when the backend is down.
 */
export function KillSwitchButton() {
  const sys = useSystemStatus();
  const stop = useEmergencyStop();
  const release = useRelease();
  const [confirmRelease, setConfirmRelease] = useState(false);

  const ks = sys.data?.killswitch;
  const engaged = ks?.engaged === true || (stop.isSuccess && stop.data?.killswitch?.engaged === true && !release.isSuccess);
  const err = stop.error ?? release.error;

  return (
    <div className="flex items-center gap-2">
      {err ? (
        <span role="alert" className="max-w-[220px] truncate text-[11px] text-danger" title={errorMessage(err)}>
          {stop.error ? "Stop failed: " : "Release failed: "}
          {errorMessage(err)}
        </span>
      ) : null}
      {engaged ? (
        <>
          <span
            className="hidden items-center gap-1.5 rounded-md border border-danger/50 bg-danger-soft px-2 py-1 text-[11px] font-semibold text-danger xl:inline-flex"
            title={ks?.reason ?? undefined}
          >
            <Octagon className="size-3.5" aria-hidden />
            Agent stopped
            {ks?.since && (
              <span className="font-normal text-danger/80">
                · <RelativeTime ts={ks.since} />
              </span>
            )}
          </span>
          <button
            type="button"
            onClick={() => {
              release.reset();
              stop.reset();
              setConfirmRelease(true);
            }}
            className="inline-flex h-8 items-center gap-1.5 rounded-md border border-line-strong bg-raised px-3 text-xs font-medium text-fg hover:border-fg/40"
            aria-label="Release emergency stop"
          >
            <RotateCcw className="size-3.5" aria-hidden />
            Release
          </button>
        </>
      ) : (
        <button
          type="button"
          onClick={() => {
            release.reset();
            stop.mutate("Emergency stop from console");
          }}
          disabled={stop.isPending}
          aria-label="Emergency stop: halt all agent activity"
          title="Emergency stop: halt all agent activity and cancel running tasks"
          className={cn(
            "group inline-flex h-8 items-center gap-2 rounded-md bg-danger pr-3 pl-1.5 text-xs font-semibold text-white",
            "shadow-[inset_0_-2px_0_rgba(0,0,0,0.25)] ring-1 ring-danger/60 ring-offset-2 ring-offset-surface",
            "hover:brightness-110 active:translate-y-px disabled:opacity-70",
          )}
        >
          <span className="grid size-5 place-items-center rounded-full bg-white/15">
            <Octagon className={cn("size-3.5", stop.isPending && "animate-spin")} aria-hidden />
          </span>
          {stop.isPending ? "Stopping…" : "Stop agent"}
        </button>
      )}
      <ConfirmDialog
        open={confirmRelease}
        title="Release emergency stop?"
        message={
          <>
            The agent will be allowed to execute actions again. Cancelled tasks stay cancelled.
            {ks?.reason && (
              <span className="mt-2 block text-xs">
                Stopped because: <span className="text-fg">{ks.reason}</span>
              </span>
            )}
          </>
        }
        confirmLabel="Release"
        loading={release.isPending}
        onCancel={() => setConfirmRelease(false)}
        onConfirm={() => release.mutate(undefined, { onSettled: () => setConfirmRelease(false) })}
      />
    </div>
  );
}
