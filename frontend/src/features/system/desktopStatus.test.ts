import { describe, expect, it } from "vitest";
import { summarizeDesktop } from "./desktopStatus";

const base = { available: true, detail: "", platform: "macos", sandboxed: false, responsible_app: "/Applications/iTerm.app" };

describe("summarizeDesktop", () => {
  it("explains missing macOS permissions and the opt-in", () => {
    const s = summarizeDesktop({ ...base, capabilities: ["active_window", "windows"], accessibility: false, screen_recording: false, host_control: false });
    expect(s.value).toBe("observe only");
    expect(s.tone).toBe("warn");
    expect(s.hints[0]).toContain("Accessibility to iTerm");
    expect(s.hints[1]).toContain("Screen Recording");
    expect(s.hints[2]).toContain("AURA_DESKTOP_HOST_CONTROL=true");
  });

  it("reports full control when everything is granted", () => {
    const s = summarizeDesktop({
      ...base,
      capabilities: ["accessibility", "screenshot", "click", "type", "keys", "scroll", "drag"],
      accessibility: true,
      screen_recording: true,
      host_control: true,
    });
    expect(s).toEqual({ tone: "ok", value: "full control", hints: [] });
  });

  it("handles non-mac and unavailable hosts", () => {
    expect(summarizeDesktop({ available: false, detail: "no X11 DISPLAY" }).value).toBe("no X11 DISPLAY");
    expect(summarizeDesktop({ available: true, detail: "", capabilities: ["screenshot"] }).value).toBe("available (read-only)");
    expect(summarizeDesktop(undefined).value).toBe("unknown");
  });
});
