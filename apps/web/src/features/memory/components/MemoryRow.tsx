"use client";

import { Chip, Spinner, Tooltip } from "@heroui/react";
import { Delete02Icon, PencilEdit02Icon } from "@icons";
import type { MemoryEntry } from "@shared/api/generated";
import { toneVariants } from "@shared/cards/tone";
import { formatDistanceToNow } from "date-fns";
import { useState } from "react";
import { GaiaButton } from "@/components/shared/GaiaButton";
import { memoryApi } from "@/features/memory/api/memoryApi";
import { cn } from "@/lib/utils";

interface MemoryRowProps {
  readonly memory: MemoryEntry;
  readonly showCategory?: boolean;
  readonly isDeleting?: boolean;
  readonly onEdit: (memory: MemoryEntry) => void;
  readonly onForget: (memory: MemoryEntry) => void;
}

function importanceColor(importance: number): string {
  if (importance >= 0.7) return "bg-accent";
  if (importance >= 0.4) return "bg-ink-muted";
  return "bg-ink-ghost";
}

export function MemoryRow({
  memory,
  showCategory = false,
  isDeleting = false,
  onEdit,
  onForget,
}: MemoryRowProps) {
  const timestamp = memory.created_at ?? memory.mentioned_at;
  const [expanded, setExpanded] = useState(false);
  const [history, setHistory] = useState<MemoryEntry[] | null>(null);
  const [loadingHistory, setLoadingHistory] = useState(false);

  const toggleHistory = async () => {
    if (expanded) {
      setExpanded(false);
      return;
    }
    setExpanded(true);
    if (history || !memory.id) return;
    setLoadingHistory(true);
    try {
      const result = await memoryApi.getHistory(memory.id);
      // Older versions only — the current row already shows the latest.
      setHistory(result.memories.filter((m) => !m.is_latest));
    } catch {
      setHistory([]);
    } finally {
      setLoadingHistory(false);
    }
  };

  return (
    <div className="group flex items-start gap-3 px-4 py-3 transition-colors hover:bg-tint">
      <Tooltip closeDelay={0}>
        <Tooltip.Trigger className="mt-1.5 shrink-0">
          <span
            className={cn(
              "block size-2 rounded-full",
              importanceColor(memory.importance),
            )}
          />
        </Tooltip.Trigger>
        <Tooltip.Content placement="left">
          {`Importance ${Math.round(memory.importance * 100)}%`}
        </Tooltip.Content>
      </Tooltip>

      <div className="min-w-0 flex-1">
        <p className="text-sm text-ink">{memory.content}</p>
        <div className="mt-1 flex items-center gap-2 text-xs text-ink-faint">
          {timestamp && (
            <span>
              {formatDistanceToNow(new Date(timestamp), { addSuffix: true })}
            </span>
          )}
          {showCategory && memory.category_path && (
            <Chip size="sm" variant="secondary" className="h-5">
              <Chip.Label
                className={toneVariants({
                  tone: "muted",
                  className: "px-1.5 text-xs",
                })}
              >
                {memory.category_path}
              </Chip.Label>
            </Chip>
          )}
          {memory.version > 1 && (
            <button
              type="button"
              onClick={toggleHistory}
              aria-expanded={expanded}
              className="cursor-pointer rounded-full"
            >
              <Chip size="sm" variant="secondary" className="h-5">
                <Chip.Label
                  className={toneVariants({
                    tone: "muted",
                    className: "px-1.5 text-xs",
                  })}
                >
                  v{memory.version}
                  {expanded ? " · hide history" : " · history"}
                </Chip.Label>
              </Chip>
            </button>
          )}
        </div>

        {expanded && (
          <div className="mt-3 pl-1">
            {loadingHistory ? (
              <Spinner size="sm" />
            ) : history && history.length > 0 ? (
              <div className="relative ml-1.5">
                <div className="absolute left-0 top-0 h-full w-px bg-control" />
                {history.map((older, i) => (
                  <div key={older.id} className="relative mb-3 pl-4 last:mb-0">
                    <span
                      className={`absolute left-[-3px] top-1.5 size-[7px] rounded-full border border-line-strong ${i === 0 ? "bg-ink-faint" : "bg-card"}`}
                    />
                    <div className="flex items-baseline gap-2">
                      <span className="shrink-0 text-xs font-medium text-ink-faint">
                        v{older.version}
                      </span>
                      {older.relation_type && (
                        <span className="shrink-0 rounded bg-card px-1 py-0.5 text-[10px] text-ink-ghost">
                          {older.relation_type}
                        </span>
                      )}
                    </div>
                    <p className="mt-0.5 text-xs leading-relaxed text-ink-faint">
                      {older.content}
                    </p>
                  </div>
                ))}
              </div>
            ) : (
              <p className="text-xs text-ink-ghost">No earlier versions.</p>
            )}
          </div>
        )}
      </div>

      <div className="flex shrink-0 gap-1 opacity-0 transition-opacity group-hover:opacity-100">
        <GaiaButton
          isIconOnly
          size="sm"
          variant="ghost"
          aria-label="Edit memory"
          onPress={() => onEdit(memory)}
        >
          <PencilEdit02Icon className="size-4 text-ink-muted" />
        </GaiaButton>
        <GaiaButton
          isIconOnly
          size="sm"
          variant="danger-soft"
          aria-label="Forget memory"
          isPending={isDeleting}
          onPress={() => onForget(memory)}
        >
          <Delete02Icon className="size-4" />
        </GaiaButton>
      </div>
    </div>
  );
}
