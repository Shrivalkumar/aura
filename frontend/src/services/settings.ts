/** Client-side settings persisted in localStorage under `aura.settings`. */
export type Theme = "dark" | "light";

export interface Settings {
  apiToken: string;
  theme: Theme;
}

export const SETTINGS_KEY = "aura.settings";
const DEFAULTS: Settings = { apiToken: "", theme: "dark" };

type Listener = (s: Settings) => void;
const listeners = new Set<Listener>();

export function loadSettings(): Settings {
  try {
    const raw = globalThis.localStorage?.getItem(SETTINGS_KEY);
    if (!raw) return { ...DEFAULTS };
    const parsed = JSON.parse(raw) as Partial<Settings> | null;
    return {
      apiToken: typeof parsed?.apiToken === "string" ? parsed.apiToken : "",
      theme: parsed?.theme === "light" ? "light" : "dark",
    };
  } catch {
    return { ...DEFAULTS };
  }
}

export function saveSettings(patch: Partial<Settings>): Settings {
  const next = { ...loadSettings(), ...patch };
  try {
    globalThis.localStorage?.setItem(SETTINGS_KEY, JSON.stringify(next));
  } catch {
    /* storage unavailable (private mode); keep in-memory only */
  }
  listeners.forEach((l) => l(next));
  return next;
}

export function subscribeSettings(l: Listener): () => void {
  listeners.add(l);
  return () => listeners.delete(l);
}

export function getApiToken(): string {
  return loadSettings().apiToken.trim();
}
