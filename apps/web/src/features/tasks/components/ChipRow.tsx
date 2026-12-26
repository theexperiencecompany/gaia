"use client";

import {
  type ReactNode,
  useCallback,
  useLayoutEffect,
  useRef,
  useState,
} from "react";

import { GaiaButton } from "@/components/shared/GaiaButton";
import { ChevronDown } from "@/components/shared/icons";
import { cn } from "@/lib/utils";

const GAP_PX = 6;
/** Room kept at the end of the first line for "2 more". */
const MORE_PX = 84;

/** How many of the chips fit on a line, and how wide they are together. */
function fitIn(room: number, widths: number[]) {
  const upTo = (count: number) =>
    widths
      .slice(0, count)
      .reduce((sum, width) => sum + width + GAP_PX, -GAP_PX);
  let shown = widths.length;
  if (upTo(shown) > room)
    while (shown > 1 && upTo(shown) + GAP_PX + MORE_PX > room) shown -= 1;
  return { width: Math.ceil(upTo(shown)) + 1, hidden: widths.length - shown };
}

/** Chips on one line. Those that don't fit wait behind "2 more" at its end, which stays where it is when they come. */
export function ChipRow({ children }: { children: ReactNode }) {
  const outer = useRef<HTMLDivElement>(null);
  const chips = useRef<HTMLDivElement>(null);
  const [fit, setFit] = useState<ReturnType<typeof fitIn>>();
  const [isOpen, setIsOpen] = useState(false);
  const hidden = fit?.hidden ?? 0;

  const measure = useCallback(() => {
    if (!outer.current || !chips.current) return;
    const next = fitIn(
      outer.current.clientWidth,
      [...chips.current.children].map(
        (chip) => chip.getBoundingClientRect().width,
      ),
    );
    setFit((now) =>
      now?.width === next.width && now.hidden === next.hidden ? now : next,
    );
  }, []);

  // Without a list of what it follows: a chip that comes or goes is measured too.
  useLayoutEffect(() => {
    measure();
    const watch = new ResizeObserver(measure);
    if (outer.current) watch.observe(outer.current);
    for (const chip of chips.current?.children ?? []) watch.observe(chip);
    return () => watch.disconnect();
  });

  return (
    <div ref={outer} className="flex items-start gap-1.5">
      <div
        ref={chips}
        className={cn(
          "flex shrink-0 flex-wrap gap-1.5",
          !isOpen && "h-8 overflow-hidden",
        )}
        style={{ width: fit?.width }}
      >
        {children}
      </div>
      {hidden > 0 && (
        <GaiaButton
          size="sm"
          variant="text"
          inset="none"
          tone="muted"
          hoverTone="ink"
          aria-expanded={isOpen}
          onPress={() => setIsOpen(!isOpen)}
          className="ml-1.5 h-8 min-w-0 shrink-0 gap-1 text-sm font-normal"
        >
          {isOpen ? "Less" : `${hidden} more`}
          <ChevronDown
            className={cn(
              "size-3.5 transition-transform duration-200",
              isOpen && "rotate-180",
            )}
          />
        </GaiaButton>
      )}
    </div>
  );
}
