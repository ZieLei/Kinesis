import { useCallback, useEffect, useRef, useState } from "react";
import { ImagePlus, LoaderCircle, Trash2 } from "lucide-react";

import Notice from "../ui/Notice";
import { Badge } from "../ui/Section";
import { buttonDanger, buttonPrimary, buttonQuiet, buttonSmall } from "../ui/styles";
import { formatDateTime, getErrorMessage } from "../stock/format";
import {
  MAX_SCANNER_PHOTO_BYTES,
  SCANNER_PHOTO_TYPES,
  deleteScannerPhoto,
  fetchScannerPhotos,
  scannerPhotoUrl,
  uploadScannerPhoto,
} from "../../lib/scannerApi";
import type { ScannerPhoto, ScannerProduct } from "../../types/scanner";

/**
 * The photos added from this console for one product, with upload and delete.
 * Built-in photos (from the web build) are only counted: they are not stored
 * as separate files, so they cannot be listed or removed here.
 */
export default function ProductPhotos({
  product,
  canUpload,
  uploadBlockedReason,
  onChanged,
}: {
  product: ScannerProduct;
  canUpload: boolean;
  uploadBlockedReason: string | null;
  onChanged: () => void;
}) {
  const [photos, setPhotos] = useState<ScannerPhoto[] | null>(null);
  const [error, setError] = useState("");
  const [problems, setProblems] = useState<string[]>([]);
  const [progress, setProgress] = useState<{ done: number; total: number } | null>(null);
  const [confirming, setConfirming] = useState<number | null>(null);
  const [removing, setRemoving] = useState<number | null>(null);
  const [reload, setReload] = useState(0);
  const input = useRef<HTMLInputElement>(null);

  useEffect(() => {
    const controller = new AbortController();

    fetchScannerPhotos(product.id, controller.signal)
      .then((result) => {
        setPhotos(result.items);
        setError("");
      })
      .catch((caught: unknown) => {
        if (!controller.signal.aborted) setError(getErrorMessage(caught));
      });

    return () => controller.abort();
  }, [product.id, reload]);

  const upload = useCallback(
    async (files: File[]) => {
      if (files.length === 0) return;

      const failures: string[] = [];
      let done = 0;

      setProblems([]);
      setProgress({ done: 0, total: files.length });

      for (const file of files) {
        if (!SCANNER_PHOTO_TYPES.includes(file.type)) {
          failures.push(`${file.name}: only JPEG, PNG and WebP photos are supported.`);
        } else if (file.size > MAX_SCANNER_PHOTO_BYTES) {
          failures.push(`${file.name}: a photo must be 5 MiB or smaller.`);
        } else {
          try {
            await uploadScannerPhoto(product.id, file);
          } catch (caught) {
            failures.push(`${file.name}: ${getErrorMessage(caught)}`);
          }
        }

        done += 1;
        setProgress({ done, total: files.length });
      }

      setProgress(null);
      setProblems(failures);
      setReload((n) => n + 1);
      onChanged();
    },
    [product.id, onChanged],
  );

  const remove = async (photo: ScannerPhoto) => {
    setRemoving(photo.id);
    setError("");

    try {
      await deleteScannerPhoto(photo.id);
      setConfirming(null);
      setReload((n) => n + 1);
      onChanged();
    } catch (caught) {
      setError(getErrorMessage(caught));
    } finally {
      setRemoving(null);
    }
  };

  const uploading = progress !== null;

  return (
    <div className="space-y-3 border-t border-ctp-surface0 bg-ctp-mantle/50 px-3 py-4">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <p className="text-xs text-ctp-subtext0">
          {product.baseline_photos > 0
            ? `${product.baseline_photos} built-in photo${product.baseline_photos === 1 ? "" : "s"} (part of the scanner build) `
            : "No built-in photos. "}
          {photos ? `+ ${photos.length} added here.` : ""}
        </p>

        <div className="flex items-center gap-2">
          {uploading && (
            <span role="status" className="flex items-center gap-1.5 text-xs text-ctp-subtext0">
              <LoaderCircle size={13} className="animate-spin" aria-hidden="true" />
              Adding {progress.done}/{progress.total}
            </span>
          )}

          <input
            ref={input}
            type="file"
            multiple
            accept={SCANNER_PHOTO_TYPES.join(",")}
            className="sr-only"
            aria-label={`Photos for ${product.name}`}
            onChange={(event) => {
              const files = Array.from(event.target.files ?? []);
              event.target.value = "";
              void upload(files);
            }}
          />

          <button
            type="button"
            disabled={!canUpload || uploading}
            title={uploadBlockedReason ?? undefined}
            onClick={() => input.current?.click()}
            className={`${buttonPrimary} ${buttonSmall}`}
          >
            <ImagePlus size={13} aria-hidden="true" />
            Add photos
          </button>
        </div>
      </div>

      {!canUpload && uploadBlockedReason && (
        <Notice tone="warning">{uploadBlockedReason}</Notice>
      )}

      {error && <Notice tone="danger">{error}</Notice>}

      {problems.length > 0 && (
        <Notice tone="warning" title="Some photos were not added" onDismiss={() => setProblems([])}>
          <ul className="list-disc pl-4">
            {problems.map((problem) => (
              <li key={problem}>{problem}</li>
            ))}
          </ul>
        </Notice>
      )}

      {photos && photos.length === 0 && !error && (
        <p className="text-xs text-ctp-subtext0">
          Nothing added here yet. Photos should show one item, centred, like the scanner's guide box:
          vary the angle and lighting.
        </p>
      )}

      {photos && photos.length > 0 && (
        <ul className="grid grid-cols-[repeat(auto-fill,minmax(7.5rem,1fr))] gap-3">
          {photos.map((photo) => (
            <li key={photo.id} className="min-w-0">
              <img
                src={scannerPhotoUrl(photo.id)}
                alt={`Added ${formatDateTime(photo.created_at)}`}
                loading="lazy"
                className="aspect-square w-full rounded-md border border-ctp-surface0 bg-ctp-surface0 object-cover"
              />

              <div className="mt-1 flex items-center justify-between gap-1">
                <span className="truncate text-[11px] text-ctp-subtext0" title={formatDateTime(photo.created_at)}>
                  {formatDateTime(photo.created_at)}
                </span>
                {photo.stale && <Badge tone="warning">old model</Badge>}
              </div>

              {confirming === photo.id ? (
                <div className="mt-1 flex gap-1">
                  <button
                    type="button"
                    disabled={removing === photo.id}
                    onClick={() => void remove(photo)}
                    className={`${buttonDanger} ${buttonSmall} flex-1`}
                  >
                    Delete
                  </button>
                  <button type="button" onClick={() => setConfirming(null)} className={`${buttonQuiet} ${buttonSmall}`}>
                    Keep
                  </button>
                </div>
              ) : (
                <button
                  type="button"
                  onClick={() => setConfirming(photo.id)}
                  className={`${buttonQuiet} ${buttonSmall} mt-1 w-full`}
                  aria-label={`Remove photo from ${formatDateTime(photo.created_at)}`}
                >
                  <Trash2 size={12} aria-hidden="true" />
                  Remove
                </button>
              )}
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}
