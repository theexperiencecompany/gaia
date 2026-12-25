"use client";

import { Checkbox } from "@heroui/react";
import { Cancel01Icon, PlusSignIcon, Tick02Icon } from "@icons";
import { useState } from "react";
import { Press } from "@/components/card-kit/press";
import { GaiaButton } from "@/components/shared/GaiaButton";
import { shapeVariants } from "@/components/shared/shape";
import { Input } from "@/components/ui/input";
import { cn } from "@/lib/utils";
import type { SubTask } from "@/types/features/todoTypes";

interface SubtaskManagerProps {
  subtasks: SubTask[];
  onSubtasksChange: (subtasks: SubTask[]) => void;
  className?: string;
}

export default function SubtaskManager({
  subtasks,
  onSubtasksChange,
  className,
}: Readonly<SubtaskManagerProps>) {
  const [newSubtaskTitle, setNewSubtaskTitle] = useState("");
  const [editingSubtaskId, setEditingSubtaskId] = useState<string | null>(null);
  const [editingTitle, setEditingTitle] = useState("");

  const handleAddSubtask = () => {
    if (!newSubtaskTitle.trim()) return;

    const newSubtask: SubTask = {
      id: Date.now().toString(),
      title: newSubtaskTitle.trim(),
      completed: false,
      created_at: new Date().toISOString(),
    };

    onSubtasksChange([...subtasks, newSubtask]);
    setNewSubtaskTitle("");
  };

  const handleToggleSubtask = (subtaskId: string) => {
    const updatedSubtasks = subtasks.map((subtask) =>
      subtask.id === subtaskId
        ? { ...subtask, completed: !subtask.completed }
        : subtask,
    );
    onSubtasksChange(updatedSubtasks);
  };

  const handleDeleteSubtask = (subtaskId: string) => {
    const updatedSubtasks = subtasks.filter(
      (subtask) => subtask.id !== subtaskId,
    );
    onSubtasksChange(updatedSubtasks);
  };

  const handleStartEdit = (subtask: SubTask) => {
    setEditingSubtaskId(subtask.id);
    setEditingTitle(subtask.title);
  };

  const handleSaveEdit = () => {
    if (!editingTitle.trim() || !editingSubtaskId) return;

    const updatedSubtasks = subtasks.map((subtask) =>
      subtask.id === editingSubtaskId
        ? { ...subtask, title: editingTitle.trim() }
        : subtask,
    );
    onSubtasksChange(updatedSubtasks);
    setEditingSubtaskId(null);
    setEditingTitle("");
  };

  const handleCancelEdit = () => {
    setEditingSubtaskId(null);
    setEditingTitle("");
  };

  const handleKeyDown = (
    e: React.KeyboardEvent<HTMLInputElement>,
    action: "add" | "edit",
  ) => {
    if (e.key === "Enter") {
      e.preventDefault();
      if (action === "add") {
        handleAddSubtask();
      } else {
        handleSaveEdit();
      }
    } else if (e.key === "Escape" && action === "edit") {
      handleCancelEdit();
    }
  };

  return (
    <div className={cn("space-y-3", className)}>
      {/* Checklist header */}
      {subtasks.length > 0 && (
        <div className="flex items-center justify-between text-sm text-ink-faint">
          <span>Checklist</span>
          <span>
            {" "}
            ({subtasks.filter((s) => s.completed).length}/{subtasks.length})
          </span>
        </div>
      )}

      {/* Add New Subtask */}
      <div className="flex gap-2">
        <div className="relative flex-1">
          <Input
            placeholder="Add a checklist item..."
            value={newSubtaskTitle}
            onChange={(e) => setNewSubtaskTitle(e.target.value)}
            onKeyDown={(e) => handleKeyDown(e, "add")}
            className="h-9"
          />
        </div>
        <GaiaButton
          isIconOnly
          variant="default-soft"
          className="size-9 min-w-9"
          aria-label="Add checklist item"
          onPress={handleAddSubtask}
          isDisabled={!newSubtaskTitle.trim()}
        >
          <PlusSignIcon size={16} />
        </GaiaButton>
      </div>

      {/* Existing checklist items */}
      {subtasks.length > 0 && (
        <div className="space-y-2">
          {subtasks.map((subtask) => (
            <div
              key={subtask.id}
              className="group hover:bg-tint flex items-center rounded-xl transition-colors p-2"
            >
              <Checkbox
                isSelected={subtask.completed}
                onChange={() => handleToggleSubtask(subtask.id)}
                className={shapeVariants({
                  shape: "pill",
                  className: "flex-shrink-0",
                })}
              >
                <Checkbox.Content>
                  <Checkbox.Control>
                    <Checkbox.Indicator />
                  </Checkbox.Control>
                </Checkbox.Content>
              </Checkbox>

              {editingSubtaskId === subtask.id ? (
                <div className="flex flex-1 gap-2">
                  <Input
                    value={editingTitle}
                    onChange={(e) => setEditingTitle(e.target.value)}
                    onKeyDown={(e) => handleKeyDown(e, "edit")}
                    className="h-7"
                    autoFocus
                  />
                  <GaiaButton
                    isIconOnly
                    size="sm"
                    variant="ghost"
                    tone="muted"
                    aria-label="Save checklist item"
                    onPress={handleSaveEdit}
                    isDisabled={!editingTitle.trim()}
                  >
                    <Tick02Icon />
                  </GaiaButton>
                  <GaiaButton
                    isIconOnly
                    size="sm"
                    variant="ghost"
                    tone="muted"
                    aria-label="Cancel editing"
                    onPress={handleCancelEdit}
                  >
                    <Cancel01Icon size={12} />
                  </GaiaButton>
                </div>
              ) : (
                <>
                  <Press
                    onPress={() => handleStartEdit(subtask)}
                    className={cn(
                      "flex-1 cursor-pointer p-0 text-left text-sm text-ink select-none",
                      subtask.completed && "text-ink-faint line-through",
                    )}
                  >
                    {subtask.title}
                  </Press>
                  <GaiaButton
                    isIconOnly
                    size="sm"
                    variant="ghost"
                    tone="faint"
                    aria-label={`Delete ${subtask.title}`}
                    onPress={() => handleDeleteSubtask(subtask.id)}
                    className="opacity-0 group-hover:opacity-100 focus-visible:opacity-100"
                  >
                    <Cancel01Icon size={14} />
                  </GaiaButton>
                </>
              )}
            </div>
          ))}
        </div>
      )}
    </div>
  );
}
