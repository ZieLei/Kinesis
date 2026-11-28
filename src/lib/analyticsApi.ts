

import { apiRequest } from "@/lib/api";
import { reportQueryParams, type ReportQueryInput } from "@/lib/salesApi";
import type {
  BusinessAnalyticsReport,
  InventoryValuationResponse,
  ReversalReport,
} from "@/types/analytics";

export function fetchBusinessAnalytics(
  query: ReportQueryInput,
  signal?: AbortSignal,
): Promise<BusinessAnalyticsReport> {
  return apiRequest<BusinessAnalyticsReport>(
    `/api/reports/analytics?${reportQueryParams(query).toString()}`,
    { signal },
  );
}

export function fetchInventoryValuation(
  signal?: AbortSignal,
): Promise<InventoryValuationResponse> {
  return apiRequest<InventoryValuationResponse>(
    "/api/inventory/valuation",
    { signal },
  );
}

export function fetchReversalReport(
  query: ReportQueryInput,
  signal?: AbortSignal,
): Promise<ReversalReport> {
  return apiRequest<ReversalReport>(
    `/api/reports/reversals?${reportQueryParams(query).toString()}`,
    { signal },
  );
}
