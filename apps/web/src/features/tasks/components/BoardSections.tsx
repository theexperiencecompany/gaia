"use client";

import type { TaskCreateRequest } from "@shared/api/generated";

import { GaiaButton } from "@/components/shared/GaiaButton";
import { NewTodoRow } from "@/features/tasks/components/NewTask";
import OwnerSection from "@/features/tasks/components/OwnerSection";
import type { Task } from "@/features/tasks/model/taskModel.types";
import type { TaskView } from "@/features/tasks/model/viewModel";

/** Everything that asks nothing of you: your own to-dos, then what GAIA is doing. */
export function BoardSections({
  view,
  mine,
  gaias,
  isTyping,
  onTyping,
  onAdd,
  onNew,
  onToggleDone,
  onOpen,
  older,
}: {
  view: TaskView;
  mine: Task[];
  gaias: Task[];
  /** A to-do is being typed straight into your list. */
  isTyping: boolean;
  onTyping: (isOn: boolean) => void;
  onAdd: (request: TaskCreateRequest) => Promise<void>;
  /** Opens the new-task window for something GAIA does. */
  onNew: () => void;
  onToggleDone: (task: Task) => void;
  onOpen: (task: Task) => void;
  /** Set while there are finished tasks further back. */
  older?: { isLoading: boolean; onShow: () => void };
}) {
  return (
    <>
      {view.owner !== "gaia" && (
        <OwnerSection
          id="mine"
          category="todos"
          view={view}
          title="Your to-dos"
          repeatingTitle="Repeating tasks"
          emptyLine="Nothing to do."
          tasks={mine}
          onToggleDone={onToggleDone}
          onOpen={onOpen}
          onNew={() => onTyping(true)}
          draftRow={
            isTyping && (
              <NewTodoRow
                onCreate={(request) => {
                  // The API client says why one isn't added.
                  onAdd(request).catch(() => undefined);
                }}
                onDone={() => onTyping(false)}
              />
            )
          }
        />
      )}
      {view.owner !== "you" && (
        <OwnerSection
          id="gaia"
          category="gaia"
          view={view}
          title="What GAIA is doing"
          repeatingTitle="Repeating"
          emptyLine="Nothing yet. Hand it anything."
          tasks={gaias}
          onToggleDone={onToggleDone}
          onOpen={onOpen}
          onNew={onNew}
        />
      )}
      {older && (
        <GaiaButton
          size="sm"
          variant="quiet"
          tone="muted"
          isPending={older.isLoading}
          onPress={older.onShow}
          className="text-sm"
        >
          Show older finished tasks
        </GaiaButton>
      )}
    </>
  );
}
