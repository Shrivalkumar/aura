import { useId, useRef, type KeyboardEvent, type ReactNode } from "react";
import { cn } from "../lib/cn";

export interface TabItem<K extends string> {
  key: K;
  label: ReactNode;
  count?: number;
}

/** Accessible tablist (arrow-key navigation). Render the panel yourself using `panelId(key)`. */
export function Tabs<K extends string>({
  items,
  value,
  onChange,
  className,
  ariaLabel,
}: {
  items: TabItem<K>[];
  value: K;
  onChange: (k: K) => void;
  className?: string;
  ariaLabel: string;
}) {
  const id = useId();
  const refs = useRef<Array<HTMLButtonElement | null>>([]);
  const onKey = (e: KeyboardEvent, i: number) => {
    let n = -1;
    if (e.key === "ArrowRight") n = (i + 1) % items.length;
    if (e.key === "ArrowLeft") n = (i - 1 + items.length) % items.length;
    if (n >= 0) {
      e.preventDefault();
      refs.current[n]?.focus();
      onChange(items[n]!.key);
    }
  };
  return (
    <div role="tablist" aria-label={ariaLabel} className={cn("flex items-center gap-1 border-b border-line", className)}>
      {items.map((t, i) => {
        const active = t.key === value;
        return (
          <button
            key={t.key}
            ref={(el) => {
              refs.current[i] = el;
            }}
            role="tab"
            id={`${id}-${t.key}`}
            aria-selected={active}
            tabIndex={active ? 0 : -1}
            onClick={() => onChange(t.key)}
            onKeyDown={(e) => onKey(e, i)}
            className={cn(
              "-mb-px inline-flex h-8 items-center gap-1.5 border-b-2 px-2.5 text-xs font-medium transition-colors",
              active ? "border-accent text-fg" : "border-transparent text-muted hover:text-fg",
            )}
          >
            {t.label}
            {typeof t.count === "number" && (
              <span className="rounded bg-raised px-1 font-mono text-[10px] text-muted">{t.count}</span>
            )}
          </button>
        );
      })}
    </div>
  );
}
