import { useEffect, useRef, useState } from "react";
import { parseEvent } from "../lib/eventMerge";
import type { ServerEvent } from "../types/api";

export type ConnectionState = "connecting" | "open" | "reconnecting" | "closed";

export interface EventStreamOptions {
  /** Build the URL at connect time (so token changes are picked up on reconnect). */
  url: () => string;
  onEvent: (ev: ServerEvent) => void;
  enabled?: boolean;
  pingIntervalMs?: number;
  /** Close and reconnect if nothing (event or pong) was received for this long. */
  staleAfterMs?: number;
  baseDelayMs?: number;
  maxDelayMs?: number;
  /** Injectable for tests. */
  WebSocketImpl?: typeof WebSocket;
  /** Change this value to force a reconnect (e.g. after the API token changes). */
  reconnectKey?: unknown;
}

export interface EventStreamState {
  state: ConnectionState;
  attempts: number;
  lastMessageAt: number | null;
  nextRetryAt: number | null;
}

/** Exponential backoff with full jitter, capped. */
export function backoffDelay(attempt: number, base = 500, max = 30_000, rand: () => number = Math.random): number {
  const exp = Math.min(max, base * 2 ** Math.max(0, attempt));
  return Math.round(exp / 2 + rand() * (exp / 2));
}

/**
 * Single WebSocket connection with auto-reconnect (exponential backoff + jitter),
 * application-level ping (`{"type":"ping"}`) and stale-connection detection.
 */
export function useEventStream(opts: EventStreamOptions): EventStreamState {
  const {
    enabled = true,
    pingIntervalMs = 20_000,
    staleAfterMs = 50_000,
    baseDelayMs = 500,
    maxDelayMs = 30_000,
    reconnectKey,
  } = opts;
  const optsRef = useRef(opts);
  optsRef.current = opts;

  const [status, setStatus] = useState<EventStreamState>({
    state: enabled ? "connecting" : "closed",
    attempts: 0,
    lastMessageAt: null,
    nextRetryAt: null,
  });

  useEffect(() => {
    if (!enabled) {
      setStatus((s) => ({ ...s, state: "closed", nextRetryAt: null }));
      return;
    }
    let disposed = false;
    let ws: WebSocket | null = null;
    let attempts = 0;
    let retryTimer: ReturnType<typeof setTimeout> | undefined;
    let pingTimer: ReturnType<typeof setInterval> | undefined;
    let lastRx = Date.now();

    const clearTimers = () => {
      if (retryTimer) clearTimeout(retryTimer);
      if (pingTimer) clearInterval(pingTimer);
      retryTimer = undefined;
      pingTimer = undefined;
    };

    const scheduleReconnect = () => {
      if (disposed) return;
      clearTimers();
      const delay = backoffDelay(attempts, baseDelayMs, maxDelayMs);
      attempts += 1;
      setStatus((s) => ({ ...s, state: "reconnecting", attempts, nextRetryAt: Date.now() + delay }));
      retryTimer = setTimeout(connect, delay);
    };

    function connect() {
      if (disposed) return;
      const Impl = optsRef.current.WebSocketImpl ?? globalThis.WebSocket;
      if (!Impl) {
        setStatus((s) => ({ ...s, state: "closed" }));
        return;
      }
      setStatus((s) => ({ ...s, state: attempts === 0 ? "connecting" : "reconnecting", nextRetryAt: null }));
      let sock: WebSocket;
      try {
        sock = new Impl(optsRef.current.url());
      } catch {
        scheduleReconnect();
        return;
      }
      ws = sock;

      sock.onopen = () => {
        if (disposed) return;
        attempts = 0;
        lastRx = Date.now();
        setStatus({ state: "open", attempts: 0, lastMessageAt: lastRx, nextRetryAt: null });
        pingTimer = setInterval(() => {
          if (sock.readyState !== 1) return;
          if (Date.now() - lastRx > staleAfterMs) {
            // No traffic, not even pong: assume a half-open connection.
            try {
              sock.close();
            } catch {
              /* ignore */
            }
            return;
          }
          try {
            sock.send(JSON.stringify({ type: "ping" }));
          } catch {
            /* ignore */
          }
        }, pingIntervalMs);
      };

      sock.onmessage = (msg: MessageEvent) => {
        if (disposed) return;
        lastRx = Date.now();
        setStatus((s) => (s.state === "open" ? { ...s, lastMessageAt: lastRx } : s));
        const ev = parseEvent(msg.data);
        if (ev) {
          try {
            optsRef.current.onEvent(ev);
          } catch (e) {
            console.error("[aura] event handler failed", e);
          }
        }
      };

      sock.onerror = () => {
        /* onclose follows and handles reconnect */
      };

      sock.onclose = () => {
        if (ws === sock) ws = null;
        if (disposed) return;
        scheduleReconnect();
      };
    }

    connect();

    return () => {
      disposed = true;
      clearTimers();
      if (ws) {
        ws.onclose = null;
        ws.onmessage = null;
        ws.onopen = null;
        ws.onerror = null;
        try {
          ws.close();
        } catch {
          /* ignore */
        }
      }
    };
  }, [enabled, pingIntervalMs, staleAfterMs, baseDelayMs, maxDelayMs, reconnectKey]);

  return status;
}
