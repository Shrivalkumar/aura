import type { ReactElement } from "react";
import { render } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router";
import { QueryClient } from "@tanstack/react-query";
import { vi } from "vitest";
import { Providers } from "../App";

export function testQueryClient() {
  return new QueryClient({
    defaultOptions: { queries: { retry: false, refetchInterval: false, staleTime: Infinity }, mutations: { retry: false } },
  });
}

/** Minimal controllable WebSocket double. */
export class FakeWebSocket {
  static instances: FakeWebSocket[] = [];
  static reset() {
    FakeWebSocket.instances = [];
  }
  static last(): FakeWebSocket {
    const ws = FakeWebSocket.instances[FakeWebSocket.instances.length - 1];
    if (!ws) throw new Error("no websocket created");
    return ws;
  }
  url: string;
  readyState = 0;
  sent: string[] = [];
  onopen: ((e: Event) => void) | null = null;
  onmessage: ((e: MessageEvent) => void) | null = null;
  onclose: ((e: CloseEvent) => void) | null = null;
  onerror: ((e: Event) => void) | null = null;
  constructor(url: string) {
    this.url = url;
    FakeWebSocket.instances.push(this);
  }
  send(data: string) {
    this.sent.push(data);
  }
  close() {
    this.readyState = 3;
    this.onclose?.({} as CloseEvent);
  }
  open() {
    this.readyState = 1;
    this.onopen?.({} as Event);
  }
  emit(obj: unknown) {
    this.onmessage?.({ data: JSON.stringify(obj) } as MessageEvent);
  }
  drop() {
    this.readyState = 3;
    this.onclose?.({} as CloseEvent);
  }
}

type Handler = (init: RequestInit | undefined, url: URL) => unknown;
export type RouteMap = Record<string, Handler | unknown>;

export function json(body: unknown, status = 200): Response {
  return new Response(body === undefined ? null : JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

export function apiError(status: number, code: string, message: string): Response {
  return json({ error: { code, message, details: {} } }, status);
}

/**
 * Install a fetch mock. Keys are "METHOD /path" or "/path" (GET). Values are a body,
 * a Response, or a function returning either. Unmatched requests return 404 envelope.
 */
export function mockFetch(routes: RouteMap) {
  const fn = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = new URL(typeof input === "string" ? input : input instanceof URL ? input.href : input.url, "http://localhost");
    const method = (init?.method ?? "GET").toUpperCase();
    const key = `${method} ${url.pathname}`;
    const h = key in routes ? routes[key] : method === "GET" && url.pathname in routes ? routes[url.pathname] : undefined;
    if (h === undefined) return apiError(404, "not_found", `No mock for ${key}`);
    const out = typeof h === "function" ? await (h as Handler)(init, url) : h;
    if (out instanceof Response) return out;
    if (out instanceof Error) throw out;
    return json(out);
  });
  vi.stubGlobal("fetch", fn);
  return fn;
}

export function networkDown() {
  const fn = vi.fn(async () => {
    throw new TypeError("Failed to fetch");
  });
  vi.stubGlobal("fetch", fn);
  return fn;
}

export function renderApp(
  ui: ReactElement,
  { route = "/", path = "*", ws }: { route?: string; path?: string; ws?: boolean } = {},
) {
  const client = testQueryClient();
  const result = render(
    <Providers client={client} streamEnabled={!!ws} WebSocketImpl={ws ? (FakeWebSocket as unknown as typeof WebSocket) : undefined}>
      <MemoryRouter initialEntries={[route]}>
        <Routes>
          <Route path={path} element={ui} />
        </Routes>
      </MemoryRouter>
    </Providers>,
  );
  return { ...result, client };
}
