"use client";

import { Delete02Icon } from "@icons";
import { isTrackedTodo } from "@shared/todos";
import { formatDistanceToNow } from "date-fns";
import Link from "next/link";
import type React from "react";
import { GaiaButton } from "@/components/shared/GaiaButton";
import { PanelRowGroup } from "@/components/shared/PanelRowGroup";
import { SidebarContent, SidebarFooter } from "@/components/ui/sidebar";
import { useCurrentUser } from "@/features/auth/hooks/useCurrentUser";
import CanvasViewer from "@/features/todo/components/CanvasViewer";
import { OpenTodoChatButton } from "@/features/todo/components/OpenTodoChatButton";
import { SubscriptionGateLine } from "@/features/todo/components/SubscriptionGateLine";
import { SubscriptionLifetimeLine } from "@/features/todo/components/SubscriptionLifetimeLine";
import { SubTodosSection } from "@/features/todo/components/SubTodosSection";
import SubtaskManager from "@/features/todo/components/shared/SubtaskManager";
import TodoFieldsRow from "@/features/todo/components/shared/TodoFieldsRow";
import {
  TodoSidebarDescription,
  TodoSidebarTitle,
} from "@/features/todo/components/TodoSidebarEditors";
import WorkflowSection from "@/features/todo/components/WorkflowSection";
import { TODO_GATES_HEADING } from "@/features/todo/constants";
import { useTodoSidebar } from "@/features/todo/hooks/useTodoSidebar";
import type {
  Priority,
  Project,
  Todo,
  TodoUpdate,
} from "@/types/features/todoTypes";

interface TodoSidebarProps {
  todo: Todo | null;
  onUpdate: (todoId: string, updates: TodoUpdate) => void;
  onDelete: (todoId: string) => void;
  projects: Project[];
}

export const TodoSidebar: React.FC<TodoSidebarProps> = ({
  todo,
  onUpdate,
  onDelete,
  projects,
}) => {
  const user = useCurrentUser();
  const {
    handleToggleComplete,
    handleDelete,
    handleSubtasksChange,
    handleTitleSave,
    handleDescriptionSave,
    handleFieldChange,
    handleWorkflowLinked,
  } = useTodoSidebar({ todo, onUpdate, onDelete });
  const userTimezone = user?.timezone ?? undefined;

  if (!todo) return null;
  const gatedSubscriptions = todo.trigger_subscriptions.flatMap(
    (subscription) =>
      subscription.gate ? [{ ...subscription, gate: subscription.gate }] : [],
  );

  return (
    <div className="flex h-full flex-col">
      <SidebarContent className="flex-1 overflow-y-auto pl-6 pr-3 outline-0">
        <div className="space-y-4 pt-4">
          <TodoSidebarTitle
            title={todo.title}
            completed={todo.completed}
            priority={todo.priority}
            onToggleComplete={handleToggleComplete}
            onSave={handleTitleSave}
          />
          <TodoSidebarDescription
            description={todo.description}
            completed={todo.completed}
            onSave={handleDescriptionSave}
          />

          {todo.parent_todo_id && (
            <p className="text-xs text-zinc-500">
              Sub-todo of{" "}
              <Link
                href={`/todos?todoId=${todo.parent_todo_id}`}
                className="font-mono text-zinc-300 hover:underline"
              >
                {todo.parent_todo_id}
              </Link>
            </p>
          )}

          {gatedSubscriptions.length > 0 && (
            <section className="space-y-2" aria-label={TODO_GATES_HEADING}>
              <p className="text-xs font-medium text-zinc-400">
                {TODO_GATES_HEADING}
              </p>
              <PanelRowGroup>
                {gatedSubscriptions.map(({ id, trigger_name, gate }) => (
                  <SubscriptionGateLine
                    // The stored text resets the line's draft once a save comes back.
                    key={`${id}:${gate.display_condition}`}
                    todoId={todo.id}
                    subscriptionId={id}
                    triggerName={trigger_name}
                    gate={gate}
                  />
                ))}
              </PanelRowGroup>
            </section>
          )}

          {/* Canvas working memory — only for gaia-tracked todos */}
          {isTrackedTodo(todo) && (
            <PanelRowGroup>
              {todo.trigger_subscriptions.map((subscription) => (
                <SubscriptionLifetimeLine
                  key={`${subscription.id}:lifetime`}
                  subscription={subscription}
                  timeZone={userTimezone}
                />
              ))}
              <CanvasViewer todoId={todo.id} todoTitle={todo.title} />
            </PanelRowGroup>
          )}

          {isTrackedTodo(todo) && !todo.parent_todo_id && (
            <SubTodosSection
              parentTodoId={todo.id}
              openCount={todo.sub_todo_count}
            />
          )}

          {/* Editable Fields */}
          <div className="py-2">
            <TodoFieldsRow
              todo={todo}
              projects={projects}
              onPriorityChange={(priority: Priority) =>
                handleFieldChange("priority", priority)
              }
              onProjectChange={(projectId: string | undefined) =>
                handleFieldChange("project_id", projectId)
              }
              onDateChange={(date: string | undefined, timezone?: string) => {
                handleFieldChange("due_date", date);
                if (timezone) handleFieldChange("due_date_timezone", timezone);
              }}
              onLabelsChange={(labels: string[]) =>
                handleFieldChange("labels", labels)
              }
              userTimezone={userTimezone}
            />
          </div>

          <div
            className={`py-4 border-y-1 border-zinc-800 ${todo?.subtasks?.length > 0 ? "pt-6r" : ""}`}
          >
            <SubtaskManager
              subtasks={todo.subtasks}
              onSubtasksChange={handleSubtasksChange}
            />
          </div>

          {/* Tracked todos run on the agent from their canvas, never a workflow */}
          {!isTrackedTodo(todo) && (
            <WorkflowSection
              key={todo.id}
              hideBg={true}
              todoId={todo.id}
              onWorkflowLinked={handleWorkflowLinked}
            />
          )}
        </div>
      </SidebarContent>

      <SidebarFooter className="p-3">
        <div className="flex items-center justify-between">
          <div className="py-2">
            <span className="text-xs text-zinc-600">
              Created{" "}
              {formatDistanceToNow(new Date(todo.created_at), {
                addSuffix: true,
              })}
            </span>
          </div>

          <div className="flex items-center gap-2">
            {isTrackedTodo(todo) && <OpenTodoChatButton todoId={todo.id} />}
            <GaiaButton
              variant="danger-soft"
              type="button"
              isIconOnly
              size="sm"
              onPress={handleDelete}
              aria-label="Delete todo"
            >
              <Delete02Icon className="size-5" />
            </GaiaButton>
          </div>
        </div>
      </SidebarFooter>
    </div>
  );
};
