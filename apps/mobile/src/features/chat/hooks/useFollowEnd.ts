import type { FlashListRef } from "@shopify/flash-list";
import {
  type RefObject,
  useEffect,
  useEffectEvent,
  useRef,
  useState,
} from "react";
import type {
  NativeScrollEvent,
  NativeSyntheticEvent,
  ScrollViewProps,
} from "react-native";

const FOLLOW_GAP_MS = 80;
/** Back here by hand, they want to follow the reply again. */
const AT_END = 24;
/** A reply can outgrow the view by this much between two follows without anyone having left. */
const LEFT_BEHIND = 96;
/** Slower than this at the lift of a finger, the thread stops where it is. */
const STILL = 0.1;

type ScrollEvent = NativeSyntheticEvent<NativeScrollEvent>;

/**
 * Keeps a thread at its end while it grows, unless they scrolled away. While a finger moves it,
 * or it still glides from one, the thread is theirs: following then would take it from them.
 * A tap needs it to stand still too, since React Native hands a touch to a view that scrolls.
 */
export function useFollowEnd<Row>(
  listRef: RefObject<FlashListRef<Row> | null>,
  rows: readonly Row[],
) {
  const isFollowing = useRef(true);
  const isTheirs = useRef(false);
  const isTouched = useRef(false);
  const lastFollow = useRef(0);
  const [hasLeft, setHasLeft] = useState(false);

  const setFollowing = (follows: boolean) => {
    if (follows === isFollowing.current) return;
    isFollowing.current = follows;
    setHasLeft(!follows);
  };
  const followEnd = () => {
    if (isFollowing.current && !isTheirs.current && !isTouched.current)
      listRef.current?.scrollToEnd({ animated: false });
  };
  const lift = () => {
    isTouched.current = false;
    followEnd();
  };
  /** Takes the view to the end and keeps it there, wherever they were. */
  const goToEnd = () => {
    isTheirs.current = false;
    setFollowing(true);
    listRef.current?.scrollToEnd({ animated: true });
  };
  const letGo = () => {
    isTheirs.current = false;
    followEnd();
  };

  const follow = useEffectEvent(followEnd);
  // Tokens grow the last row without changing the list's length, so watch the rows.
  useEffect(() => {
    if (!isFollowing.current) return;
    const wait = Math.max(0, FOLLOW_GAP_MS - (Date.now() - lastFollow.current));
    const timer = setTimeout(() => {
      lastFollow.current = Date.now();
      follow();
    }, wait);
    return () => clearTimeout(timer);
  }, [rows]);

  const scrollProps = {
    onScroll: ({ nativeEvent }: ScrollEvent) => {
      const { contentOffset, contentSize, layoutMeasurement } = nativeEvent;
      const distance =
        contentSize.height - contentOffset.y - layoutMeasurement.height;
      if (distance < AT_END) setFollowing(true);
      else if (isTheirs.current || distance >= LEFT_BEHIND) setFollowing(false);
    },
    onTouchStart: () => {
      isTouched.current = true;
    },
    onTouchEnd: lift,
    onTouchCancel: lift,
    onScrollBeginDrag: () => {
      isTheirs.current = true;
    },
    onScrollEndDrag: ({ nativeEvent: { velocity } }: ScrollEvent) => {
      if (Math.abs(velocity?.y ?? 0) < STILL) letGo();
    },
    // iOS reports our own jump to the end here too; answering that one would jump forever.
    onMomentumScrollEnd: () => {
      if (isTheirs.current) letGo();
    },
    onContentSizeChange: followEnd,
  } satisfies ScrollViewProps;

  return { scrollProps, hasLeft, goToEnd };
}
