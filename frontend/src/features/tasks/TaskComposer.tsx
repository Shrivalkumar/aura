import { useState, type FormEvent, type KeyboardEvent } from "react";
import { useNavigate } from "react-router";
import { CornerDownLeft, Globe, Monitor, Ban } from "lucide-react";
import { Button } from "../../components/Button";
import { ErrorState } from "../../components/States";
import { useCreateTask, useSystemStatus } from "../../hooks/useApi";
import type { Environment, TaskOptions } from "../../types/api";
import { cn } from "../../lib/cn";
import { summarizeDesktop } from "../system/desktopStatus";

const EXAMPLES = [
  "Open https://example.com and report the main heading and the first link's destination",
  "Search Wikipedia for \"Alan Turing\" and summarize the first paragraph of the article",
  "Create notes/todo.md in the workspace with three checklist items for tomorrow",
  "Find the latest Python release on python.org and report its version number",
];

const ENVS: { key: Environment; label: string; icon: typeof Globe }[] = [
  { key: "browser", label: "Browser", icon: Globe },
  { key: "desktop", label: "Desktop", icon: Monitor },
  { key: "none", label: "No computer", icon: Ban },
];

export function TaskComposer() {
  const navigate = useNavigate();
  const create = useCreateTask();
  const sys = useSystemStatus();
  const [objective, setObjective] = useState("");
  const [env, setEnv] = useState<Environment>("browser");
  const [startUrl, setStartUrl] = useState("");
  const [maxSteps, setMaxSteps] = useState("");
  const [delegate, setDelegate] = useState(false);

  const engaged = sys.data?.killswitch?.engaged === true;
  const desktopHints = summarizeDesktop(sys.data?.computer?.desktop).hints;
  const envAvail = (e: Environment) =>
    e === "none" ? true : e === "browser" ? sys.data?.computer?.browser?.available : sys.data?.computer?.desktop?.available;

  const submit = (e?: FormEvent) => {
    e?.preventDefault();
    const text = objective.trim();
    if (!text || create.isPending) return;
    const options: TaskOptions = { environment: env };
    const ms = Number.parseInt(maxSteps, 10);
    if (Number.isFinite(ms) && ms > 0) options.max_steps = ms;
    if (env === "browser" && startUrl.trim()) options.start_url = startUrl.trim();
    if (delegate) options.delegate = true;
    create.mutate(
      { objective: text, options },
      {
        onSuccess: (task) => {
          setObjective("");
          if (task?.id) navigate(`/tasks/${task.id}`);
        },
      },
    );
  };

  const onKey = (e: KeyboardEvent<HTMLTextAreaElement>) => {
    if (e.key === "Enter" && (e.metaKey || e.ctrlKey)) submit();
  };

  return (
    <form onSubmit={submit} className="rounded-lg border border-line bg-surface focus-within:border-line-strong">
      <label htmlFor="objective" className="sr-only">
        Task objective
      </label>
      <textarea
        id="objective"
        value={objective}
        onChange={(e) => setObjective(e.target.value)}
        onKeyDown={onKey}
        rows={4}
        placeholder="Describe what AURA should do on the computer…"
        className="block w-full resize-none rounded-t-lg bg-transparent px-4 pt-3.5 pb-2 text-[15px] leading-relaxed text-fg placeholder:text-subtle focus:outline-none"
      />
      <div className="flex flex-wrap items-end gap-3 border-t border-line px-3 py-2.5">
        <fieldset className="flex items-center gap-0.5 rounded-md border border-line bg-sunken p-0.5">
          <legend className="sr-only">Environment</legend>
          {ENVS.map(({ key, label, icon: Icon }) => {
            const avail = envAvail(key);
            return (
              <label
                key={key}
                title={avail === false ? `${label} is not available on the backend` : label}
                className={cn(
                  "inline-flex h-6 cursor-pointer items-center gap-1.5 rounded px-2 text-xs has-[:focus-visible]:outline-2 has-[:focus-visible]:outline-accent",
                  env === key ? "bg-raised text-fg shadow-sm" : "text-muted hover:text-fg",
                )}
              >
                <input type="radio" name="env" value={key} checked={env === key} onChange={() => setEnv(key)} className="sr-only" />
                <Icon className="size-3.5" aria-hidden />
                {label}
                {avail === false && <span className="size-1.5 rounded-full bg-warn" aria-label="unavailable" />}
              </label>
            );
          })}
        </fieldset>
        {env === "browser" && (
          <div className="w-56">
            <label htmlFor="start-url" className="sr-only">
              Start URL
            </label>
            <input
              id="start-url"
              className="field h-7 py-0 font-mono text-xs"
              placeholder="Start URL (optional)"
              value={startUrl}
              onChange={(e) => setStartUrl(e.target.value)}
              inputMode="url"
            />
          </div>
        )}
        <div className="w-28">
          <label htmlFor="max-steps" className="sr-only">
            Max steps
          </label>
          <input
            id="max-steps"
            className="field h-7 py-0 font-mono text-xs"
            placeholder="Max steps"
            type="number"
            min={1}
            max={500}
            value={maxSteps}
            onChange={(e) => setMaxSteps(e.target.value)}
          />
        </div>
        <label className="inline-flex h-7 items-center gap-1.5 text-xs text-muted">
          <input type="checkbox" checked={delegate} onChange={(e) => setDelegate(e.target.checked)} className="accent-[var(--accent)]" />
          Allow delegation
        </label>
        <div className="ml-auto flex items-center gap-2">
          {engaged && <span className="text-[11px] text-danger">Emergency stop is engaged</span>}
          <span className="hidden font-mono text-[10px] text-subtle xl:inline">⌘/Ctrl + Enter</span>
          <Button type="submit" variant="primary" loading={create.isPending} disabled={!objective.trim()} icon={<CornerDownLeft className="size-3.5" />}>
            Run task
          </Button>
        </div>
      </div>
      {env === "desktop" && desktopHints.length > 0 && (
        <div className="border-t border-line px-3 py-2 text-[11px] leading-snug text-warn" role="note">
          Desktop is limited: {desktopHints[0]}
          {desktopHints.length > 1 && <span className="text-muted"> (+{desktopHints.length - 1} more on the System card)</span>}
          {" "}Input on this machine always passes policy; risky actions (Return, terminals, send/delete) need your approval. Move the
          pointer to the top-left screen corner to trigger the emergency stop.
        </div>
      )}
      {create.error ? (
        <div className="px-3 pb-3">
          <ErrorState compact error={create.error} title="Could not start the task" />
        </div>
      ) : null}
      <div className="flex flex-wrap gap-1.5 border-t border-line px-3 py-2.5">
        <span className="mr-1 self-center text-[11px] text-subtle">Try</span>
        {EXAMPLES.map((ex) => (
          <button
            key={ex}
            type="button"
            onClick={() => setObjective(ex)}
            className="max-w-[340px] truncate rounded-md border border-line px-2 py-0.5 text-[11px] text-muted hover:border-line-strong hover:text-fg"
            title={ex}
          >
            {ex}
          </button>
        ))}
      </div>
    </form>
  );
}
