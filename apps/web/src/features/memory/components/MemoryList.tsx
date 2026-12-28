"use client";

import { InputGroup, Skeleton, TextField } from "@heroui/react";
import { PlusSignIcon, Search01Icon } from "@icons";
import { surfaceVariants } from "@shared/cards/surface";
import { useMemoryList } from "@shared/settings";
import {
  type ReactNode,
  useCallback,
  useEffect,
  useEffectEvent,
  useState,
} from "react";
import { ConfirmationDialog } from "@/components/shared/ConfirmationDialog";
import { inputVariants } from "@/components/shared/controlVariants";
import { EmptyState } from "@/components/shared/EmptyState";
import { GaiaButton } from "@/components/shared/GaiaButton";
import { ChevronLeft, ChevronRight } from "@/components/shared/icons";
import { memoryApi } from "@/features/memory/api/memoryApi";
import { AddMemoryModal } from "@/features/memory/components/AddMemoryModal";
import { EditMemoryModal } from "@/features/memory/components/EditMemoryModal";
import { MemoryRow } from "@/features/memory/components/MemoryRow";
import { useMemoryActions } from "@/features/memory/hooks/useMemoryActions";

import { useConfirmation } from "@/hooks/useConfirmation";
import { toast } from "@/lib/toast";

interface MemoryListProps {
  onChanged: () => void;
  /** Goes up when an import has changed the memories. */
  importsRead: number;
}

type Confirm = ReturnType<typeof useConfirmation>["confirm"];

/** Two confirmations: the count, then the irreversibility. */
async function confirmClearAll(confirm: Confirm, total: number) {
  const confirmed = await confirm({
    title: "Clear all memories",
    message: `Permanently delete all ${total} memories? GAIA will forget everything it has learned about you.`,
    confirmText: "Continue",
    cancelText: "Cancel",
    variant: "destructive",
  });
  if (!confirmed) return false;
  return confirm({
    title: "This cannot be undone",
    message:
      "Your folders, journal, and learned facts will be erased for good. Really clear everything?",
    confirmText: "Clear everything",
    cancelText: "Keep my memories",
    variant: "destructive",
  });
}

export function MemoryList({
  onChanged,
  importsRead,
}: Readonly<MemoryListProps>) {
  const list = useMemoryList(memoryApi);
  const [isAddModalOpen, setIsAddModalOpen] = useState(false);
  const [isClearing, setIsClearing] = useState(false);
  const { confirm, confirmationProps } = useConfirmation();

  const reread = useEffectEvent(list.refresh);
  useEffect(() => {
    if (importsRead > 0) reread();
  }, [importsRead]);

  const handleChanged = useCallback(() => {
    list.refresh();
    onChanged();
  }, [list.refresh, onChanged]);

  const actions = useMemoryActions(handleChanged);

  const handleClearAll = useCallback(async () => {
    const confirmed = await confirmClearAll(confirm, list.totalCount);
    if (!confirmed) return;

    setIsClearing(true);
    try {
      const response = await memoryApi.deleteAllMemories();
      if (response.success) {
        toast.success(response.message || "All memories cleared");
        list.setPage(1);
        handleChanged();
      } else {
        toast.error(response.message || "Failed to clear memories");
      }
    } catch {
      toast.error("Failed to clear memories");
    } finally {
      setIsClearing(false);
    }
  }, [confirm, list.totalCount, list.setPage, handleChanged]);

  const { isSearching, memories, totalCount, totalPages, page } = list;

  let rows: ReactNode;
  if (list.loading) {
    rows = (
      <div className="space-y-2">
        <Skeleton className="h-14 w-full rounded-2xl" />
        <Skeleton className="h-14 w-full rounded-2xl" />
        <Skeleton className="h-14 w-full rounded-2xl" />
      </div>
    );
  } else if (memories.length === 0) {
    rows = (
      <EmptyState
        pose={isSearching ? "box" : "reading"}
        title={
          isSearching ? "No memories match your search" : "No memories yet"
        }
        description={
          isSearching
            ? "Try other words."
            : "Talk to GAIA and it remembers what matters."
        }
      />
    );
  } else {
    rows = (
      <div
        className={surfaceVariants({
          pad: "none",
          className: "overflow-hidden py-1",
        })}
      >
        {memories.map((memory) => (
          <MemoryRow
            key={memory.id}
            memory={memory}
            showCategory
            isDeleting={actions.deletingId === memory.id}
            onEdit={actions.setEditingMemory}
            onForget={async (target) => {
              // Pop the row immediately on success; the refetch then settles
              // counts and pagination.
              if (await actions.forgetMemory(target)) {
                list.removeLocally(target.id);
              }
            }}
          />
        ))}
      </div>
    );
  }

  return (
    <div className="space-y-3">
      <div className="flex items-center gap-2">
        <TextField
          value={list.query}
          onChange={list.setQuery}
          className={inputVariants({ size: "sm", className: "max-w-xs" })}
        >
          <InputGroup variant="secondary">
            <InputGroup.Prefix>
              <Search01Icon className="size-4 text-ink-faint" />
            </InputGroup.Prefix>
            <InputGroup.Input placeholder="Search memories" />
          </InputGroup>
        </TextField>
        <div className="flex-1" />
        {totalCount > 0 && (
          <GaiaButton
            variant="danger-soft"
            size="sm"
            isPending={isClearing}
            onPress={handleClearAll}
          >
            Clear all
          </GaiaButton>
        )}
        <GaiaButton
          size="sm"
          onPress={() => setIsAddModalOpen(true)}
          variant="primary"
        >
          <PlusSignIcon className="size-4" />
          Add memory
        </GaiaButton>
      </div>

      {rows}

      {!isSearching && totalPages > 1 && (
        <div className="flex items-center justify-end gap-2">
          <span className="text-xs text-ink-faint">
            Page {page} of {totalPages}
          </span>
          <GaiaButton
            isIconOnly
            size="sm"
            variant="default-soft"
            aria-label="Previous page"
            isDisabled={page <= 1}
            onPress={() => list.setPage(page - 1)}
          >
            <ChevronLeft className="size-4" />
          </GaiaButton>
          <GaiaButton
            isIconOnly
            size="sm"
            variant="default-soft"
            aria-label="Next page"
            isDisabled={page >= totalPages}
            onPress={() => list.setPage(page + 1)}
          >
            <ChevronRight className="size-4" />
          </GaiaButton>
        </div>
      )}

      <AddMemoryModal
        isOpen={isAddModalOpen}
        onClose={() => setIsAddModalOpen(false)}
        onMemoryAdded={handleChanged}
      />
      <EditMemoryModal
        memory={actions.editingMemory}
        onClose={() => actions.setEditingMemory(null)}
        onSaved={handleChanged}
      />
      <ConfirmationDialog {...actions.confirmationProps} />
      <ConfirmationDialog {...confirmationProps} />
    </div>
  );
}
