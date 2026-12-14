import type { ReactNode } from "react";
import { AlertTriangle, Inbox, LoaderCircle, Lock, WifiOff } from "lucide-react";
import { Button } from "./Button";
import { errorMessage, isApiError } from "../services/api";
import { cn } from "../lib/cn";

export function EmptyState({
  title,
  description,
  action,
  icon,
  className,
}: {
  title: string;
  description?: ReactNode;
  action?: ReactNode;
  icon?: ReactNode;
  className?: string;
}) {
  return (
    <div className={cn("flex flex-col items-center justify-center px-6 py-10 text-center", className)}>
      <div className="mb-3 text-subtle">{icon ?? <Inbox className="size-6" aria-hidden />}</div>
      <p className="text-[13px] font-medium text-fg">{title}</p>
      {description && <p className="mt-1 max-w-sm text-xs text-muted">{description}</p>}
      {action && <div className="mt-4">{action}</div>}
    </div>
  );
}

export function ErrorState({
  error,
  title,
  onRetry,
  compact,
  className,
}: {
  error: unknown;
  title?: string;
  onRetry?: () => void;
  compact?: boolean;
  className?: string;
}) {
  const api = isApiError(error) ? error : null;
  const Icon = api?.isNetwork ? WifiOff : api?.isAuth ? Lock : AlertTriangle;
  const heading =
    title ??
    (api?.isNetwork
      ? "Backend unreachable"
      : api?.isAuth
        ? "Not authorized"
        : api?.isNotFound
          ? "Not available"
          : "Request failed");
  const hint = api?.isAuth
    ? "Set an API token in Settings if the backend has AURA_API_TOKEN configured."
    : api?.isNotFound
      ? "This endpoint or resource is not available on the connected backend."
      : null;
  return (
    <div
      role="alert"
      className={cn(
        compact ? "flex items-start gap-2 rounded-md border border-danger/30 bg-danger-soft px-3 py-2" : "flex flex-col items-center px-6 py-10 text-center",
        className,
      )}
    >
      <Icon className={cn("shrink-0 text-danger", compact ? "mt-0.5 size-3.5" : "mb-3 size-6")} aria-hidden />
      <div className={cn(compact ? "min-w-0 flex-1" : "")}>
        <p className={cn("font-medium text-fg", compact ? "text-xs" : "text-[13px]")}>{heading}</p>
        <p className={cn("text-muted break-words", compact ? "text-xs" : "mt-1 max-w-md text-xs")}>
          {errorMessage(error)}
          {api && api.code && api.code !== "http_error" && (
            <span className="ml-1 font-mono text-subtle">[{api.code}]</span>
          )}
        </p>
        {hint && <p className="mt-1 text-xs text-subtle">{hint}</p>}
      </div>
      {onRetry && (
        <Button size="sm" variant="secondary" onClick={onRetry} className={compact ? "" : "mt-4"}>
          Retry
        </Button>
      )}
    </div>
  );
}

export function LoadingState({ label = "Loading…", className }: { label?: string; className?: string }) {
  return (
    <div className={cn("flex items-center justify-center gap-2 py-10 text-xs text-muted", className)} role="status">
      <LoaderCircle className="size-4 animate-spin" aria-hidden />
      {label}
    </div>
  );
}

/** Standard query-state switch: loading -> error -> empty -> content. */
export function QueryState<T>({
  query,
  isEmpty,
  empty,
  children,
  loadingLabel,
}: {
  query: { data: T | undefined; error: unknown; isLoading: boolean; refetch: () => unknown };
  isEmpty?: (d: T) => boolean;
  empty?: ReactNode;
  children: (d: T) => ReactNode;
  loadingLabel?: string;
}) {
  if (query.isLoading) return <LoadingState label={loadingLabel} />;
  if (query.error && query.data === undefined) return <ErrorState error={query.error} onRetry={() => void query.refetch()} />;
  if (query.data === undefined || query.data === null) return <>{empty ?? <EmptyState title="No data" />}</>;
  if (isEmpty?.(query.data)) return <>{empty ?? <EmptyState title="Nothing here yet" />}</>;
  return <>{children(query.data)}</>;
}
