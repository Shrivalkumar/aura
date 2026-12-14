import { useEffect, useState, type FormEvent } from "react";
import { Link } from "react-router";
import { Plus, Search, Trash2 } from "lucide-react";
import { PageHeader } from "../components/PageHeader";
import { Card } from "../components/Card";
import { Tabs } from "../components/Tabs";
import { Button } from "../components/Button";
import { Badge } from "../components/Badge";
import { Modal, ConfirmDialog } from "../components/Modal";
import { EmptyState, ErrorState, LoadingState } from "../components/States";
import { RelativeTime } from "../components/RelativeTime";
import { JsonView } from "../components/JsonView";
import { useAddMemory, useDeleteMemory, useMemoryList, useMemorySearch, useSystemStatus } from "../hooks/useApi";
import { arr, shortId } from "../lib/safe";
import type { MemoryKind, MemoryOut, RetrievedMemory } from "../types/api";

const KINDS: { key: MemoryKind; label: string; hint: string }[] = [
  { key: "preference", label: "Preferences", hint: "Keyed user preferences. A newer value supersedes the older one." },
  { key: "semantic", label: "Semantic", hint: "Stable facts, application knowledge and reusable instructions." },
  { key: "episodic", label: "Episodic", hint: "What happened in past tasks: outcomes, workflows, recoveries." },
];

function useDebounced<T>(value: T, ms = 300): T {
  const [v, setV] = useState(value);
  useEffect(() => {
    const t = setTimeout(() => setV(value), ms);
    return () => clearTimeout(t);
  }, [value, ms]);
  return v;
}

function MemoryRow({ m, score, method, onDelete }: { m: MemoryOut; score?: number; method?: string; onDelete: (m: MemoryOut) => void }) {
  const [open, setOpen] = useState(false);
  const tags = arr<string>(m.tags);
  const hasData = m.data && typeof m.data === "object" && Object.keys(m.data).length > 0;
  return (
    <li className="px-4 py-3">
      <div className="flex items-start gap-3">
        <div className="min-w-0 flex-1">
          <div className="mb-1 flex flex-wrap items-center gap-1.5">
            {m.key && <span className="font-mono text-[11px] font-medium text-accent">{m.key}</span>}
            {m.superseded_by && (
              <Badge tone="neutral" title={`Superseded by ${m.superseded_by}`}>
                superseded
              </Badge>
            )}
            {typeof score === "number" && (
              <Badge tone="accent" mono>
                score {score.toFixed(3)}
              </Badge>
            )}
            {method && <Badge mono>{method}</Badge>}
            {tags.map((t) => (
              <Badge key={t}>#{t}</Badge>
            ))}
          </div>
          <p className={m.superseded_by ? "text-xs text-muted line-through" : "text-xs whitespace-pre-wrap text-fg"}>{m.content}</p>
          <div className="mt-1.5 flex flex-wrap gap-x-3 gap-y-0.5 text-[11px] text-subtle">
            <span>
              source <span className="font-mono text-muted">{m.source || "—"}</span>
            </span>
            {m.source_task_id && (
              <span>
                task{" "}
                <Link to={`/tasks/${m.source_task_id}`} className="font-mono text-accent hover:underline">
                  {shortId(m.source_task_id)}
                </Link>
              </span>
            )}
            <span>
              confidence <span className="font-mono text-muted">{typeof m.confidence === "number" ? m.confidence.toFixed(2) : "—"}</span>
            </span>
            <span>
              created <RelativeTime ts={m.created_at} className="text-muted" />
            </span>
            {typeof m.access_count === "number" && (
              <span>
                used <span className="font-mono text-muted">{m.access_count}×</span>
              </span>
            )}
            {m.superseded_by && (
              <span>
                superseded by <span className="font-mono text-muted">{shortId(m.superseded_by)}</span>
              </span>
            )}
            {hasData && (
              <button type="button" className="hover:text-fg" onClick={() => setOpen((o) => !o)} aria-expanded={open}>
                {open ? "hide data" : "show data"}
              </button>
            )}
          </div>
          {open && hasData && <JsonView className="mt-2" value={m.data} maxHeight={200} />}
        </div>
        <Button size="sm" variant="ghost" aria-label={`Delete memory ${m.key ?? shortId(m.id)}`} icon={<Trash2 className="size-3.5" />} onClick={() => onDelete(m)} />
      </div>
    </li>
  );
}

function AddMemoryForm({ kind, onDone }: { kind: MemoryKind; onDone: () => void }) {
  const add = useAddMemory();
  const [k, setK] = useState<MemoryKind>(kind);
  const [content, setContent] = useState("");
  const [key, setKey] = useState("");
  const [tags, setTags] = useState("");
  const [confidence, setConfidence] = useState("1");

  const submit = (e: FormEvent) => {
    e.preventDefault();
    if (!content.trim()) return;
    const c = Number.parseFloat(confidence);
    add.mutate(
      {
        kind: k,
        content: content.trim(),
        key: key.trim() || null,
        tags: tags
          .split(",")
          .map((t) => t.trim())
          .filter(Boolean),
        source: "user",
        confidence: Number.isFinite(c) ? Math.min(1, Math.max(0, c)) : 1,
      },
      { onSuccess: onDone },
    );
  };

  return (
    <form onSubmit={submit} className="space-y-3">
      <div className="grid grid-cols-2 gap-3">
        <div>
          <label className="label" htmlFor="mem-kind">
            Kind
          </label>
          <select id="mem-kind" className="field" value={k} onChange={(e) => setK(e.target.value as MemoryKind)}>
            {KINDS.map((x) => (
              <option key={x.key} value={x.key}>
                {x.key}
              </option>
            ))}
          </select>
        </div>
        <div>
          <label className="label" htmlFor="mem-key">
            Key {k === "preference" ? "(recommended)" : "(optional)"}
          </label>
          <input id="mem-key" className="field font-mono" value={key} onChange={(e) => setKey(e.target.value)} placeholder="e.g. preferred_browser" maxLength={256} />
        </div>
      </div>
      <div>
        <label className="label" htmlFor="mem-content">
          Content
        </label>
        <textarea id="mem-content" className="field" rows={4} value={content} onChange={(e) => setContent(e.target.value)} maxLength={8000} required />
      </div>
      <div className="grid grid-cols-[1fr_120px] gap-3">
        <div>
          <label className="label" htmlFor="mem-tags">
            Tags (comma separated)
          </label>
          <input id="mem-tags" className="field" value={tags} onChange={(e) => setTags(e.target.value)} />
        </div>
        <div>
          <label className="label" htmlFor="mem-conf">
            Confidence
          </label>
          <input id="mem-conf" className="field font-mono" type="number" step="0.05" min={0} max={1} value={confidence} onChange={(e) => setConfidence(e.target.value)} />
        </div>
      </div>
      {add.error ? <ErrorState compact error={add.error} title="Could not save memory" /> : null}
      <div className="flex justify-end gap-2">
        <Button variant="ghost" onClick={onDone}>
          Cancel
        </Button>
        <Button type="submit" variant="primary" loading={add.isPending} disabled={!content.trim()}>
          Save memory
        </Button>
      </div>
    </form>
  );
}

export function MemoryPage() {
  const [kind, setKind] = useState<MemoryKind>("preference");
  const [query, setQuery] = useState("");
  const [showSuperseded, setShowSuperseded] = useState(false);
  const [adding, setAdding] = useState(false);
  const [toDelete, setToDelete] = useState<MemoryOut | null>(null);
  const q = useDebounced(query.trim());
  const list = useMemoryList({ kind, include_superseded: showSuperseded });
  const search = useMemorySearch({ q, kind });
  const del = useDeleteMemory();
  const sys = useSystemStatus();
  const searching = q.length > 0;
  const hint = KINDS.find((k) => k.key === kind)?.hint;

  const renderList = () => {
    if (searching) {
      if (search.isLoading) return <LoadingState label="Searching…" />;
      if (search.error && !search.data) return <ErrorState error={search.error} onRetry={() => void search.refetch()} />;
      const results = arr<RetrievedMemory>(search.data).filter((r) => r && r.memory);
      if (results.length === 0) return <EmptyState title="No matching memories" description={`Nothing in ${kind} memory matches “${q}”.`} />;
      return (
        <ul className="divide-y divide-line">
          {results.map((r) => (
            <MemoryRow key={r.memory.id} m={r.memory} score={r.score} method={r.method} onDelete={setToDelete} />
          ))}
        </ul>
      );
    }
    if (list.isLoading) return <LoadingState />;
    if (list.error && !list.data) return <ErrorState error={list.error} onRetry={() => void list.refetch()} />;
    const items = arr<MemoryOut>(list.data);
    if (items.length === 0)
      return (
        <EmptyState
          title={`No ${kind} memories`}
          description={hint}
          action={
            <Button size="sm" icon={<Plus className="size-3.5" />} onClick={() => setAdding(true)}>
              Add memory
            </Button>
          }
        />
      );
    return (
      <ul className="divide-y divide-line">
        {items.map((m) => (
          <MemoryRow key={m.id} m={m} onDelete={setToDelete} />
        ))}
      </ul>
    );
  };

  return (
    <div>
      <PageHeader
        title="Memory"
        description={
          sys.data?.memory
            ? `Backend: ${sys.data.memory.backend}${sys.data.memory.embeddings ? " with embeddings" : ", lexical search only"}${sys.data.memory.detail ? ` · ${sys.data.memory.detail}` : ""}`
            : "What the agent remembers across tasks, and where each memory came from."
        }
        actions={
          <Button variant="primary" icon={<Plus className="size-3.5" />} onClick={() => setAdding(true)}>
            Add memory
          </Button>
        }
      />
      <Card>
        <div className="flex flex-wrap items-center gap-3 px-2">
          <Tabs ariaLabel="Memory kind" items={KINDS.map((k) => ({ key: k.key, label: k.label }))} value={kind} onChange={setKind} className="border-b-0" />
          <div className="ml-auto flex items-center gap-3 py-2 pr-2">
            <label className="inline-flex items-center gap-1.5 text-[11px] text-muted">
              <input type="checkbox" checked={showSuperseded} onChange={(e) => setShowSuperseded(e.target.checked)} className="accent-[var(--accent)]" disabled={searching} />
              Show superseded
            </label>
            <div className="relative w-72">
              <Search className="pointer-events-none absolute top-1/2 left-2.5 size-3.5 -translate-y-1/2 text-subtle" aria-hidden />
              <label htmlFor="mem-search" className="sr-only">
                Search memory
              </label>
              <input id="mem-search" className="field h-7 pl-8 text-xs" placeholder={`Search ${kind} memory`} value={query} onChange={(e) => setQuery(e.target.value)} />
            </div>
          </div>
        </div>
        <div className="border-t border-line" role="tabpanel">
          {renderList()}
        </div>
      </Card>

      <Modal open={adding} onClose={() => setAdding(false)} title="Add memory" className="max-w-lg">
        <AddMemoryForm kind={kind} onDone={() => setAdding(false)} />
      </Modal>
      <ConfirmDialog
        open={!!toDelete}
        title="Delete memory?"
        message={
          <>
            <span className="block">The agent will no longer recall this:</span>
            <span className="mt-2 block rounded border border-line bg-sunken p-2 text-xs text-fg">{toDelete?.content}</span>
            {del.error ? <ErrorState compact className="mt-2" error={del.error} /> : null}
          </>
        }
        confirmLabel="Delete"
        danger
        loading={del.isPending}
        onCancel={() => {
          del.reset();
          setToDelete(null);
        }}
        onConfirm={() => toDelete && del.mutate(toDelete.id, { onSuccess: () => setToDelete(null) })}
      />
    </div>
  );
}
