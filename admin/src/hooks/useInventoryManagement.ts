import { useCallback, useMemo } from "react";

import { fetchInventoryProducts } from "../lib/adminApi";
import type { InventoryListQuery, InventoryListResponse } from "../types/admin";
import { useAccumulatedList } from "./useAccumulatedList";


type InventoryMeta = Pick<InventoryListResponse, "low_stock_threshold" | "categories">;


/**
 * Server-side inventory listing that grows as the table is scrolled (the
 * server returns at most 100 products a page). Requests are debounced so
 * typing in the search box does not send a request per keystroke; the rows
 * already shown stay visible while a new search loads.
 */
export function useInventoryManagement(query: Omit<InventoryListQuery, "offset">) {
  const { search, category, status, sort, direction, limit, archived } = query;
  const pageSize = limit ?? 25;

  const fetchPage = useCallback(
    async (offset: number, signal: AbortSignal) => {
      const page = await fetchInventoryProducts(
        { search, category, status, sort, direction, limit: pageSize, offset, archived },
        signal,
      );
      return {
        items: page.items,
        total: page.total,
        meta: { low_stock_threshold: page.low_stock_threshold, categories: page.categories },
      };
    },
    [search, category, status, sort, direction, pageSize, archived],
  );

  const list = useAccumulatedList<InventoryListResponse["items"][number], InventoryMeta>({
    resetKey: JSON.stringify([search, category, status, sort, direction, pageSize, archived]),
    pageSize,
    fetchPage,
    debounceMs: 250,
    errorMessage: "Inventory could not be loaded.",
  });

  const data: InventoryListResponse | null = useMemo(
    () =>
      list.meta
        ? {
            items: list.items,
            total: list.total,
            limit: pageSize,
            offset: 0,
            low_stock_threshold: list.meta.low_stock_threshold,
            categories: list.meta.categories,
          }
        : null,
    [list.items, list.total, list.meta, pageSize],
  );

  return {
    data,
    loading: list.loading,
    refreshing: list.refreshing,
    loadingMore: list.loadingMore,
    error: list.error,
    resetKey: list.resetKey,
    hasMore: list.hasMore,
    loadMore: list.loadMore,
    refresh: list.refresh,
  };
}
