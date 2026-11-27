import { useCallback, useEffect, useMemo, useState } from "react";
import { ChevronDown, ChevronRight, RefreshCw } from "lucide-react";

import ProductPhotos from "../components/ml/ProductPhotos";
import ProductThumbnail from "../components/stock/ProductThumbnail";
import { formatNumber, getErrorMessage } from "../components/stock/format";
import EmptyState from "../components/ui/EmptyState";
import Notice from "../components/ui/Notice";
import PageHeader from "../components/ui/PageHeader";
import SearchInput from "../components/ui/SearchInput";
import Section, { Badge } from "../components/ui/Section";
import SelectField from "../components/settings/SelectField";
import { buttonPrimary, buttonSecondary, focusRing, tableHead } from "../components/ui/styles";
import ScrollTable from "../components/ui/ScrollTable";
import { useLazyRows } from "../hooks/useLazyRows";
import {
  fetchScannerProducts,
  fetchScannerStatus,
  reembedScannerPhotos,
} from "../lib/scannerApi";
import type { ScannerProduct, ScannerStatus } from "../types/scanner";

const PAGE_SIZE = 50;

type Scope = "scanner" | "all" | "none";

const SCOPE_OPTIONS = [
  { value: "scanner", label: "Products the scanner knows" },
  { value: "none", label: "Products without photos" },
  { value: "all", label: "All products" },
];

const plural = (count: number, word: string) => `${formatNumber(count)} ${word}${count === 1 ? "" : "s"}`;

function knownToScanner(product: ScannerProduct) {
  return product.baseline_photos + product.added_photos > 0;
}

function Stat({ label, value, detail }: { label: string; value: string; detail?: string }) {
  return (
    <div className="min-w-0 rounded-lg border border-ctp-surface0 bg-ctp-mantle px-4 py-3">
      <p className="text-xs text-ctp-subtext0">{label}</p>
      <p className="mt-0.5 truncate text-lg font-semibold tabular-nums text-ctp-text">{value}</p>
      {detail && <p className="mt-0.5 truncate text-xs text-ctp-subtext0">{detail}</p>}
    </div>
  );
}

export default function MachineLearning() {
  const [status, setStatus] = useState<ScannerStatus | null>(null);
  const [products, setProducts] = useState<ScannerProduct[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [reload, setReload] = useState(0);

  const [search, setSearch] = useState("");
  const [scope, setScope] = useState<Scope>("scanner");
  const [openId, setOpenId] = useState<number | null>(null);

  const [reembedding, setReembedding] = useState(false);
  const [notice, setNotice] = useState("");

  useEffect(() => {
    const controller = new AbortController();

    setLoading(true);
    Promise.all([
      fetchScannerStatus(controller.signal),
      fetchScannerProducts(controller.signal),
    ])
      .then(([nextStatus, list]) => {
        setStatus(nextStatus);
        setProducts(list.items);
        setError("");
      })
      .catch((caught: unknown) => {
        if (!controller.signal.aborted) setError(getErrorMessage(caught));
      })
      .finally(() => {
        if (!controller.signal.aborted) setLoading(false);
      });

    return () => controller.abort();
  }, [reload]);

  const refresh = useCallback(() => setReload((n) => n + 1), []);

  const shown = useMemo(() => {
    const needle = search.trim().toLowerCase();

    return products.filter((product) => {
      if (scope === "scanner" && !knownToScanner(product)) return false;
      if (scope === "none" && knownToScanner(product)) return false;
      if (!needle) return true;

      return (
        product.name.toLowerCase().includes(needle) ||
        (product.sku ?? "").toLowerCase().includes(needle) ||
        product.category.toLowerCase().includes(needle)
      );
    });
  }, [products, search, scope]);

  const lazy = useLazyRows(shown, PAGE_SIZE);

  const reembed = async () => {
    setReembedding(true);
    setNotice("");
    setError("");

    try {
      const result = await reembedScannerPhotos();
      setNotice(
        `Re-embedded ${result.reembedded} photo${result.reembedded === 1 ? "" : "s"}` +
          (result.failed ? `; ${result.failed} could not be read.` : "."),
      );
      refresh();
    } catch (caught) {
      setError(getErrorMessage(caught));
    } finally {
      setReembedding(false);
    }
  };

  const engine = status?.engine;
  const blockedReason =
    engine && !engine.available
      ? (engine.detail ?? "Photos cannot be added right now.")
      : null;

  const model = status?.model;
  const knownCount = products.filter(knownToScanner).length;

  return (
    <div className="w-full min-w-0 space-y-8 pb-8 font-line-seed">
      <PageHeader
        title="Machine Learning"
        description="The Counter Scanner recognises a part by comparing a camera photo with reference photos of each product. Add reference photos here and the scanner uses them straight away; no retraining is needed."
        actions={
          <button type="button" onClick={refresh} disabled={loading} className={buttonSecondary}>
            <RefreshCw size={14} aria-hidden="true" className={loading ? "animate-spin" : ""} />
            Refresh
          </button>
        }
      />

      {error && <Notice tone="danger">{error}</Notice>}
      {notice && <Notice tone="success" onDismiss={() => setNotice("")}>{notice}</Notice>}

      {blockedReason && (
        <Notice tone="warning" title="Adding photos is unavailable">
          {blockedReason}
        </Notice>
      )}

      {status && status.added.stale > 0 && (
        <Notice
          tone="warning"
          title="Some added photos were made by an older model"
          action={
            <button
              type="button"
              disabled={reembedding || !engine?.available}
              onClick={() => void reembed()}
              className={buttonPrimary}
            >
              <RefreshCw size={14} aria-hidden="true" className={reembedding ? "animate-spin" : ""} />
              Re-embed {status.added.stale}
            </button>
          }
        >
          The scanner model file changed. Those photos are not used by the scanner until they are
          re-embedded with the new model.
        </Notice>
      )}

      <Section
        id="ml-status"
        title="Scanner"
        description="What the scanner is running with right now."
        bodyClassName=""
      >
        <div className="grid grid-cols-[repeat(auto-fit,minmax(11rem,1fr))] gap-3">
          <Stat
            label="Model"
            value={model?.present ? "Ready" : status ? "Missing" : "..."}
            detail={
              model?.present
                ? `${model.backbone ?? "image model"} · ${model.input_size ?? "?"} px`
                : undefined
            }
          />
          <Stat
            label="Built-in photos"
            value={status ? formatNumber(status.baseline.photos) : "..."}
            detail={status ? plural(status.baseline.products, "product") : undefined}
          />
          <Stat
            label="Photos added here"
            value={status ? formatNumber(status.added.photos) : "..."}
            detail={status ? plural(status.added.products, "product") : undefined}
          />
          <Stat
            label="Minimum match score"
            value={model?.min_score != null ? model.min_score.toFixed(2) : "..."}
            detail="Below this the scanner says no match"
          />
        </div>
      </Section>

      <Section
        id="ml-products"
        title="Products"
        badge={products.length ? `${formatNumber(knownCount)} known` : undefined}
        description="Open a product to add photos or remove ones added here. Several photos from different angles and lighting work best."
        bodyClassName="space-y-3"
      >
        <div className="flex flex-wrap items-end gap-3">
          <SearchInput
            value={search}
            onChange={(value) => {
              setSearch(value);
            }}
            label="Search products"
            placeholder="Search name, SKU or category"
            className="w-full sm:w-72"
          />
          <div className="w-full sm:w-64">
            <label htmlFor="ml-scope" className="sr-only">Show</label>
            <SelectField
              id="ml-scope"
              value={scope}
              options={SCOPE_OPTIONS}
              onChange={(value) => {
                setScope(value as Scope);
              }}
            />
          </div>
        </div>

        {!loading && shown.length === 0 ? (
          <EmptyState
            title="No products to show"
            description={
              scope === "scanner" && !search
                ? "The scanner has no photos yet. Switch to “All products” to add the first ones."
                : "Nothing matches this search."
            }
          />
        ) : (
          <ScrollTable label="Products and scanner photos" resetToken={lazy.version} shown={lazy.shown} total={lazy.total} onMore={lazy.loadMore}>
            <table className="w-full min-w-[34rem] border-collapse text-left">
              <thead>
                <tr className="border-b border-ctp-surface0">
                  <th scope="col" className={`${tableHead} w-10`}>
                    <span className="sr-only">Open</span>
                  </th>
                  <th scope="col" className={tableHead}>Product</th>
                  <th scope="col" className={`${tableHead} text-right`}>Built-in</th>
                  <th scope="col" className={`${tableHead} text-right`}>Added</th>
                </tr>
              </thead>

              {lazy.visible.map((product) => {
                const open = openId === product.id;

                return (
                  <tbody key={product.id} className="border-b border-ctp-surface0 last:border-b-0">
                    <tr className="hover:bg-ctp-surface0/40">
                      <td className="px-3 py-2">
                        <button
                          type="button"
                          aria-expanded={open}
                          aria-label={`${open ? "Close" : "Open"} photos for ${product.name}`}
                          onClick={() => setOpenId(open ? null : product.id)}
                          className={`rounded p-1 text-ctp-subtext1 hover:bg-ctp-surface0 hover:text-ctp-text ${focusRing}`}
                        >
                          {open ? <ChevronDown size={15} /> : <ChevronRight size={15} />}
                        </button>
                      </td>

                      <td className="px-3 py-2">
                        <div className="flex min-w-0 items-center gap-3">
                          <ProductThumbnail imageUrl={product.has_image ? `/api/products/${product.id}/image` : null} />
                          <div className="min-w-0">
                            <p className="truncate text-sm text-ctp-text">{product.name}</p>
                            <p className="truncate text-xs text-ctp-subtext0">
                              {[product.sku, product.category].filter(Boolean).join(" · ")}
                            </p>
                          </div>
                        </div>
                      </td>

                      <td className="px-3 py-2 text-right text-sm tabular-nums text-ctp-text">
                        {product.baseline_photos || <span className="text-ctp-overlay1">0</span>}
                      </td>

                      <td className="px-3 py-2 text-right text-sm tabular-nums">
                        {product.added_photos ? (
                          <Badge tone="accent">{product.added_photos}</Badge>
                        ) : (
                          <span className="text-ctp-overlay1">0</span>
                        )}
                      </td>
                    </tr>

                    {open && (
                      <tr>
                        <td colSpan={4} className="p-0">
                          <ProductPhotos
                            product={product}
                            canUpload={!blockedReason}
                            uploadBlockedReason={blockedReason}
                            onChanged={refresh}
                          />
                        </td>
                      </tr>
                    )}
                  </tbody>
                );
              })}
            </table>
          </ScrollTable>
        )}
      </Section>
    </div>
  );
}
