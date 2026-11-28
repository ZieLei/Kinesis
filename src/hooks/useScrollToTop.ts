import { useCallback, useState } from "react";
import type { NativeScrollEvent, NativeSyntheticEvent } from "react-native";

/** Scrolled this far down (px) and the back-to-top button appears. */
export const SHOW_AFTER = 320;

type Scrollable = {
  scrollTo?: (options: { x?: number; y?: number; animated?: boolean }) => void;
  scrollToOffset?: (options: { offset: number; animated?: boolean }) => void;
};

/**
 * Drives a "back to top" button for a ScrollView or FlatList.
 *
 *   const { attach, onScroll, visible, scrollToTop } = useScrollToTop();
 *   <ScrollView ref={attach} onScroll={onScroll} scrollEventThrottle={16} />
 *   <ScrollToTopButton visible={visible} onPress={scrollToTop} />
 *
 * Destructure the result: the React lint rules treat a returned object that
 * is used for a `ref` prop as a ref and reject every read of it while
 * rendering.
 *
 * Lists driven by a Reanimated scroll handler cannot take `onScroll` as well:
 * call `scheduleOnRN(setVisible, y > SHOW_AFTER)` from the worklet when
 * the value changes instead.
 *
 * Only re-renders when the button has to appear or disappear, not on every
 * scroll event.
 */
export function useScrollToTop() {
  // A callback ref held in state rather than useRef(): the object this hook
  // returns is read while rendering, which the React lint rules forbid for
  // ref objects. The same function fits ScrollView, FlatList and their
  // animated variants.
  const [target, setTarget] = useState<Scrollable | null>(null);
  const [visible, setVisible] = useState(false);

  const onScroll = useCallback((event: NativeSyntheticEvent<NativeScrollEvent>) => {
    const next = event.nativeEvent.contentOffset.y > SHOW_AFTER;
    setVisible((current) => (current === next ? current : next));
  }, []);

  const scrollToTop = useCallback(() => {
    if (target?.scrollToOffset) target.scrollToOffset({ offset: 0, animated: true });
    else target?.scrollTo?.({ y: 0, animated: true });
  }, [target]);

  return { attach: setTarget, onScroll, scrollEventThrottle: 16, visible, setVisible, scrollToTop };
}
