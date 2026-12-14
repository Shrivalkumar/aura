import { useCallback, useEffect, useState } from "react";
import { loadSettings, saveSettings, type Theme } from "../services/settings";

export function applyTheme(theme: Theme) {
  document.documentElement.classList.toggle("dark", theme === "dark");
}

export function useTheme(): [Theme, () => void] {
  const [theme, setTheme] = useState<Theme>(() => loadSettings().theme);
  useEffect(() => applyTheme(theme), [theme]);
  const toggle = useCallback(() => {
    setTheme((t) => {
      const next = t === "dark" ? "light" : "dark";
      saveSettings({ theme: next });
      return next;
    });
  }, []);
  return [theme, toggle];
}
