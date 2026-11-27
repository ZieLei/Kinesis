export type ScannerStatus = {
  engine: { available: boolean; detail: string | null };
  model: {
    present: boolean;
    sha256: string | null;
    size_bytes: number | null;
    backbone: string | null;
    input_size: number | null;
    dimension: number | null;
    min_score: number | null;
  };
  baseline: { photos: number; products: number };
  added: { photos: number; products: number; stale: number };
};

export type ScannerProduct = {
  id: number;
  name: string;
  sku: string | null;
  category: string;
  has_image: boolean;
  /** Photos built into the scanner (ml/kinesis_ml/export.py). */
  baseline_photos: number;
  /** Photos added from this console. */
  added_photos: number;
};

export type ScannerProductList = { items: ScannerProduct[] };

export type ScannerPhoto = {
  id: number;
  product_id: number;
  created_at: string;
  created_by: string | null;
  /** Embedded by an older model; not used until re-embedded. */
  stale: boolean;
};

export type ScannerPhotoList = { items: ScannerPhoto[] };

export type ReembedResult = { reembedded: number; failed: number };
