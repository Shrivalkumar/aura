import type { Tone } from "../../components/Badge";
import type { DesktopAvailability } from "../../types/api";

export interface DesktopSummary {
  tone: Tone;
  value: string;
  /** What the user must do to enable more desktop capability, most important first. */
  hints: string[];
}

const INPUT_CAPS = ["click", "type", "keys"];

function appName(path: string | null | undefined): string {
  if (!path) return "the terminal/app running AURA";
  const base = path.split("/").pop() ?? path;
  return base.replace(/\.app$/, "");
}

/** Turns the backend's desktop status into a short label and actionable hints (macOS permissions, opt-in). */
export function summarizeDesktop(d: DesktopAvailability | undefined | null): DesktopSummary {
  if (!d) return { tone: "neutral", value: "unknown", hints: [] };
  if (!d.available) return { tone: "neutral", value: d.detail || "unavailable", hints: [] };
  const caps = Array.isArray(d.capabilities) ? d.capabilities : [];
  const canInput = INPUT_CAPS.every((c) => caps.includes(c));
  if (d.platform !== "macos") {
    return { tone: "ok", value: canInput ? "available (input)" : "available (read-only)", hints: [] };
  }
  const who = appName(d.responsible_app);
  const hints: string[] = [];
  if (d.accessibility === false) {
    hints.push(`Grant Accessibility to ${who}: System Settings → Privacy & Security → Accessibility, then restart AURA.`);
  }
  if (d.screen_recording === false) {
    hints.push(`Grant Screen Recording to ${who}: System Settings → Privacy & Security → Screen Recording, then restart AURA.`);
  }
  if (!d.host_control && !d.sandboxed) {
    hints.push("Input is off: set AURA_DESKTOP_HOST_CONTROL=true in .env and restart to let AURA operate this Mac.");
  }
  if (canInput) {
    return { tone: hints.length ? "warn" : "ok", value: d.screen_recording === false ? "control (no screenshots)" : "full control", hints };
  }
  return { tone: "warn", value: "observe only", hints };
}
