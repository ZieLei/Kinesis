import { useCallback, useState } from "react";

/**
 * Rows already in memory, handed to a table a chunk at a time. Starts again
 * from the first chunk whenever `rows` is a different array, so pass an
 * array that only changes when the data does (state or useMemo).
 */
export function useLazyRows<T>(rows: readonly T[], chunk = 100) {
  const [state, setState] = useState({ rows, count: chunk, version: 0 });
  let count = state.count;

  if (state.rows !== rows && !(rows.length === 0 && state.rows.length === 0)) {
    setState({ rows, count: chunk, version: state.version + 1 });
    count = chunk;
  }

  const loadMore = useCallback(() => setState((current) => ({ ...current, count: current.count + chunk })), [chunk]);

  return {
    visible: rows.slice(0, count),
    shown: Math.min(count, rows.length),
    total: rows.length,
    /** Changes when `rows` is replaced; give it to ScrollTable's resetToken. */
    version: state.version,
    loadMore,
  };
}
