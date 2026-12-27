import {
  type ReactNode,
  useCallback,
  useEffect,
  useLayoutEffect,
  useRef,
  useState,
} from "react";
import { GaiaButton } from "@/components/shared/GaiaButton";
import { ChevronDown } from "@/components/shared/icons";

interface CategoryRowProps {
  readonly categories: readonly string[];
  readonly selected: string;
  readonly children: (category: string) => ReactNode;
}

/** Positions are read before paint in the browser; the server, which has none, skips it quietly. */
const useMeasure = typeof window === "undefined" ? useEffect : useLayoutEffect;

/**
 * The categories in one row, the rest behind More. A picked one that would be
 * hidden takes the place after the first, so the row always shows what is on.
 */
export function CategoryRow({
  categories,
  selected,
  children,
}: CategoryRowProps) {
  const rowRef = useRef<HTMLDivElement>(null);
  const [isOpen, setIsOpen] = useState(false);
  const [hidden, setHidden] = useState<ReadonlySet<string>>(new Set());
  const [promoted, setPromoted] = useState<string | null>(null);

  const measure = useCallback(() => {
    const items = [...(rowRef.current?.children ?? [])] as HTMLElement[];
    const top = items[0]?.offsetTop ?? 0;
    const below = items
      .filter((item) => item.offsetTop > top)
      .map((item) => item.dataset.category ?? "");
    setHidden((before) =>
      before.size === below.length && below.every((key) => before.has(key))
        ? before
        : new Set(below),
    );
    if (below.includes(selected)) setPromoted(selected);
  }, [selected]);

  useMeasure(() => {
    measure();
    const row = rowRef.current;
    if (!row) return;
    const observer = new ResizeObserver(measure);
    observer.observe(row);
    return () => observer.disconnect();
  }, [measure, categories, promoted]);

  const [first, ...others] = categories;
  const ordered =
    !isOpen && promoted !== null && others.includes(promoted)
      ? [first, promoted, ...others.filter((key) => key !== promoted)]
      : categories;

  return (
    <div className="flex items-start gap-2">
      <div
        ref={rowRef}
        className={`flex min-w-0 flex-wrap gap-2 ${isOpen ? "" : "max-h-8 overflow-hidden"}`}
      >
        {ordered.map((category) => (
          <div
            key={category}
            data-category={category}
            // Out of sight is out of the tab order too.
            className={`flex h-8 items-center ${!isOpen && hidden.has(category) ? "invisible" : ""}`}
          >
            {children(category)}
          </div>
        ))}
      </div>
      {(hidden.size > 0 || isOpen) && (
        <GaiaButton
          size="sm"
          variant="ghost"
          className="shrink-0"
          aria-expanded={isOpen}
          onPress={() => setIsOpen((open) => !open)}
        >
          {isOpen ? "Less" : "More"}
          <ChevronDown
            width={16}
            height={16}
            className={`transition-transform ${isOpen ? "rotate-180" : ""}`}
          />
        </GaiaButton>
      )}
    </div>
  );
}
