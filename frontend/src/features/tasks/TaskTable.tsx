import { Link } from "react-router";
import type { Task } from "../../types/api";
import { StatusPill } from "../../components/Badge";
import { RelativeTime } from "../../components/RelativeTime";
import { Table, TBody, TD, TH, THead, TR } from "../../components/Table";
import { elapsed, formatDuration } from "../../lib/format";
import { shortId } from "../../lib/safe";

export function TaskTable({ tasks, showEnv = true }: { tasks: Task[]; showEnv?: boolean }) {
  return (
    <Table>
      <THead>
        <tr>
          <TH className="w-[120px]">Status</TH>
          <TH>Objective</TH>
          {showEnv && <TH className="w-[80px]">Env</TH>}
          <TH className="w-[60px] text-right">Steps</TH>
          <TH className="w-[80px] text-right">Duration</TH>
          <TH className="w-[100px] text-right">Created</TH>
        </tr>
      </THead>
      <TBody>
        {tasks.map((t) => (
          <TR key={t.id}>
            <TD>
              <StatusPill status={t.status} />
            </TD>
            <TD className="max-w-0">
              <Link to={`/tasks/${t.id}`} className="block truncate text-fg hover:text-accent" title={t.objective}>
                {t.objective || <span className="text-subtle">(no objective)</span>}
              </Link>
              <span className="font-mono text-[10px] text-subtle">
                {shortId(t.id)}
                {t.parent_id ? ` · child of ${shortId(t.parent_id)}` : ""}
                {t.agent_role ? ` · ${t.agent_role}` : ""}
              </span>
            </TD>
            {showEnv && <TD className="font-mono text-muted">{t.options?.environment ?? "browser"}</TD>}
            <TD className="text-right font-mono text-muted">{t.step_count ?? 0}</TD>
            <TD className="text-right font-mono text-muted">
              {formatDuration(elapsed(t.started_at, t.finished_at))}
            </TD>
            <TD className="text-right text-muted">
              <RelativeTime ts={t.created_at} />
            </TD>
          </TR>
        ))}
      </TBody>
    </Table>
  );
}
