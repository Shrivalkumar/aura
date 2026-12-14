import { useState, type FormEvent } from "react";
import { Link } from "react-router";
import { HeartPulse, Send } from "lucide-react";
import { PageHeader } from "../components/PageHeader";
import { Card, CardBody, CardHeader } from "../components/Card";
import { Badge, Dot } from "../components/Badge";
import { Button } from "../components/Button";
import { EmptyState, ErrorState, LoadingState } from "../components/States";
import { RelativeTime } from "../components/RelativeTime";
import { Table, TBody, TD, TH, THead, TR } from "../components/Table";
import { useProviderHealth, useProviders, useRouting, useTestPrompt, useUsage } from "../hooks/useApi";
import { arr, num, shortId } from "../lib/safe";
import { formatCost, formatDuration, formatNumber } from "../lib/format";
import { errorMessage } from "../services/api";
import type { ModelInfo, ProviderStatus, Route, UsageByProvider, UsageCall } from "../types/api";

function ProviderCard({ p }: { p: ProviderStatus }) {
  const health = useProviderHealth();
  const checking = health.isPending;
  const tone = !p.configured ? "neutral" : p.healthy === true ? "ok" : p.healthy === false ? "danger" : "warn";
  const label = !p.configured ? "not configured" : p.healthy === true ? "healthy" : p.healthy === false ? "unhealthy" : "not checked";
  return (
    <Card className={p.configured ? "" : "opacity-75"}>
      <div className="flex items-center gap-2 border-b border-line px-4 py-2.5">
        <Dot tone={tone} />
        <span className="font-mono text-[13px] font-semibold">{p.name}</span>
        <span className="text-[11px] text-muted">{label}</span>
        <Button
          size="sm"
          variant="ghost"
          className="ml-auto"
          icon={<HeartPulse className="size-3.5" />}
          loading={checking}
          disabled={!p.configured}
          title={p.configured ? "Run a live health check" : "Configure an API key for this provider first"}
          onClick={() => health.mutate(p.name)}
        >
          Check
        </Button>
      </div>
      <div className="space-y-2 px-4 py-3">
        {p.detail && <p className="text-[11px] break-words text-muted">{p.detail}</p>}
        {health.error ? <ErrorState compact error={health.error} title="Health check failed" /> : null}
        {arr<ModelInfo>(p.models).length === 0 ? (
          <p className="text-[11px] text-subtle">No models listed.</p>
        ) : (
          <ul className="space-y-1.5">
            {arr<ModelInfo>(p.models).map((m) => (
              <li key={m.id} className="rounded border border-line px-2 py-1.5">
                <div className="flex items-center gap-2">
                  <span className="truncate font-mono text-[11.5px] text-fg">{m.id}</span>
                  {m.tier && <Badge mono>{m.tier}</Badge>}
                  <span className="ml-auto font-mono text-[10px] text-subtle">
                    {m.context_window ? `${formatNumber(m.context_window)} ctx` : "ctx unknown"}
                  </span>
                </div>
                {arr<string>(m.capabilities).length > 0 && (
                  <div className="mt-1 flex flex-wrap gap-1">
                    {arr<string>(m.capabilities).map((c) => (
                      <Badge key={c} tone="accent">
                        {c}
                      </Badge>
                    ))}
                  </div>
                )}
              </li>
            ))}
          </ul>
        )}
      </div>
    </Card>
  );
}

function Stat({ label, value, tone }: { label: string; value: string; tone?: string }) {
  return (
    <div className="px-4 py-3">
      <p className="text-[11px] text-muted">{label}</p>
      <p className={`mt-0.5 font-mono text-lg ${tone ?? "text-fg"}`}>{value}</p>
    </div>
  );
}

function TestPrompt({ purposes }: { purposes: string[] }) {
  const test = useTestPrompt();
  const [prompt, setPrompt] = useState("");
  const [purpose, setPurpose] = useState("");
  const submit = (e: FormEvent) => {
    e.preventDefault();
    if (!prompt.trim()) return;
    test.mutate({ prompt: prompt.trim(), purpose: purpose || undefined });
  };
  return (
    <Card>
      <CardHeader title="Test prompt" description="Sends one prompt through the router, exactly as the agent would." />
      <CardBody>
        <form onSubmit={submit} className="space-y-3">
          <div>
            <label htmlFor="test-prompt" className="label">
              Prompt
            </label>
            <textarea id="test-prompt" className="field" rows={3} value={prompt} onChange={(e) => setPrompt(e.target.value)} placeholder="Reply with the single word: ready" />
          </div>
          <div className="flex items-end gap-2">
            <div className="w-56">
              <label htmlFor="test-purpose" className="label">
                Purpose (routing)
              </label>
              {purposes.length > 0 ? (
                <select id="test-purpose" className="field" value={purpose} onChange={(e) => setPurpose(e.target.value)}>
                  <option value="">default</option>
                  {purposes.map((p) => (
                    <option key={p} value={p}>
                      {p}
                    </option>
                  ))}
                </select>
              ) : (
                <input id="test-purpose" className="field font-mono" value={purpose} onChange={(e) => setPurpose(e.target.value)} placeholder="default" />
              )}
            </div>
            <Button type="submit" variant="primary" icon={<Send className="size-3.5" />} loading={test.isPending} disabled={!prompt.trim()}>
              Send
            </Button>
          </div>
        </form>
        {test.error ? <ErrorState compact className="mt-3" error={test.error} title="Test failed" /> : null}
        {test.data && (
          <div className="mt-3 rounded-md border border-line bg-sunken">
            <div className="flex gap-3 border-b border-line px-3 py-1.5 font-mono text-[11px] text-muted">
              <span className="text-fg">
                {test.data.provider}/{test.data.model}
              </span>
              <span>{formatDuration(test.data.duration_ms)}</span>
            </div>
            <pre className="max-h-64 overflow-auto p-3 text-xs whitespace-pre-wrap text-fg">{test.data.text}</pre>
          </div>
        )}
      </CardBody>
    </Card>
  );
}

export function ModelsPage() {
  const providers = useProviders();
  const routing = useRouting();
  const usage = useUsage(50);
  const health = useProviderHealth();
  const [checkingAll, setCheckingAll] = useState(false);
  const [checkAllErrors, setCheckAllErrors] = useState<string[]>([]);
  const list = arr<ProviderStatus>(providers.data);
  const routes = arr<Route>(routing.data);

  const checkAll = async () => {
    setCheckingAll(true);
    setCheckAllErrors([]);
    const errs: string[] = [];
    for (const p of list.filter((x) => x.configured)) {
      try {
        await health.mutateAsync(p.name);
      } catch (e) {
        errs.push(`${p.name}: ${errorMessage(e)}`);
      }
    }
    setCheckAllErrors(errs);
    setCheckingAll(false);
  };

  const u = usage.data;
  const totals = u?.totals;

  return (
    <div className="space-y-5">
      <PageHeader
        title="Models"
        description="Configured providers, routing, and what each call cost when it is known."
        actions={
          <Button icon={<HeartPulse className="size-3.5" />} loading={checkingAll} disabled={!list.some((p) => p.configured)} onClick={() => void checkAll()}>
            Run health check
          </Button>
        }
      />
      {checkAllErrors.length > 0 && (
        <ErrorState compact error={new Error(checkAllErrors.join("; "))} title="Some health checks failed" />
      )}

      {providers.isLoading ? (
        <LoadingState />
      ) : providers.error && !providers.data ? (
        <Card>
          <ErrorState error={providers.error} onRetry={() => void providers.refetch()} />
        </Card>
      ) : list.length === 0 ? (
        <Card>
          <EmptyState title="No providers" description="The backend reported no model providers. Set provider API keys in the backend environment." />
        </Card>
      ) : (
        <div className="grid gap-4 lg:grid-cols-2 xl:grid-cols-3">
          {list.map((p) => (
            <ProviderCard key={p.name} p={p} />
          ))}
        </div>
      )}

      <div className="grid gap-5 xl:grid-cols-[minmax(0,1fr)_minmax(0,1fr)]">
        <Card>
          <CardHeader title="Routing" description="Candidates are tried in order for each purpose." />
          {routing.isLoading ? (
            <LoadingState />
          ) : routing.error && !routing.data ? (
            <ErrorState error={routing.error} onRetry={() => void routing.refetch()} />
          ) : routes.length === 0 ? (
            <EmptyState title="No routes" description="No routing rules are configured." />
          ) : (
            <Table>
              <THead>
                <tr>
                  <TH>Purpose</TH>
                  <TH>Candidates (in order)</TH>
                </tr>
              </THead>
              <TBody>
                {routes.map((r) => (
                  <TR key={r.purpose}>
                    <TD className="font-mono text-fg">{r.purpose}</TD>
                    <TD>
                      <ol className="flex flex-wrap items-center gap-1">
                        {arr(r.candidates).map((c, i) => (
                          <li key={i} className="flex items-center gap-1">
                            {i > 0 && <span className="text-subtle">›</span>}
                            <Badge mono tone={i === 0 ? "accent" : "neutral"}>
                              {c.provider}/{c.model}
                            </Badge>
                          </li>
                        ))}
                      </ol>
                    </TD>
                  </TR>
                ))}
              </TBody>
            </Table>
          )}
        </Card>
        <TestPrompt purposes={routes.map((r) => r.purpose)} />
      </div>

      <Card>
        <CardHeader title="Usage" description="Cost appears as “unknown” when the provider does not report pricing. It is never estimated by the UI." />
        {usage.isLoading ? (
          <LoadingState />
        ) : usage.error && !u ? (
          <ErrorState error={usage.error} onRetry={() => void usage.refetch()} />
        ) : !u ? (
          <EmptyState title="No usage data" />
        ) : (
          <>
            <div className="grid grid-cols-5 divide-x divide-line border-b border-line">
              <Stat label="Calls" value={formatNumber(num(totals?.calls))} />
              <Stat label="Failures" value={formatNumber(num(totals?.failures))} tone={num(totals?.failures) ? "text-danger" : undefined} />
              <Stat label="Rate limited" value={formatNumber(num(totals?.rate_limited))} tone={num(totals?.rate_limited) ? "text-warn" : undefined} />
              <Stat label="Input tokens" value={formatNumber(num(totals?.input_tokens))} />
              <Stat label="Output tokens" value={formatNumber(num(totals?.output_tokens))} />
            </div>
            {arr(u.by_provider).length > 0 && (
              <Table>
                <THead>
                  <tr>
                    <TH>Provider / model</TH>
                    <TH className="text-right">Calls</TH>
                    <TH className="text-right">Failures</TH>
                    <TH className="text-right">Input tok</TH>
                    <TH className="text-right">Output tok</TH>
                    <TH className="text-right">Avg latency</TH>
                    <TH className="text-right">Est. cost</TH>
                  </tr>
                </THead>
                <TBody>
                  {arr<UsageByProvider>(u.by_provider).map((r) => (
                    <TR key={`${r.provider}/${r.model}`}>
                      <TD className="font-mono text-fg">
                        {r.provider}/{r.model}
                      </TD>
                      <TD className="text-right font-mono">{formatNumber(r.calls)}</TD>
                      <TD className={`text-right font-mono ${r.failures ? "text-danger" : "text-muted"}`}>{formatNumber(r.failures)}</TD>
                      <TD className="text-right font-mono text-muted">{formatNumber(r.input_tokens)}</TD>
                      <TD className="text-right font-mono text-muted">{formatNumber(r.output_tokens)}</TD>
                      <TD className="text-right font-mono text-muted">{formatDuration(r.avg_duration_ms)}</TD>
                      <TD className={`text-right font-mono ${r.estimated_cost_usd == null ? "text-subtle" : "text-fg"}`}>{formatCost(r.estimated_cost_usd)}</TD>
                    </TR>
                  ))}
                </TBody>
              </Table>
            )}
            <div className="border-t border-line px-4 py-2 text-[11px] font-medium text-muted">Recent calls</div>
            {arr(u.recent).length === 0 ? (
              <EmptyState title="No calls yet" className="py-6" />
            ) : (
              <Table>
                <THead>
                  <tr>
                    <TH>When</TH>
                    <TH>Model</TH>
                    <TH>Purpose</TH>
                    <TH>Result</TH>
                    <TH className="text-right">Tokens in/out</TH>
                    <TH className="text-right">Latency</TH>
                    <TH className="text-right">Retries</TH>
                    <TH className="text-right">Cost</TH>
                    <TH>Routing</TH>
                    <TH>Task</TH>
                  </tr>
                </THead>
                <TBody>
                  {arr<UsageCall>(u.recent).map((c) => (
                    <TR key={c.id}>
                      <TD className="text-muted">
                        <RelativeTime ts={c.ts} />
                      </TD>
                      <TD className="font-mono text-fg">
                        {c.provider}/{c.model}
                      </TD>
                      <TD className="font-mono text-muted">
                        {c.purpose}
                        {c.operation ? <span className="text-subtle"> · {c.operation}</span> : null}
                      </TD>
                      <TD>
                        {c.success ? (
                          <Badge tone="ok">ok</Badge>
                        ) : (
                          <Badge tone={/rate/i.test(c.error_code ?? "") ? "warn" : "danger"} mono>
                            {c.error_code ?? "failed"}
                          </Badge>
                        )}
                      </TD>
                      <TD className="text-right font-mono text-muted">
                        {formatNumber(c.input_tokens)}/{formatNumber(c.output_tokens)}
                      </TD>
                      <TD className="text-right font-mono text-muted">{formatDuration(c.duration_ms)}</TD>
                      <TD className={`text-right font-mono ${c.retries ? "text-orange" : "text-muted"}`}>{c.retries ?? 0}</TD>
                      <TD className={`text-right font-mono ${c.estimated_cost_usd == null ? "text-subtle" : "text-fg"}`}>{formatCost(c.estimated_cost_usd)}</TD>
                      <TD className="max-w-[200px] truncate text-muted" title={c.routing_reason}>
                        {c.routing_reason || "—"}
                      </TD>
                      <TD>
                        {c.task_id ? (
                          <Link to={`/tasks/${c.task_id}`} className="font-mono text-accent hover:underline">
                            {shortId(c.task_id)}
                          </Link>
                        ) : (
                          <span className="text-subtle">—</span>
                        )}
                      </TD>
                    </TR>
                  ))}
                </TBody>
              </Table>
            )}
          </>
        )}
      </Card>
    </div>
  );
}
