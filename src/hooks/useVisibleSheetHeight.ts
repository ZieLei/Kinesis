import { useEffect, useState, type RefObject } from "react";
import { Platform } from "react-native";

/**
 * Web: how much screen height is available from the top of `ref`'s element
 * down to the bottom of the window.
 *
 * A bottom sheet with snap points rests at different heights (partly open,
 * then dragged to full). Its content cannot be told which one is active, so
 * this measures where the content actually sits and lets a form size itself
 * to the part of the sheet that is on screen, keeping its pinned buttons
 * visible at every height.
 *
 * The value only changes once the sheet has stopped moving, so the form does
 * not resize on every frame of a drag or of the opening animation. Until the
 * first measurement it returns `initial`. Native sheets size from their
 * content, so there this always returns `initial`.
 */
export function useVisibleSheetHeight(
  ref: RefObject<unknown>,
  active: boolean,
  initial: number,
): number {
  const [visible, setVisible] = useState(initial);

  useEffect(() => {
    if (Platform.OS !== "web" || !active) return;

    let previous = -1;

    const timer = window.setInterval(() => {
      const node = ref.current as HTMLElement | null;

      if (!node || typeof node.getBoundingClientRect !== "function") return;

      const next = Math.round(
        window.innerHeight - node.getBoundingClientRect().top,
      );

      // Two equal readings in a row: the sheet is at rest.
      if (next === previous && next > 0) {
        setVisible((current) => (Math.abs(current - next) > 4 ? next : current));
      }

      previous = next;
    }, 120);

    return () => {
      window.clearInterval(timer);
      // The next opening starts from the partly-open estimate again.
      setVisible(initial);
    };
  }, [active, initial, ref]);

  return visible;
}
