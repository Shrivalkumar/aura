import { useEffect, useState } from "react";
import { api } from "../services/api";

const cache = new Map<string, string>();
const MAX_CACHE = 40;

/**
 * Screenshots are fetched as blobs (so the bearer token can be sent) and exposed
 * as object URLs. A small LRU keeps before/after toggling instant.
 */
export function useScreenshot(id: string | null | undefined): { url: string | null; error: unknown; loading: boolean } {
  const [state, setState] = useState<{ url: string | null; error: unknown; loading: boolean }>(() => ({
    url: id ? (cache.get(id) ?? null) : null,
    error: null,
    loading: !!id && !cache.has(id),
  }));

  useEffect(() => {
    if (!id) {
      setState({ url: null, error: null, loading: false });
      return;
    }
    const hit = cache.get(id);
    if (hit) {
      setState({ url: hit, error: null, loading: false });
      return;
    }
    const ctrl = new AbortController();
    setState((s) => ({ url: s.url, error: null, loading: true }));
    api
      .screenshot(id, ctrl.signal)
      .then((blob) => {
        if (ctrl.signal.aborted) return;
        if (!(blob instanceof Blob)) throw new Error("Screenshot response was not an image");
        const url = URL.createObjectURL(blob);
        cache.set(id, url);
        if (cache.size > MAX_CACHE) {
          const oldest = cache.keys().next().value as string;
          const u = cache.get(oldest);
          cache.delete(oldest);
          if (u) URL.revokeObjectURL(u);
        }
        setState({ url, error: null, loading: false });
      })
      .catch((e: unknown) => {
        if (ctrl.signal.aborted) return;
        setState({ url: null, error: e, loading: false });
      });
    return () => ctrl.abort();
  }, [id]);

  return state;
}
