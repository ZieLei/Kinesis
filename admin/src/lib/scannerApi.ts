import { apiRequest } from "./api";

import type {
  ReembedResult,
  ScannerPhoto,
  ScannerPhotoList,
  ScannerProductList,
  ScannerStatus,
} from "../types/scanner";

const BASE = "/api/admin/ml";

export const MAX_SCANNER_PHOTO_BYTES = 5 * 1024 * 1024;
export const SCANNER_PHOTO_TYPES = ["image/jpeg", "image/png", "image/webp"];

export function scannerPhotoUrl(photoId: number): string {
  return `${BASE}/photos/${photoId}/image`;
}

export function fetchScannerStatus(signal?: AbortSignal): Promise<ScannerStatus> {
  return apiRequest<ScannerStatus>(`${BASE}/status`, { cache: "no-store", signal });
}

export function fetchScannerProducts(signal?: AbortSignal): Promise<ScannerProductList> {
  return apiRequest<ScannerProductList>(`${BASE}/products`, { cache: "no-store", signal });
}

export function fetchScannerPhotos(productId: number, signal?: AbortSignal): Promise<ScannerPhotoList> {
  return apiRequest<ScannerPhotoList>(`${BASE}/products/${productId}/photos`, { cache: "no-store", signal });
}

export function uploadScannerPhoto(productId: number, file: File): Promise<ScannerPhoto> {
  const body = new FormData();
  body.append("file", file);

  return apiRequest<ScannerPhoto>(`${BASE}/products/${productId}/photos`, { method: "POST", body });
}

export function deleteScannerPhoto(photoId: number): Promise<void> {
  return apiRequest<void>(`${BASE}/photos/${photoId}`, { method: "DELETE" });
}

export function reembedScannerPhotos(): Promise<ReembedResult> {
  return apiRequest<ReembedResult>(`${BASE}/reembed`, { method: "POST" });
}
