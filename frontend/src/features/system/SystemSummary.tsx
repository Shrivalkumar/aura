import { Link } from "react-router";
import { Card, CardBody, CardHeader } from "../../components/Card";
import { Dot, type Tone } from "../../components/Badge";
import { ErrorState, LoadingState } from "../../components/States";
import { useHealth, useSystemStatus } from "../../hooks/useApi";
import { arr, obj } from "../../lib/safe";
import type { ProviderStatus } from "../../types/api";
import { summarizeDesktop } from "./desktopStatus";

function Row({ label, tone, value, to }: { label: string; tone: Tone; value: string; to?: string }) {
  const content = (
    <>
      <span className="flex items-center gap-2 text-muted">
        <Dot tone={tone} />
        {label}
      </span>
      <span className="truncate text-right font-mono text-[11px] text-fg" title={value}>
        {value}
      </span>
    </>
  );
  return to ? (
    <Link to={to} className="flex items-center justify-between gap-3 rounded px-1 py-1 text-xs hover:bg-raised">
      {content}
    </Link>
  ) : (
    <div className="flex items-center justify-between gap-3 px-1 py-1 text-xs">{content}</div>
  );
}

export function SystemSummary() {
  const sys = useSystemStatus();
  const health = useHealth();
  const s = sys.data;

  return (
    <Card>
      <CardHeader title="System" description={s?.version ? `AURA v${s.version}` : undefined} />
      <CardBody className="px-3 py-2">
        {sys.isLoading ? (
          <LoadingState />
        ) : !s ? (
          <ErrorState compact error={sys.error} title="System status unavailable" onRetry={() => void sys.refetch()} />
        ) : (
          (() => {
            const providers = arr<ProviderStatus>(s.providers);
            const configured = providers.filter((p) => p.configured);
            const healthy = configured.filter((p) => p.healthy === true);
            const unknown = configured.filter((p) => p.healthy === null || p.healthy === undefined);
            const ks = s.killswitch;
            const checks = obj(health.data?.checks);
            const failedChecks = Object.entries(checks).filter(([, c]) => obj(c).ok === false);
            const desktop = summarizeDesktop(s.computer?.desktop);
            return (
              <div className="divide-y divide-line">
                <div className="pb-1">
                  <Row
                    label="Emergency stop"
                    tone={ks?.engaged ? "danger" : "ok"}
                    value={ks?.engaged ? "engaged" : "released"}
                    to="/safety"
                  />
                  <Row
                    label="Health"
                    tone={!health.data ? "neutral" : health.data.status === "ok" ? "ok" : "warn"}
                    value={
                      !health.data
                        ? "unknown"
                        : failedChecks.length
                          ? `degraded: ${failedChecks.map(([k]) => k).join(", ")}`
                          : health.data.status
                    }
                  />
                </div>
                <div className="py-1">
                  <Row
                    label="Model providers"
                    tone={configured.length === 0 ? "danger" : healthy.length === configured.length ? "ok" : unknown.length ? "neutral" : "warn"}
                    value={
                      configured.length === 0
                        ? "none configured"
                        : `${configured.length} configured · ${healthy.length} healthy${unknown.length ? ` · ${unknown.length} unchecked` : ""}`
                    }
                    to="/models"
                  />
                  <Row
                    label="Browser"
                    tone={s.computer?.browser?.available ? "ok" : "warn"}
                    value={s.computer?.browser?.available ? "available" : s.computer?.browser?.detail || "unavailable"}
                  />
                  <Row label="Desktop" tone={desktop.tone} value={desktop.value} />
                  {desktop.hints.length > 0 && (
                    <ul className="mb-1 ml-5 list-disc space-y-0.5 px-1 text-[11px] leading-snug text-muted" aria-label="Desktop setup">
                      {desktop.hints.map((h) => (
                        <li key={h}>{h}</li>
                      ))}
                    </ul>
                  )}
                </div>
                <div className="pt-1">
                  <Row
                    label="Memory"
                    tone={s.memory ? "ok" : "neutral"}
                    value={s.memory ? `${s.memory.backend}${s.memory.embeddings ? " + embeddings" : " (no embeddings)"}` : "unknown"}
                    to="/memory"
                  />
                  <Row label="Tools" tone="ok" value={`${s.tools?.count ?? 0} registered`} to="/tools" />
                  <Row label="Sandbox" tone={s.sandboxed ? "ok" : "warn"} value={s.sandboxed ? "sandboxed" : "not sandboxed"} to="/safety" />
                </div>
              </div>
            );
          })()
        )}
      </CardBody>
    </Card>
  );
}
