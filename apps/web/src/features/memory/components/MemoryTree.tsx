"use client";

import { Skeleton, Spinner } from "@heroui/react";
import { Folder01Icon } from "@icons";
import type { MemoryEntry, MemoryTreeNode } from "@shared/api/generated";
import { surfaceVariants } from "@shared/cards/surface";
import { useCallback, useEffect, useEffectEvent, useState } from "react";
import { Press } from "@/components/card-kit/press";
import { ConfirmationDialog } from "@/components/shared/ConfirmationDialog";
import { EmptyState } from "@/components/shared/EmptyState";
import { ChevronRight } from "@/components/shared/icons";
import { memoryApi } from "@/features/memory/api/memoryApi";
import { EditMemoryModal } from "@/features/memory/components/EditMemoryModal";
import { MemoryRow } from "@/features/memory/components/MemoryRow";
import { useMemoryActions } from "@/features/memory/hooks/useMemoryActions";
import { cn } from "@/lib/utils";

interface MemoryTreeProps {
  readonly onChanged: () => void;
  /** Goes up when an import has changed the memories. */
  readonly importsRead: number;
}

export function MemoryTree({ onChanged, importsRead }: MemoryTreeProps) {
  const [tree, setTree] = useState<MemoryTreeNode[]>([]);
  const [loading, setLoading] = useState(true);

  const fetchTree = useCallback(async () => {
    try {
      const response = await memoryApi.getTree();
      setTree(response.tree ?? []);
    } catch {
      setTree([]);
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    fetchTree();
  }, [fetchTree]);

  const reread = useEffectEvent(fetchTree);
  useEffect(() => {
    if (importsRead > 0) void reread();
  }, [importsRead]);

  const handleChanged = useCallback(() => {
    fetchTree();
    onChanged();
  }, [fetchTree, onChanged]);

  const actions = useMemoryActions(handleChanged);

  if (loading) {
    return (
      <div className="space-y-2">
        <Skeleton className="h-11 w-full rounded-2xl" />
        <Skeleton className="h-11 w-full rounded-2xl" />
        <Skeleton className="h-11 w-2/3 rounded-2xl" />
      </div>
    );
  }

  if (tree.length === 0) {
    return (
      <EmptyState
        pose="folder"
        title="No memories filed yet"
        description="GAIA sorts what it learns about you into folders as you talk."
      />
    );
  }

  return (
    <div
      className={surfaceVariants({
        pad: "none",
        className: "overflow-hidden py-1",
      })}
    >
      {tree.map((node) => (
        <TreeFolder key={node.path} node={node} depth={0} actions={actions} />
      ))}
      <EditMemoryModal
        memory={actions.editingMemory}
        onClose={() => actions.setEditingMemory(null)}
        onSaved={handleChanged}
      />
      <ConfirmationDialog {...actions.confirmationProps} />
    </div>
  );
}

interface TreeFolderProps {
  readonly node: MemoryTreeNode;
  readonly depth: number;
  readonly actions: ReturnType<typeof useMemoryActions>;
}

function TreeFolder({ node, depth, actions }: TreeFolderProps) {
  const [expanded, setExpanded] = useState(false);
  const [memories, setMemories] = useState<MemoryEntry[] | null>(node.memories);
  const [loadingMemories, setLoadingMemories] = useState(false);

  // A tree refetch yields a new `node` — resync the lazily-loaded list so a
  // stale copy of the old node's memories isn't kept around. Render-phase
  // adjustment (React: "adjusting state when a prop changes").
  const [prevNode, setPrevNode] = useState(node);
  if (node !== prevNode) {
    setPrevNode(node);
    setMemories(node.memories);
  }

  const handleForget = useCallback(
    async (target: MemoryEntry) => {
      if (await actions.forgetMemory(target)) {
        setMemories(
          (previous) => previous?.filter((m) => m.id !== target.id) ?? null,
        );
      }
    },
    [actions],
  );

  const handleToggle = async () => {
    const next = !expanded;
    setExpanded(next);
    if (next && memories === null) {
      setLoadingMemories(true);
      try {
        const response = await memoryApi.listMemories({
          category: node.path,
          page_size: 50,
        });
        setMemories(response.memories ?? []);
      } catch {
        setMemories([]);
      } finally {
        setLoadingMemories(false);
      }
    }
  };

  return (
    <div>
      <Press
        onPress={handleToggle}
        className="flex w-full items-center gap-2 px-4 py-2.5 text-left transition-colors hover:bg-tint"
        style={{ paddingLeft: `${16 + depth * 24}px` }}
      >
        <ChevronRight
          className={cn(
            "size-4 shrink-0 text-ink-faint transition-transform",
            expanded && "rotate-90",
          )}
        />
        <Folder01Icon className="size-4 shrink-0 text-ink-muted" />
        <span className="min-w-0 flex-1 truncate text-sm text-ink">
          {node.name}
        </span>
        <span className="shrink-0 text-xs text-ink-faint">{node.count}</span>
      </Press>

      {expanded && (
        <div>
          {node.children.map((child) => (
            <TreeFolder
              key={child.path}
              node={child}
              depth={depth + 1}
              actions={actions}
            />
          ))}
          {loadingMemories && (
            <div
              className="py-2"
              style={{ paddingLeft: `${40 + depth * 24}px` }}
            >
              <Spinner size="sm" />
            </div>
          )}
          {memories && memories.length > 0 && (
            <div style={{ paddingLeft: `${24 + depth * 24}px` }}>
              {memories.map((memory) => (
                <MemoryRow
                  key={memory.id}
                  memory={memory}
                  isDeleting={actions.deletingId === memory.id}
                  onEdit={actions.setEditingMemory}
                  onForget={handleForget}
                />
              ))}
            </div>
          )}
          {memories?.length === 0 &&
            node.children.length === 0 &&
            !loadingMemories && (
              <div style={{ paddingLeft: `${40 + depth * 24}px` }}>
                <EmptyState
                  size="line"
                  title="Nothing here yet"
                  align="start"
                />
              </div>
            )}
        </div>
      )}
    </div>
  );
}
