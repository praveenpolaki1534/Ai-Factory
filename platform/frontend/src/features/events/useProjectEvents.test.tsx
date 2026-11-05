import { act, renderHook } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { useProjectEvents } from "@/features/events/useProjectEvents";

class FakeEventSource {
  static readonly CONNECTING = 0;
  static readonly OPEN = 1;
  static readonly CLOSED = 2;
  static last: FakeEventSource | null = null;
  readyState = FakeEventSource.CONNECTING;
  onopen: (() => void) | null = null;
  onerror: (() => void) | null = null;
  readonly listeners = new Map<string, ((e: MessageEvent<string>) => void)[]>();

  constructor(
    readonly url: string,
    readonly init?: EventSourceInit,
  ) {
    FakeEventSource.last = this;
  }

  addEventListener(type: string, listener: (e: MessageEvent<string>) => void) {
    this.listeners.set(type, [...(this.listeners.get(type) ?? []), listener]);
  }

  removeEventListener(type: string, listener: (e: MessageEvent<string>) => void) {
    this.listeners.set(
      type,
      (this.listeners.get(type) ?? []).filter((l) => l !== listener),
    );
  }

  close() {
    this.readyState = FakeEventSource.CLOSED;
  }

  emit(type: string, data: unknown, id = "") {
    const event = new MessageEvent<string>(type, { data: JSON.stringify(data), lastEventId: id });
    for (const listener of this.listeners.get(type) ?? []) listener(event);
  }
}

afterEach(() => {
  vi.unstubAllGlobals();
});

describe("useProjectEvents", () => {
  it("tracks connection state and delivers named events", () => {
    vi.stubGlobal("EventSource", FakeEventSource);
    const seen: string[] = [];
    const { result } = renderHook(() =>
      useProjectEvents("p-1", ["document.uploaded"], (e) => seen.push(e.type)),
    );
    const source = FakeEventSource.last;
    expect(source?.url).toBe("/api/v1/projects/p-1/events");
    expect(source?.init).toEqual({ withCredentials: true });
    expect(result.current.state).toBe("connecting");

    act(() => source?.onopen?.());
    expect(result.current.state).toBe("open");

    act(() => {
      source?.emit(
        "document.uploaded",
        {
          type: "document.uploaded",
          ts: "2026-11-05T10:00:00.000Z",
          data: { filename: "prd.pdf" },
        },
        "41",
      );
    });
    expect(seen).toEqual(["document.uploaded"]);
    expect(result.current.events[0]).toMatchObject({ id: "41", data: { filename: "prd.pdf" } });

    act(() => source?.onerror?.());
    expect(result.current.state).toBe("reconnecting");

    act(() => source?.emit("reset", { reason: "access_revoked" }));
    expect(result.current.state).toBe("closed");
    expect(source?.readyState).toBe(FakeEventSource.CLOSED);
  });
});
