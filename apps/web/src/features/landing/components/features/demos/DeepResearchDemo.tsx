"use client";

import { surfaceVariants } from "@shared/cards/surface";
import { AnimatePresence, useInView } from "motion/react";
import * as m from "motion/react-m";
import { useEffect, useRef, useState } from "react";

// ─── Constants ─────────────────────────────────────────────────────────────────

const SEARCH_QUERY = "What are the best approaches to B2B SaaS pricing?";

const ease = [0.22, 1, 0.36, 1] as const;

type SourceStatus = "searching" | "reading" | "done";

interface Source {
  id: string;
  title: string;
  author: string;
  color: string;
  initials: string;
}

const SOURCES: Source[] = [
  {
    id: "s1",
    title: "SaaS Pricing Guide",
    author: "OpenView Partners",
    color: "bg-tag-blue",
    initials: "OV",
  },
  {
    id: "s2",
    title: "Pricing Study",
    author: "Patrick Campbell, ProfitWell",
    color: "bg-tag-violet",
    initials: "PC",
  },
  {
    id: "s3",
    title: "Value-based Pricing",
    author: "HBR",
    color: "bg-tag-red",
    initials: "HB",
  },
];

// Each source cycles searching → reading → done (2s/phase, statusPhaseDuration)
// staggered by source*Start; the summary appears once every source is done.
const TIMINGS = {
  source0Start: 200,
  source1Start: 700,
  source2Start: 1200,
  statusPhaseDuration: 2000,
  summaryDelay: 200,
};

// ─── SourceCard ────────────────────────────────────────────────────────────────

interface SourceCardProps {
  source: Source;
  status: SourceStatus;
}

function StatusLabel({ status }: Readonly<{ status: SourceStatus }>) {
  return (
    <AnimatePresence mode="wait">
      {status === "searching" && (
        <m.span
          key="searching"
          initial={{ opacity: 0 }}
          animate={{ opacity: 1 }}
          exit={{ opacity: 0 }}
          transition={{ duration: 0.2 }}
          className="text-xs text-ink-faint"
        >
          searching...
        </m.span>
      )}
      {status === "reading" && (
        <m.span
          key="reading"
          initial={{ opacity: 0 }}
          animate={{ opacity: 1 }}
          exit={{ opacity: 0 }}
          transition={{ duration: 0.2 }}
          className="text-xs text-tag-yellow"
        >
          reading...
        </m.span>
      )}
      {status === "done" && (
        <m.span
          key="done"
          initial={{ opacity: 0, scale: 0.9 }}
          animate={{ opacity: 1, scale: 1 }}
          exit={{ opacity: 0 }}
          transition={{ duration: 0.2 }}
          className="text-xs font-medium text-tag-green"
        >
          ✓ done
        </m.span>
      )}
    </AnimatePresence>
  );
}

function SourceCard({ source, status }: Readonly<SourceCardProps>) {
  return (
    <div className="flex items-center gap-3 rounded-xl bg-control p-3">
      <div
        className={`flex h-8 w-8 shrink-0 items-center justify-center rounded-lg ${source.color} text-3xs font-medium text-ink-strong`}
      >
        {source.initials}
      </div>
      <div className="min-w-0 flex-1">
        <p className="truncate text-sm font-medium text-ink">{source.title}</p>
        <p className="truncate text-xs text-ink-faint">{source.author}</p>
      </div>
      <StatusLabel status={status} />
    </div>
  );
}

// ─── DeepResearchDemo ──────────────────────────────────────────────────────────

export default function DeepResearchDemo() {
  const ref = useRef<HTMLDivElement>(null);
  const inView = useInView(ref, { once: true, amount: 0.3 });
  const timersRef = useRef<ReturnType<typeof setTimeout>[]>([]);

  const [visibleSources, setVisibleSources] = useState<number>(0);
  const [statuses, setStatuses] = useState<SourceStatus[]>([
    "searching",
    "searching",
    "searching",
  ]);
  const [showSummary, setShowSummary] = useState(false);

  useEffect(() => {
    if (!inView) return;

    const add = (fn: () => void, delay: number) => {
      timersRef.current.push(setTimeout(fn, delay));
    };

    const captured = timersRef.current;

    // Source 0
    add(() => setVisibleSources(1), TIMINGS.source0Start);
    add(
      () =>
        setStatuses((prev) => {
          const next = [...prev] as SourceStatus[];
          next[0] = "reading";
          return next;
        }),
      TIMINGS.source0Start + TIMINGS.statusPhaseDuration,
    );
    add(
      () =>
        setStatuses((prev) => {
          const next = [...prev] as SourceStatus[];
          next[0] = "done";
          return next;
        }),
      TIMINGS.source0Start + TIMINGS.statusPhaseDuration * 2,
    );

    // Source 1
    add(() => setVisibleSources(2), TIMINGS.source1Start);
    add(
      () =>
        setStatuses((prev) => {
          const next = [...prev] as SourceStatus[];
          next[1] = "reading";
          return next;
        }),
      TIMINGS.source1Start + TIMINGS.statusPhaseDuration,
    );
    add(
      () =>
        setStatuses((prev) => {
          const next = [...prev] as SourceStatus[];
          next[1] = "done";
          return next;
        }),
      TIMINGS.source1Start + TIMINGS.statusPhaseDuration * 2,
    );

    // Source 2
    add(() => setVisibleSources(3), TIMINGS.source2Start);
    add(
      () =>
        setStatuses((prev) => {
          const next = [...prev] as SourceStatus[];
          next[2] = "reading";
          return next;
        }),
      TIMINGS.source2Start + TIMINGS.statusPhaseDuration,
    );
    add(
      () =>
        setStatuses((prev) => {
          const next = [...prev] as SourceStatus[];
          next[2] = "done";
          return next;
        }),
      TIMINGS.source2Start + TIMINGS.statusPhaseDuration * 2,
    );

    // Summary — after all sources are done
    const allDoneAt =
      TIMINGS.source2Start +
      TIMINGS.statusPhaseDuration * 2 +
      TIMINGS.summaryDelay;
    add(() => setShowSummary(true), allDoneAt);

    return () => {
      for (const t of captured) clearTimeout(t);
    };
  }, [inView]);

  return (
    <div
      ref={ref}
      className={surfaceVariants({
        tone: "panel",
        size: "lg",
        className: "flex flex-col gap-3 overflow-hidden",
      })}
    >
      {/* Search query */}
      <div
        className={surfaceVariants({
          tone: "raised",
          size: "sm",
          pad: "none",
          className: "px-3 py-2.5",
        })}
      >
        <p className="text-xs text-ink-faint">Research query</p>
        <p className="mt-0.5 text-sm font-medium text-ink">{SEARCH_QUERY}</p>
      </div>

      {/* Source cards */}
      <div className="space-y-2">
        {SOURCES.map((source, i) => (
          <AnimatePresence key={source.id}>
            {visibleSources > i && (
              <m.div
                initial={{ opacity: 0, x: -12 }}
                animate={{ opacity: 1, x: 0 }}
                transition={{ duration: 0.35, ease }}
              >
                <SourceCard source={source} status={statuses[i]} />
              </m.div>
            )}
          </AnimatePresence>
        ))}
      </div>

      {/* Summary card */}
      <AnimatePresence>
        {showSummary && (
          <m.div
            initial={{ opacity: 0, y: 10 }}
            animate={{ opacity: 1, y: 0 }}
            transition={{ duration: 0.4, ease }}
            className="rounded-xl border border-accent-soft bg-accent-soft p-3 text-xs text-accent"
          >
            3 sources analyzed · 12 citations extracted · Synthesis ready
          </m.div>
        )}
      </AnimatePresence>
    </div>
  );
}
