import { Fragment, useMemo, useState } from "react";
import { Link } from "react-router";
import { ChevronDown, ChevronRight, Search } from "lucide-react";
import { PageHeader } from "../components/PageHeader";
import { Card, CardHeader } from "../components/Card";
import { Badge, Dot, PermissionBadge, StatusPill } from "../components/Badge";
import { JsonView } from "../components/JsonView";
import { EmptyState, ErrorState, LoadingState } from "../components/States";
import { RelativeTime } from "../components/RelativeTime";
import { Table, TBody, TD, TH, THead, TR } from "../components/Table";
import { useToolExecutions, useTools } from "../hooks/useApi";
import { arr, shortId } from "../lib/safe";
import { formatDuration } from "../lib/format";
import type { Step, ToolInfo } from "../types/api";

const PERMS = ["READ", "WRITE", "EXECUTE", "EXTERNAL", "SENSITIVE"];

function ToolRow({ t, onShowRuns }: { t: ToolInfo; onShowRuns: (name: string) => void }) {
  const [open, setOpen] = useState(false);
  return (
    <Fragment>
      <TR>
        <TD className="w-6 pr-0">
          <button type="button" onClick={() => setOpen((o) => !o)} aria-expanded={open} aria-label={`${open ? "Hide" : "Show"} schema for ${t.name}`} className="text-muted hover:text-fg">
            {open ? <ChevronDown className="size-3.5" /> : <ChevronRight className="size-3.5" />}
          </button>
        </TD>
        <TD>
          <div className="font-mono text-xs text-fg">{t.name}</div>
          <div className="max-w-[460px] text-[11px] text-muted">{t.description}</div>
        </TD>
        <TD>
          <div className="flex flex-wrap gap-1">
            {arr<string>(t.permissions).map((p) => (
              <PermissionBadge key={p} permission={p} />
            ))}
          </div>
        </TD>
        <TD className="font-mono text-muted">{t.environment || "—"}</TD>
        <TD>
          <div className="flex flex-wrap gap-1">
            {t.requires_approval && <Badge tone="warn">approval</Badge>}
            {t.reversible && <Badge>reversible</Badge>}
            {t.idempotent && <Badge>idempotent</Badge>}
          </div>
        </TD>
        <TD className="text-right font-mono text-muted">{typeof t.timeout_s === "number" ? `${t.timeout_s}s` : "—"}</TD>
        <TD>
          <span className="inline-flex items-center gap-1.5 text-xs" title={t.health_detail}>
            <Dot tone={t.healthy === false ? "danger" : t.healthy === true ? "ok" : "neutral"} />
            <span className={t.healthy === false ? "text-danger" : "text-muted"}>{t.healthy === false ? "unhealthy" : t.healthy === true ? "healthy" : "unknown"}</span>
          </span>
        </TD>
        <TD className="text-right">
          <button type="button" className="text-[11px] text-accent hover:underline" onClick={() => onShowRuns(t.name)}>
            runs
          </button>
        </TD>
      </TR>
      {open && (
        <tr className="bg-raised/30">
          <td />
          <td colSpan={7} className="px-3 pb-3">
            {t.health_detail && <p className="mb-2 text-[11px] text-muted">Health: {t.health_detail}</p>}
            <div className="grid gap-3 xl:grid-cols-2">
              <JsonView value={t.input_schema ?? {}} label="Input schema" />
              <JsonView value={t.output_schema ?? {}} label="Output schema" />
            </div>
          </td>
        </tr>
      )}
    </Fragment>
  );
}

export function ToolsPage() {
  const tools = useTools();
  const [filter, setFilter] = useState("");
  const [perm, setPerm] = useState<string>("");
  const [runsTool, setRunsTool] = useState("");
  const execs = useToolExecutions({ limit: 50, tool: runsTool || undefined });

  const grouped = useMemo(() => {
    const f = filter.trim().toLowerCase();
    const list = arr<ToolInfo>(tools.data).filter(
      (t) =>
        (!f || t.name?.toLowerCase().includes(f) || t.description?.toLowerCase().includes(f)) &&
        (!perm || arr<string>(t.permissions).map((p) => String(p).toUpperCase()).includes(perm)),
    );
    const g: Record<string, ToolInfo[]> = {};
    list.forEach((t) => (g[t.category || "uncategorized"] ??= []).push(t));
    return Object.entries(g).sort(([a], [b]) => a.localeCompare(b));
  }, [tools.data, filter, perm]);

  const total = arr(tools.data).length;
  const unhealthy = arr<ToolInfo>(tools.data).filter((t) => t.healthy === false).length;

  return (
    <div className="space-y-5">
      <PageHeader
        title="Tool registry"
        description={tools.data ? `${total} tools${unhealthy ? ` · ${unhealthy} unhealthy` : ""}. Every call passes through the executor's policy, approval and audit checks.` : "Actions the agent can take, and the permissions each requires."}
      />
      <Card>
        <div className="flex flex-wrap items-center gap-2 border-b border-line px-3 py-2">
          <div className="relative w-64">
            <Search className="pointer-events-none absolute top-1/2 left-2.5 size-3.5 -translate-y-1/2 text-subtle" aria-hidden />
            <label htmlFor="tool-filter" className="sr-only">
              Filter tools
            </label>
            <input id="tool-filter" className="field h-7 pl-8 text-xs" placeholder="Filter by name or description" value={filter} onChange={(e) => setFilter(e.target.value)} />
          </div>
          <div className="flex items-center gap-1" role="group" aria-label="Filter by permission">
            {PERMS.map((p) => (
              <button key={p} type="button" aria-pressed={perm === p} onClick={() => setPerm(perm === p ? "" : p)} className={perm && perm !== p ? "opacity-40" : ""}>
                <PermissionBadge permission={p} />
              </button>
            ))}
          </div>
        </div>
        {tools.isLoading ? (
          <LoadingState />
        ) : tools.error && !tools.data ? (
          <ErrorState error={tools.error} onRetry={() => void tools.refetch()} />
        ) : grouped.length === 0 ? (
          <EmptyState title={total ? "No tools match the filter" : "No tools registered"} />
        ) : (
          <Table>
            <THead>
              <tr>
                <TH />
                <TH>Tool</TH>
                <TH>Permissions</TH>
                <TH>Env</TH>
                <TH>Traits</TH>
                <TH className="text-right">Timeout</TH>
                <TH>Health</TH>
                <TH />
              </tr>
            </THead>
            <TBody>
              {grouped.map(([cat, list]) => (
                <Fragment key={cat}>
                  <tr className="bg-raised/50">
                    <td colSpan={8} className="px-3 py-1.5 text-[11px] font-medium text-muted">
                      {cat} <span className="font-mono text-subtle">({list.length})</span>
                    </td>
                  </tr>
                  {list.map((t) => (
                    <ToolRow key={t.name} t={t} onShowRuns={setRunsTool} />
                  ))}
                </Fragment>
              ))}
            </TBody>
          </Table>
        )}
      </Card>

      <Card id="executions">
        <CardHeader
          title="Recent executions"
          description="Action steps across all tasks, newest first."
          actions={
            <>
              <label htmlFor="exec-tool" className="sr-only">
                Filter executions by tool
              </label>
              <select id="exec-tool" className="field h-7 w-52 py-0 text-xs" value={runsTool} onChange={(e) => setRunsTool(e.target.value)}>
                <option value="">All tools</option>
                {arr<ToolInfo>(tools.data).map((t) => (
                  <option key={t.name} value={t.name}>
                    {t.name}
                  </option>
                ))}
              </select>
            </>
          }
        />
        {execs.isLoading ? (
          <LoadingState />
        ) : execs.error && !execs.data ? (
          <ErrorState error={execs.error} onRetry={() => void execs.refetch()} />
        ) : arr(execs.data).length === 0 ? (
          <EmptyState title="No executions yet" description={runsTool ? `${runsTool} has not been called.` : "Tool calls appear here once tasks run."} />
        ) : (
          <Table>
            <THead>
              <tr>
                <TH>When</TH>
                <TH>Tool</TH>
                <TH>Status</TH>
                <TH>Decision</TH>
                <TH>Verification</TH>
                <TH className="text-right">Duration</TH>
                <TH>Task</TH>
              </tr>
            </THead>
            <TBody>
              {arr<Step>(execs.data).map((s) => (
                <TR key={s.id}>
                  <TD className="text-muted">
                    <RelativeTime ts={s.created_at} />
                  </TD>
                  <TD className="font-mono text-fg">{s.tool ?? "—"}</TD>
                  <TD>
                    <StatusPill status={s.status} />
                  </TD>
                  <TD className="font-mono text-muted">{s.permission_decision ?? "—"}</TD>
                  <TD className="max-w-[280px] truncate text-muted" title={s.verification?.detail}>
                    {s.verification ? `${s.verification.status}${s.verification.detail ? ` — ${s.verification.detail}` : ""}` : "—"}
                  </TD>
                  <TD className="text-right font-mono text-muted">{formatDuration(s.duration_ms)}</TD>
                  <TD>
                    {s.task_id ? (
                      <Link to={`/tasks/${s.task_id}`} className="font-mono text-accent hover:underline">
                        {shortId(s.task_id)}
                      </Link>
                    ) : (
                      "—"
                    )}
                  </TD>
                </TR>
              ))}
            </TBody>
          </Table>
        )}
      </Card>
    </div>
  );
}
