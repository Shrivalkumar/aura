import { act, renderHook } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { backoffDelay, useEventStream } from "./useEventStream";
import { FakeWebSocket } from "../test/utils";

const WS = FakeWebSocket as unknown as typeof WebSocket;

describe("useEventStream", () => {
  beforeEach(() => {
    vi.useFakeTimers();
    FakeWebSocket.reset();
  });
  afterEach(() => vi.useRealTimers());

  it("delivers parsed events and reports open state", () => {
    const onEvent = vi.fn();
    const { result } = renderHook(() => useEventStream({ url: () => "ws://x/api/ws", onEvent, WebSocketImpl: WS }));
    expect(result.current.state).toBe("connecting");
    act(() => FakeWebSocket.last().open());
    expect(result.current.state).toBe("open");
    act(() => FakeWebSocket.last().emit({ seq: 1, type: "task.status", task_id: "t", ts: "x", data: { status: "running" } }));
    expect(onEvent).toHaveBeenCalledWith(expect.objectContaining({ type: "task.status" }));
    act(() => FakeWebSocket.last().emit({ type: "pong" }));
    expect(onEvent).toHaveBeenCalledTimes(1);
  });

  it("reconnects with backoff after the socket drops", () => {
    const { result } = renderHook(() =>
      useEventStream({ url: () => "ws://x", onEvent: () => {}, WebSocketImpl: WS, baseDelayMs: 100, maxDelayMs: 1000 }),
    );
    act(() => FakeWebSocket.last().open());
    act(() => FakeWebSocket.last().drop());
    expect(result.current.state).toBe("reconnecting");
    expect(FakeWebSocket.instances).toHaveLength(1);
    act(() => vi.advanceTimersByTime(100));
    expect(FakeWebSocket.instances).toHaveLength(2);
    // second failure waits longer
    act(() => FakeWebSocket.last().drop());
    act(() => vi.advanceTimersByTime(99));
    expect(FakeWebSocket.instances).toHaveLength(2);
    act(() => vi.advanceTimersByTime(200));
    expect(FakeWebSocket.instances).toHaveLength(3);
    act(() => FakeWebSocket.last().open());
    expect(result.current).toMatchObject({ state: "open", attempts: 0 });
  });

  it("sends ping and closes stale connections", () => {
    renderHook(() =>
      useEventStream({ url: () => "ws://x", onEvent: () => {}, WebSocketImpl: WS, pingIntervalMs: 1000, staleAfterMs: 2500 }),
    );
    const ws = FakeWebSocket.last();
    act(() => ws.open());
    act(() => vi.advanceTimersByTime(1000));
    expect(ws.sent).toContain(JSON.stringify({ type: "ping" }));
    act(() => vi.advanceTimersByTime(2000)); // > staleAfter with no traffic
    expect(ws.readyState).toBe(3);
  });

  it("closes the socket on unmount without reconnecting", () => {
    const { unmount } = renderHook(() => useEventStream({ url: () => "ws://x", onEvent: () => {}, WebSocketImpl: WS }));
    act(() => FakeWebSocket.last().open());
    unmount();
    act(() => vi.advanceTimersByTime(60_000));
    expect(FakeWebSocket.instances).toHaveLength(1);
  });

  it("backoff is capped and jittered", () => {
    expect(backoffDelay(0, 500, 30_000, () => 0)).toBe(250);
    expect(backoffDelay(0, 500, 30_000, () => 1)).toBe(500);
    expect(backoffDelay(20, 500, 30_000, () => 1)).toBe(30_000);
  });
});
