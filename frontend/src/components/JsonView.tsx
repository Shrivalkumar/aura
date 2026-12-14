import { useState } from "react";
import { ChevronDown, ChevronRight, Copy, Check } from "lucide-react";
import { cn } from "../lib/cn";

function safeStringify(value: unknown): string {
  try {
    const s = JSON.stringify(value, null, 2);
    return s === undefined ? String(value) : s;
  } catch {
    return String(value);
  }
}

/** Pretty JSON block with optional collapse and copy. */
export function JsonView({
  value,
  label,
  collapsible = false,
  defaultOpen = true,
  maxHeight = 320,
  className,
}: {
  value: unknown;
  label?: string;
  collapsible?: boolean;
  defaultOpen?: boolean;
  maxHeight?: number;
  className?: string;
}) {
  const [open, setOpen] = useState(defaultOpen || !collapsible);
  const [copied, setCopied] = useState(false);
  const text = safeStringify(value);
  const empty = value === null || value === undefined || (typeof value === "object" && Object.keys(value as object).length === 0);

  const copy = async () => {
    try {
      await navigator.clipboard.writeText(text);
      setCopied(true);
      setTimeout(() => setCopied(false), 1200);
    } catch {
      /* clipboard unavailable */
    }
  };

  return (
    <div className={cn("min-w-0", className)}>
      {(label || collapsible) && (
        <div className="mb-1 flex items-center justify-between">
          {collapsible ? (
            <button
              type="button"
              onClick={() => setOpen((o) => !o)}
              aria-expanded={open}
              className="inline-flex items-center gap-1 text-xs text-muted hover:text-fg"
            >
              {open ? <ChevronDown className="size-3.5" /> : <ChevronRight className="size-3.5" />}
              {label ?? "JSON"}
              {empty && <span className="text-subtle">(empty)</span>}
            </button>
          ) : (
            <span className="text-xs text-muted">{label}</span>
          )}
          {open && !empty && (
            <button type="button" onClick={copy} className="text-subtle hover:text-fg" aria-label={`Copy ${label ?? "JSON"}`}>
              {copied ? <Check className="size-3.5" /> : <Copy className="size-3.5" />}
            </button>
          )}
        </div>
      )}
      {open && (
        <pre
          className="overflow-auto rounded-md border border-line bg-sunken p-2.5 font-mono text-[11.5px] leading-relaxed text-fg"
          style={{ maxHeight }}
        >
          {empty ? <span className="text-subtle">{value === null || value === undefined ? "null" : text}</span> : text}
        </pre>
      )}
    </div>
  );
}
