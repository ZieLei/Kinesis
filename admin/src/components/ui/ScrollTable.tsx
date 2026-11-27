import { useEffect, useRef, type ReactNode } from "react";

import { buttonSecondary } from "./styles";

/** Every data table is this tall; its rows scroll inside it. */
export const SCROLL_TABLE_HEIGHT = "h-[min(28rem,60vh)]";

const count = new Intl.NumberFormat("en-PH");

/**
 * A table in a fixed-height scroll area with a sticky header (and totals row).
 * `shown` of `total` rows are in the table; when the end of the area scrolls
 * into view `onMore` is called to add more. Pair it with useLazyRows (rows
 * already in memory) or useAccumulatedList (rows fetched page by page).
 */
export default function ScrollTable({
  label,
  children,
  shown,
  total,
  onMore,
  loadingMore = false,
  busy = false,
  resetToken,
  note,
  className = "",
}: {
  /** Names the scrollable region for screen readers. */
  label: string;
  children: ReactNode;
  shown: number;
  total: number;
  onMore?: () => void;
  loadingMore?: boolean;
  busy?: boolean;
  /** When this changes the list has started over (new search, filter or sort): scroll back to the top. */
  resetToken?: string | number;
  note?: ReactNode;
  className?: string;
}) {
  const box = useRef<HTMLDivElement>(null);
  const end = useRef<HTMLDivElement>(null);
  const more = useRef(onMore);
  const hasMore = Boolean(onMore) && shown < total;

  useEffect(() => {
    more.current = onMore;
  });

  useEffect(() => {
    box.current?.scrollTo({ top: 0 });
  }, [resetToken]);

  // Observed again whenever rows are added, so a chunk that does not yet
  // fill the area is followed by the next one.
  useEffect(() => {
    const root = box.current;
    const target = end.current;
    if (!root || !target || !hasMore) return;

    const observer = new IntersectionObserver(
      (entries) => {
        if (entries.some((entry) => entry.isIntersecting)) more.current?.();
      },
      { root, rootMargin: "300px" },
    );
    observer.observe(target);
    return () => observer.disconnect();
  }, [hasMore, shown]);

  return (
    <div className={className}>
      <div
        ref={box}
        role="region"
        aria-label={label}
        aria-busy={busy}
        tabIndex={0}
        className={`${SCROLL_TABLE_HEIGHT} overflow-auto overscroll-contain border-y border-ctp-surface0 transition-opacity focus-visible:outline focus-visible:outline-2 focus-visible:-outline-offset-2 focus-visible:outline-ctp-mauve ${
          busy ? "opacity-60" : ""
        } [&_thead_th]:sticky [&_thead_th]:top-0 [&_thead_th]:z-10 [&_thead_th]:bg-ctp-base [&_thead_th]:shadow-[inset_0_-1px_0_var(--color-ctp-surface0)] [&_tfoot_td]:sticky [&_tfoot_td]:bottom-0 [&_tfoot_td]:z-10 [&_tfoot_td]:bg-ctp-mantle [&_tfoot_td]:shadow-[inset_0_1px_0_var(--color-ctp-surface1)]`}
      >
        {children}
        <div ref={end} aria-hidden="true" className="h-px" />
      </div>

      {total > 0 && (
        <div className="mt-2 flex flex-wrap items-center justify-between gap-x-3 gap-y-1 text-xs text-ctp-subtext0">
          <span role="status" className="tabular-nums">
            Showing {count.format(shown)} of {count.format(total)}
            {hasMore ? "; more load as you scroll" : ""}
            {note}
          </span>
          {hasMore && (
            <button
              type="button"
              onClick={onMore}
              disabled={loadingMore}
              className={`${buttonSecondary} !px-2.5 !py-1 !text-xs`}
            >
              {loadingMore ? "Loading…" : "Show more"}
            </button>
          )}
        </div>
      )}
    </div>
  );
}
