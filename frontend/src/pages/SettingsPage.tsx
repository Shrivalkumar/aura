import { useState, type FormEvent } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { PageHeader } from "../components/PageHeader";
import { Card, CardBody, CardHeader, KV } from "../components/Card";
import { Button } from "../components/Button";
import { loadSettings, saveSettings } from "../services/settings";
import { API_BASE } from "../services/api";
import { useEvents } from "../features/events/EventProvider";
import { useHealth } from "../hooks/useApi";
import { RelativeTime } from "../components/RelativeTime";

export function SettingsPage() {
  const qc = useQueryClient();
  const { stream, serverVersion } = useEvents();
  const health = useHealth();
  const [token, setToken] = useState(() => loadSettings().apiToken);
  const [show, setShow] = useState(false);
  const [saved, setSaved] = useState(false);

  const submit = (e: FormEvent) => {
    e.preventDefault();
    saveSettings({ apiToken: token.trim() });
    setSaved(true);
    setTimeout(() => setSaved(false), 1500);
    void qc.invalidateQueries();
  };

  return (
    <div className="max-w-2xl space-y-5">
      <PageHeader title="Settings" description="Stored in this browser only." />
      <Card>
        <CardHeader title="API token" description="Required when the backend sets AURA_API_TOKEN. Sent as a Bearer token, and as ?token= on the WebSocket." />
        <CardBody>
          <form onSubmit={submit} className="flex items-end gap-2">
            <div className="flex-1">
              <label htmlFor="api-token" className="label">
                Token
              </label>
              <input
                id="api-token"
                className="field font-mono"
                type={show ? "text" : "password"}
                value={token}
                onChange={(e) => setToken(e.target.value)}
                autoComplete="off"
                spellCheck={false}
              />
            </div>
            <Button variant="ghost" onClick={() => setShow((s) => !s)}>
              {show ? "Hide" : "Show"}
            </Button>
            <Button type="submit" variant="primary">
              {saved ? "Saved" : "Save token"}
            </Button>
          </form>
        </CardBody>
      </Card>
      <Card>
        <CardHeader title="Connection" />
        <CardBody>
          <KV
            items={[
              ["API base", <span className="font-mono">{API_BASE || `${window.location.origin} (proxied)`}</span>],
              ["API health", <span className="font-mono">{health.data?.status ?? (health.error ? "unreachable" : "…")}</span>],
              ["Event stream", <span className="font-mono">{stream.state}{stream.attempts ? ` (attempt ${stream.attempts})` : ""}</span>],
              ["Last event", stream.lastMessageAt ? <RelativeTime ts={new Date(stream.lastMessageAt).toISOString()} /> : "—"],
              ["Backend version", <span className="font-mono">{serverVersion ?? health.data?.version ?? "—"}</span>],
            ]}
          />
        </CardBody>
      </Card>
    </div>
  );
}
