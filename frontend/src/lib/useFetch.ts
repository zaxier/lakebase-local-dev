import { useEffect, useRef, useState } from 'react';
import { ApiError, api } from './api';

interface CacheEntry<T = unknown> {
  data: T;
  fetchedAt: number;
}

interface FetchState<T> {
  path: string | null;
  key: string | null;
  data: T | null;
  error: string | null;
  status: number | null;
}

const STALE_MS = 5_000;
const responseCache = new Map<string, CacheEntry>();
const inflight = new Map<string, Promise<unknown>>();
let cacheEpoch = 0;

function fetchAndCache<T>(path: string): Promise<T> {
  const existing = inflight.get(path) as Promise<T> | undefined;
  if (existing) return existing;

  const startEpoch = cacheEpoch;
  const promise = api<T>(path).then(
    (data) => {
      if (inflight.get(path) === promise) inflight.delete(path);
      // Do not repopulate the cache if a mutation invalidated it while this request was in flight.
      if (cacheEpoch === startEpoch) {
        responseCache.set(path, { data, fetchedAt: Date.now() });
      }
      return data;
    },
    (err) => {
      if (inflight.get(path) === promise) inflight.delete(path);
      throw err;
    },
  );
  inflight.set(path, promise);
  return promise;
}

/** Warm the cache ahead of navigation (e.g. on link hover/focus). Best-effort; ignores errors. */
export function prefetch(path: string): void {
  const cached = responseCache.get(path);
  if (cached && Date.now() - cached.fetchedAt < STALE_MS) return;
  void fetchAndCache(path).catch(() => undefined);
}

/** Drop cached and in-flight entries matching `prefix` (or everything when omitted) after a mutation. */
export function invalidateFetchCache(prefix?: string): void {
  cacheEpoch += 1;
  if (!prefix) {
    responseCache.clear();
    inflight.clear();
    return;
  }
  for (const key of responseCache.keys()) {
    if (key.startsWith(prefix)) responseCache.delete(key);
  }
  for (const key of inflight.keys()) {
    if (key.startsWith(prefix)) inflight.delete(key);
  }
}

/**
 * Fetch JSON for a component with stale-while-revalidate caching and request deduplication.
 * Cached responses render immediately on navigation (no skeleton flash) and silently
 * revalidate in the background; `reload()` forces a fresh network fetch for that call only.
 */
export function useFetch<T>(path: string) {
  const [version, setVersion] = useState(0);
  const forceVersionRef = useRef<number | null>(null);
  const key = `${path}#${version}`;
  const cachedEntry = responseCache.get(path) as CacheEntry<T> | undefined;

  const [state, setState] = useState<FetchState<T>>(() =>
    cachedEntry
      ? { path, key, data: cachedEntry.data, error: null, status: null }
      : { path: null, key: null, data: null, error: null, status: null },
  );

  useEffect(() => {
    let cancelled = false;
    const force = forceVersionRef.current === version;
    if (force) forceVersionRef.current = null;
    const entry = responseCache.get(path) as CacheEntry<T> | undefined;

    if (entry && !force) {
      setState({ path, key, data: entry.data, error: null, status: null });
      if (Date.now() - entry.fetchedAt < STALE_MS) {
        return () => {
          cancelled = true;
        };
      }
    }

    fetchAndCache<T>(path).then(
      (data) => !cancelled && setState({ path, key, data, error: null, status: null }),
      (e: Error) =>
        !cancelled &&
        setState((prev) => ({
          path,
          key,
          data: prev.path === path ? prev.data : null,
          error: e.message,
          status: e instanceof ApiError ? e.status : null,
        })),
    );
    return () => {
      cancelled = true;
    };
  }, [path, key]);

  const current = state.path === path;
  const data = current ? state.data : cachedEntry?.data ?? null;
  return {
    data,
    error: current ? state.error : null,
    errorStatus: current ? state.status : null,
    loading: data === null && state.key !== key,
    reload: () => {
      cacheEpoch += 1;
      responseCache.delete(path);
      inflight.delete(path);
      setVersion((v) => {
        const next = v + 1;
        forceVersionRef.current = next;
        return next;
      });
    },
  };
}
