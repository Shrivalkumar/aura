import { useState, type FormEvent } from "react";
import { useNavigate } from "react-router";
import { FlaskConical, Play, Plus, Trash2 } from "lucide-react";
import { PageHeader } from "../components/PageHeader";
import { Card, CardBody, CardHeader, KV } from "../components/Card";
import { Button } from "../components/Button";
import { Badge, PermissionBadge, StatusPill } from "../components/Badge";
import { JsonView } from "../components/JsonView";
import { Modal, ConfirmDialog } from "../components/Modal";
import { EmptyState, ErrorState, LoadingState } from "../components/States";
import { RelativeTime } from "../components/RelativeTime";
import { useSkillActions, useSkills, useTasks } from "../hooks/useApi";
import { arr, obj } from "../lib/safe";
import { cn } from "../lib/cn";
import type { JsonObject, Skill, Task } from "../types/api";

function parseJsonObject(text: string): { value: JsonObject | null; error: string | null } {
  if (!text.trim()) return { value: {}, error: null };
  try {
    const v = JSON.parse(text) as unknown;
    if (!v || typeof v !== "object" || Array.isArray(v)) return { value: null, error: "Inputs must be a JSON object." };
    return { value: v as JsonObject, error: null };
  } catch (e) {
    return { value: null, error: e instanceof Error ? e.message : "Invalid JSON" };
  }
}

/** Build a starter inputs object from the skill's JSON schema properties. */
function inputsTemplate(schema: unknown): string {
  const props = obj(obj(schema).properties);
  const keys = Object.keys(props);
  if (keys.length === 0) return "{}";
  const out: Record<string, unknown> = {};
  keys.forEach((k) => {
    const t = obj(props[k]).type;
    out[k] = t === "number" || t === "integer" ? 0 : t === "boolean" ? false : t === "array" ? [] : t === "object" ? {} : "";
  });
  return JSON.stringify(out, null, 2);
}

function List({ items, title }: { items: string[]; title: string }) {
  if (items.length === 0) return null;
  return (
    <div>
      <p className="mb-1 text-xs text-muted">{title}</p>
      <ul className="list-disc space-y-0.5 pl-4 text-xs text-fg">
        {items.map((x, i) => (
          <li key={i}>{x}</li>
        ))}
      </ul>
    </div>
  );
}

function SkillDetail({ skill }: { skill: Skill }) {
  const navigate = useNavigate();
  const actions = useSkillActions();
  const def = skill.definition ?? ({} as Skill["definition"]);
  const [inputs, setInputs] = useState(() => inputsTemplate(def.input_schema));
  const [confirmDelete, setConfirmDelete] = useState(false);
  const parsed = parseJsonObject(inputs);
  const steps = arr(def.steps);
  const err = actions.validate.error ?? actions.run.error ?? actions.remove.error;

  return (
    <Card className="min-w-0">
      <CardHeader
        title={<span className="font-mono">{skill.name}</span>}
        description={def.description}
        actions={<StatusPill status={skill.status} />}
      />
      <CardBody className="space-y-5">
        <KV
          items={[
            ["Version", <span className="font-mono">{String(skill.version ?? "—")}</span>],
            ["Source", <span className="font-mono">{skill.source || "—"}</span>],
            [
              "Runs",
              <span className="font-mono">
                <span className="text-ok">{skill.success_count ?? 0} ok</span> / <span className="text-danger">{skill.failure_count ?? 0} failed</span>
              </span>,
            ],
            ["Last validated", skill.last_validated_at ? <RelativeTime ts={skill.last_validated_at} /> : <span className="text-subtle">never</span>],
          ]}
        />
        {arr<string>(def.required_permissions).length > 0 && (
          <div className="flex flex-wrap items-center gap-1.5">
            <span className="mr-1 text-xs text-muted">Requires</span>
            {arr<string>(def.required_permissions).map((p) => (
              <PermissionBadge key={p} permission={p} />
            ))}
          </div>
        )}
        <List title="Preconditions" items={arr<string>(def.preconditions)} />
        <div>
          <p className="mb-1.5 text-xs text-muted">Steps ({steps.length})</p>
          {steps.length === 0 ? (
            <p className="text-xs text-subtle">This skill has no steps defined.</p>
          ) : (
            <ol className="space-y-1.5">
              {steps.map((s, i) => (
                <li key={i} className="rounded-md border border-line px-3 py-2">
                  <div className="flex items-center gap-2">
                    <span className="font-mono text-[10px] text-subtle">{i + 1}</span>
                    <span className="font-mono text-xs text-accent">{s?.tool ?? "?"}</span>
                    <span className="truncate text-xs text-muted">{s?.description}</span>
                  </div>
                  {s?.args && Object.keys(s.args).length > 0 && <JsonView className="mt-1.5" value={s.args} label="args" collapsible defaultOpen={false} maxHeight={160} />}
                </li>
              ))}
            </ol>
          )}
        </div>
        <List title="Expected outcomes" items={arr<string>(def.expected_outcomes)} />
        <div className="grid gap-3 xl:grid-cols-2">
          <JsonView value={def.input_schema ?? {}} label="Input schema" collapsible defaultOpen={false} />
          <JsonView value={def.validation ?? {}} label="Validation" collapsible defaultOpen={false} />
        </div>
        {skill.validation_report && <JsonView value={skill.validation_report} label="Last validation report" collapsible defaultOpen={false} />}

        <div className="rounded-md border border-line bg-raised/40 p-3">
          <label htmlFor="skill-inputs" className="label">
            Inputs (JSON)
          </label>
          <textarea
            id="skill-inputs"
            className="field font-mono text-[11.5px]"
            rows={5}
            value={inputs}
            onChange={(e) => setInputs(e.target.value)}
            aria-invalid={!!parsed.error}
          />
          {parsed.error && <p className="mt-1 text-[11px] text-danger">{parsed.error}</p>}
          {err ? <ErrorState compact className="mt-2" error={err} /> : null}
          {actions.validate.isSuccess && (
            <p className="mt-2 text-[11px] text-muted">
              Validation finished: status is now <span className="font-mono text-fg">{actions.validate.data?.status ?? "unknown"}</span>.
            </p>
          )}
          <div className="mt-3 flex flex-wrap gap-2">
            <Button
              size="sm"
              icon={<FlaskConical className="size-3.5" />}
              loading={actions.validate.isPending}
              disabled={!!parsed.error}
              onClick={() => actions.validate.mutate({ id: skill.id, inputs: parsed.value ?? undefined })}
            >
              Validate
            </Button>
            <Button
              size="sm"
              variant="primary"
              icon={<Play className="size-3.5" />}
              loading={actions.run.isPending}
              disabled={!!parsed.error || skill.status === "deprecated"}
              title={skill.status === "deprecated" ? "Deprecated skills cannot be run" : undefined}
              onClick={() =>
                actions.run.mutate(
                  { id: skill.id, inputs: parsed.value ?? {} },
                  { onSuccess: (task) => task?.id && navigate(`/tasks/${task.id}`) },
                )
              }
            >
              Run skill
            </Button>
            <Button size="sm" variant="ghost" className="ml-auto" icon={<Trash2 className="size-3.5" />} onClick={() => setConfirmDelete(true)}>
              Delete
            </Button>
          </div>
        </div>
      </CardBody>
      <ConfirmDialog
        open={confirmDelete}
        title={`Delete skill ${skill.name}?`}
        message="The skill definition and its run statistics are removed."
        confirmLabel="Delete skill"
        danger
        loading={actions.remove.isPending}
        onCancel={() => setConfirmDelete(false)}
        onConfirm={() => actions.remove.mutate(skill.id, { onSettled: () => setConfirmDelete(false) })}
      />
    </Card>
  );
}

function ProposeForm({ onDone }: { onDone: (s: Skill) => void }) {
  const tasks = useTasks({ status: "completed", limit: 50 });
  const { propose } = useSkillActions();
  const [taskId, setTaskId] = useState("");
  const [name, setName] = useState("");
  const items = arr<Task>(tasks.data?.items);
  const submit = (e: FormEvent) => {
    e.preventDefault();
    if (!taskId.trim()) return;
    propose.mutate({ task_id: taskId.trim(), name: name.trim() || undefined }, { onSuccess: onDone });
  };
  return (
    <form onSubmit={submit} className="space-y-3">
      <p className="text-xs text-muted">AURA turns the steps of a completed task into a reusable skill. New skills start as proposed and must be validated before they are trusted.</p>
      <div>
        <label className="label" htmlFor="propose-task">
          Source task
        </label>
        {items.length > 0 ? (
          <select id="propose-task" className="field" value={taskId} onChange={(e) => setTaskId(e.target.value)} required>
            <option value="">Select a completed task…</option>
            {items.map((t) => (
              <option key={t.id} value={t.id}>
                {t.objective.slice(0, 90)}
              </option>
            ))}
          </select>
        ) : (
          <input id="propose-task" className="field font-mono" placeholder="Task ID" value={taskId} onChange={(e) => setTaskId(e.target.value)} required />
        )}
        {tasks.error ? <p className="mt-1 text-[11px] text-muted">Could not list tasks; enter a task ID instead.</p> : null}
      </div>
      <div>
        <label className="label" htmlFor="propose-name">
          Skill name (optional)
        </label>
        <input id="propose-name" className="field font-mono" value={name} onChange={(e) => setName(e.target.value)} placeholder="e.g. download_invoice" />
      </div>
      {propose.error ? <ErrorState compact error={propose.error} title="Could not propose skill" /> : null}
      <div className="flex justify-end">
        <Button type="submit" variant="primary" loading={propose.isPending} disabled={!taskId.trim()}>
          Propose skill
        </Button>
      </div>
    </form>
  );
}

export function SkillsPage() {
  const q = useSkills();
  const [selected, setSelected] = useState<string | null>(null);
  const [proposing, setProposing] = useState(false);
  const skills = arr<Skill>(q.data);
  const current = skills.find((s) => s.id === selected) ?? skills[0];

  return (
    <div>
      <PageHeader
        title="Skills"
        description="Reusable procedures learned from completed tasks."
        actions={
          <Button variant="primary" icon={<Plus className="size-3.5" />} onClick={() => setProposing(true)}>
            Propose from task
          </Button>
        }
      />
      {q.isLoading ? (
        <LoadingState />
      ) : q.error && !q.data ? (
        <Card>
          <ErrorState error={q.error} onRetry={() => void q.refetch()} />
        </Card>
      ) : skills.length === 0 ? (
        <Card>
          <EmptyState
            title="No skills yet"
            description="Propose a skill from a completed task to make that workflow repeatable."
            action={
              <Button size="sm" onClick={() => setProposing(true)}>
                Propose from task
              </Button>
            }
          />
        </Card>
      ) : (
        <div className="grid gap-4 lg:grid-cols-[300px_minmax(0,1fr)]">
          <Card className="self-start">
            <ul className="divide-y divide-line" aria-label="Skills">
              {skills.map((s) => (
                <li key={s.id}>
                  <button
                    type="button"
                    onClick={() => setSelected(s.id)}
                    aria-current={current?.id === s.id ? "true" : undefined}
                    className={cn("block w-full px-4 py-2.5 text-left hover:bg-raised", current?.id === s.id && "bg-raised")}
                  >
                    <div className="flex items-center justify-between gap-2">
                      <span className="truncate font-mono text-xs text-fg">{s.name}</span>
                      <StatusPill status={s.status} />
                    </div>
                    <div className="mt-1 flex gap-2 text-[11px] text-subtle">
                      <span>v{String(s.version ?? "?")}</span>
                      <Badge tone="ok" mono>
                        {s.success_count ?? 0} ok
                      </Badge>
                      {(s.failure_count ?? 0) > 0 && (
                        <Badge tone="danger" mono>
                          {s.failure_count} fail
                        </Badge>
                      )}
                    </div>
                  </button>
                </li>
              ))}
            </ul>
          </Card>
          {current && <SkillDetail key={current.id} skill={current} />}
        </div>
      )}
      <Modal open={proposing} onClose={() => setProposing(false)} title="Propose skill from task" className="max-w-lg">
        <ProposeForm
          onDone={(s) => {
            setProposing(false);
            if (s?.id) setSelected(s.id);
          }}
        />
      </Modal>
    </div>
  );
}
