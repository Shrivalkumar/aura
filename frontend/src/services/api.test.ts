import { describe, expect, it, vi } from "vitest";
import { api, ApiError, buildUrl, errorMessage, request, wsUrl } from "./api";
import { saveSettings } from "./settings";
import { apiError, json, mockFetch, networkDown } from "../test/utils";

describe("api client", () => {
  it("parses the contract error envelope", async () => {
    mockFetch({ "POST /api/tasks": apiError(403, "permission_denied", "Kill switch engaged") });
    const err = await api.createTask({ objective: "x" }).catch((e: unknown) => e);
    expect(err).toBeInstanceOf(ApiError);
    const e = err as ApiError;
    expect(e.status).toBe(403);
    expect(e.code).toBe("permission_denied");
    expect(e.message).toBe("Kill switch engaged");
    expect(e.isAuth).toBe(true);
  });

  it("maps network failures to status 0 / network_error", async () => {
    networkDown();
    const e = (await api.systemStatus().catch((x: unknown) => x)) as ApiError;
    expect(e.status).toBe(0);
    expect(e.code).toBe("network_error");
    expect(e.isNetwork).toBe(true);
    expect(errorMessage(e)).toMatch(/Cannot reach/);
  });

  it("tolerates non-JSON error bodies and FastAPI {detail}", async () => {
    mockFetch({
      "/api/tools": new Response("Bad gateway", { status: 502, statusText: "Bad Gateway" }),
      "/api/skills": json({ detail: [{ loc: ["body"], msg: "field required" }] }, 422),
    });
    const a = (await api.listTools().catch((x: unknown) => x)) as ApiError;
    expect(a.status).toBe(502);
    expect(a.code).toBe("http_error");
    expect(a.message).toContain("502");
    const b = (await api.listSkills().catch((x: unknown) => x)) as ApiError;
    expect(b.code).toBe("validation_error");
    expect(b.message).toContain("field required");
  });

  it("rejects invalid JSON success bodies", async () => {
    mockFetch({ "/api/health": new Response("<html>", { status: 200 }) });
    const e = (await api.health().catch((x: unknown) => x)) as ApiError;
    expect(e.code).toBe("invalid_response");
  });

  it("returns undefined for 204", async () => {
    mockFetch({ "DELETE /api/memory/m1": new Response(null, { status: 204 }) });
    await expect(api.deleteMemory("m1")).resolves.toBeUndefined();
  });

  it("times out", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn((_u: string, init: RequestInit) => new Promise((_r, rej) => init.signal?.addEventListener("abort", () => rej(new DOMException("aborted", "AbortError"))))),
    );
    const e = (await request("/api/health", { timeoutMs: 10 }).catch((x: unknown) => x)) as ApiError;
    expect(e.code).toBe("timeout");
  });

  it("sends the bearer token from settings and JSON body", async () => {
    saveSettings({ apiToken: "secret-tok" });
    const f = mockFetch({ "POST /api/approvals/a1/decide": { id: "a1" } });
    await api.decideApproval("a1", false, "nope");
    const [, init] = f.mock.calls[0]!;
    expect((init!.headers as Record<string, string>).Authorization).toBe("Bearer secret-tok");
    expect(JSON.parse(init!.body as string)).toEqual({ approved: false, note: "nope" });
  });

  it("omits empty query params and the auth header when no token", async () => {
    expect(buildUrl("/api/tasks", { status: "", limit: 50, offset: undefined })).toBe("/api/tasks?limit=50");
    const f = mockFetch({ "/api/tasks": { items: [], total: 0 } });
    await api.listTasks();
    const [url, init] = f.mock.calls[0]!;
    expect(String(url)).toBe("/api/tasks?limit=50&offset=0");
    expect((init!.headers as Record<string, string>).Authorization).toBeUndefined();
  });

  it("builds the websocket URL with token", () => {
    expect(wsUrl({ protocol: "http:", host: "localhost:5173" })).toBe("ws://localhost:5173/api/ws");
    saveSettings({ apiToken: "a b" });
    expect(wsUrl({ protocol: "https:", host: "aura.local" })).toBe("wss://aura.local/api/ws?token=a%20b");
  });
});
