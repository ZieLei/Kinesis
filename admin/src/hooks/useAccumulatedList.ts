import { useCallback, useEffect, useRef, useState } from "react";

export type ListPage<T, M> = {
  items: T[];
  /** Rows on the server that match, across all pages. */
  total: number;
  /** Anything else the response carries (counts, categories...). */
  meta: M;
};

/**
 * A server list that grows as the user scrolls: page one first, then
 * `loadMore()` appends the next page. A change of `resetKey` (search, filter,
 * sort) starts again from page one; `refresh()` reloads every page already
 * loaded, so an edit does not send the table back to the top.
 */
export function useAccumulatedList<T, M>({
  resetKey,
  pageSize,
  fetchPage,
  debounceMs = 0,
  errorMessage = "The list could not be loaded.",
}: {
  resetKey: string;
  pageSize: number;
  fetchPage: (offset: number, signal: AbortSignal) => Promise<ListPage<T, M>>;
  debounceMs?: number;
  errorMessage?: string;
}) {
  const [list, setList] = useState<{ items: T[]; total: number; meta: M | null }>({
    items: [],
    total: 0,
    meta: null,
  });
  const [loading, setLoading] = useState(true);
  const [refreshing, setRefreshing] = useState(false);
  const [loadingMore, setLoadingMore] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [refreshKey, setRefreshKey] = useState(0);

  const fetchRef = useRef(fetchPage);
  const pagesRef = useRef(1);
  const keyRef = useRef(resetKey);
  const runRef = useRef(0);
  const controllerRef = useRef<AbortController | null>(null);
  const loadingMoreRef = useRef(false);

  useEffect(() => {
    fetchRef.current = fetchPage;
  });

  useEffect(() => {
    if (keyRef.current !== resetKey) {
      keyRef.current = resetKey;
      pagesRef.current = 1;
    }

    const run = ++runRef.current;
    const controller = new AbortController();
    controllerRef.current = controller;
    loadingMoreRef.current = false;
    setLoadingMore(false);

    const timer = window.setTimeout(async () => {
      setRefreshing(true);

      try {
        const pages = await Promise.all(
          Array.from({ length: pagesRef.current }, (_, index) =>
            fetchRef.current(index * pageSize, controller.signal),
          ),
        );

        if (runRef.current !== run) return;

        const last = pages[pages.length - 1];
        setList({ items: pages.flatMap((page) => page.items), total: last.total, meta: last.meta });
        setError(null);
      } catch (caught) {
        if (runRef.current === run && !controller.signal.aborted) {
          setError(caught instanceof Error ? caught.message : errorMessage);
        }
      } finally {
        if (runRef.current === run) {
          setLoading(false);
          setRefreshing(false);
        }
      }
    }, debounceMs);

    return () => {
      window.clearTimeout(timer);
      controller.abort();
    };
  }, [resetKey, refreshKey, pageSize, debounceMs, errorMessage]);

  const hasMore = list.items.length < list.total;

  const loadMore = useCallback(async () => {
    const controller = controllerRef.current;
    if (!controller || loadingMoreRef.current || !hasMore) return;

    const run = runRef.current;
    loadingMoreRef.current = true;
    setLoadingMore(true);

    try {
      const page = await fetchRef.current(pagesRef.current * pageSize, controller.signal);
      if (runRef.current !== run) return;

      pagesRef.current += 1;
      setList((current) => ({
        items: [...current.items, ...page.items],
        total: page.total,
        meta: page.meta,
      }));
    } catch (caught) {
      if (runRef.current === run && !controller.signal.aborted) {
        setError(caught instanceof Error ? caught.message : errorMessage);
      }
    } finally {
      if (runRef.current === run) {
        loadingMoreRef.current = false;
        setLoadingMore(false);
      }
    }
  }, [hasMore, pageSize, errorMessage]);

  const refresh = useCallback(() => setRefreshKey((key) => key + 1), []);

  return {
    items: list.items,
    total: list.total,
    meta: list.meta,
    /** Give it to ScrollTable's resetToken. */
    resetKey,
    loading,
    refreshing,
    loadingMore,
    error,
    hasMore,
    loadMore,
    refresh,
  };
}
