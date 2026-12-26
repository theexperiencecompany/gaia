import {
  Accordion,
  accordionVariants,
  Box,
  Chip,
  ProgressBar,
  Text,
  toneVariants,
} from "@card-kit";
import { useIntegrationLookup } from "@card-kit/app";
import {
  Cancel01Icon,
  CheckmarkCircle02Icon,
  DashedLineCircleIcon,
  Loading03Icon,
} from "@icons";
import { useEffect, useMemo, useRef } from "react";
import type { TodoProgressData, TodoProgressItem } from "../chat";
import { toTitleCase } from "../utils/formatters";
import { surfaceVariants } from "./surface";

const accordionStyles = accordionVariants({ density: "compact" });

/** Resolver mapping a todo_progress source to its display label. */
type SourceLabel = (source: string) => string;

interface TodoProgressCardProps {
  todo_progress: TodoProgressData;
  /**
   * When true, in_progress todos animate their spinner. Default false so
   * historical messages with stale in_progress state (interrupted runs,
   * crashed agents) don't spin forever on page reload.
   */
  isStreaming?: boolean;
}

const STATUS_ICON_MAP: Record<
  TodoProgressItem["status"],
  React.ComponentType<{ className?: string }>
> = {
  completed: CheckmarkCircle02Icon,
  in_progress: Loading03Icon,
  pending: DashedLineCircleIcon,
  cancelled: Cancel01Icon,
};

const STATUS_COLOR: Record<TodoProgressItem["status"], string> = {
  completed: "text-success",
  in_progress: "text-accent",
  pending: "text-ink-ghost",
  cancelled: "text-ink-ghost",
};

function getProgressColor(
  pct: number,
): "default" | "accent" | "warning" | "success" {
  if (pct >= 100) return "success";
  if (pct >= 60) return "warning";
  if (pct > 0) return "accent";
  return "default";
}

function TaskRow({
  todo,
  isStreaming,
}: Readonly<{
  todo: TodoProgressItem;
  isStreaming?: boolean;
}>) {
  const StatusIcon = STATUS_ICON_MAP[todo.status];
  // Only spin while the stream is live. Historical messages may carry stale
  // in_progress todos (interrupted runs); spinning those forever lies to the
  // user about ongoing work.
  const shouldSpin = todo.status === "in_progress" && isStreaming;
  return (
    <Box className="flex items-start gap-2">
      <Box className={`shrink-0 mt-0.5 ${shouldSpin ? "animate-spin" : ""}`}>
        <StatusIcon className={`size-4 ${STATUS_COLOR[todo.status]}`} />
      </Box>
      <Text
        className={`text-xs leading-relaxed ${todo.status === "cancelled" ? "line-through text-ink-ghost" : "text-ink-body"}`}
      >
        {todo.content}
      </Text>
    </Box>
  );
}

function SourceTaskList({
  todos,
  isStreaming,
}: Readonly<{
  todos: TodoProgressItem[];
  isStreaming?: boolean;
}>) {
  return (
    <Box className="space-y-1.5">
      {todos.map((todo) => (
        <TaskRow key={todo.id} todo={todo} isStreaming={isStreaming} />
      ))}
    </Box>
  );
}

export function TodoProgressCard({
  todo_progress,
  isStreaming,
}: Readonly<TodoProgressCardProps>) {
  const { getIntegrationName } = useIntegrationLookup();
  const sources = Object.keys(todo_progress);

  // Custom MCP integrations stream their raw integration id as the source —
  // prefer the backend display name, fall back to client-side lookup (older
  // messages), then the raw id, title-cased so lowercase ids read cleanly.
  const getSourceLabel: SourceLabel = (source) =>
    toTitleCase(
      todo_progress[source]?.integration_name ??
        getIntegrationName(source) ??
        source,
    );

  if (sources.length === 0) return null;

  const activeSources = sources.filter(
    (s) => todo_progress[s]?.todos && todo_progress[s].todos.length > 0,
  );
  if (activeSources.length === 0) return null;

  if (activeSources.length === 1) {
    return (
      <SingleSourceCard
        source={activeSources[0]}
        todos={todo_progress[activeSources[0]].todos}
        isStreaming={isStreaming}
        getSourceLabel={getSourceLabel}
      />
    );
  }

  return (
    <MultiSourceAccordion
      activeSources={activeSources}
      todo_progress={todo_progress}
      isStreaming={isStreaming}
      getSourceLabel={getSourceLabel}
    />
  );
}

function SingleSourceCard({
  source,
  todos,
  isStreaming,
  getSourceLabel,
}: Readonly<{
  source: string;
  todos: TodoProgressItem[];
  isStreaming?: boolean;
  getSourceLabel: SourceLabel;
}>) {
  const completedCount = todos.filter((t) => t.status === "completed").length;
  const pct = todos.length > 0 ? (completedCount / todos.length) * 100 : 0;
  const progressColor = getProgressColor(pct);

  return (
    <Box
      className={surfaceVariants({
        tone: "panel",
        className: "mt-2 mb-2 animate-scale-in w-full max-w-96",
      })}
    >
      <Box className="flex items-center justify-between mb-2">
        <Text className="text-xs font-medium text-ink-muted">
          {getSourceLabel(source)}
        </Text>
        <Chip size="sm" variant="soft" className="bg-control">
          <Chip.Label
            className={toneVariants({ tone: "muted", className: "text-xs" })}
          >
            {completedCount}/{todos.length}
          </Chip.Label>
        </Chip>
      </Box>
      <ProgressBar value={pct} color={progressColor} className="mb-3" />
      <SourceTaskList todos={todos} isStreaming={isStreaming} />
    </Box>
  );
}

function MultiSourceAccordion({
  activeSources,
  todo_progress,
  isStreaming,
  getSourceLabel,
}: Readonly<{
  activeSources: string[];
  todo_progress: TodoProgressData;
  isStreaming?: boolean;
  getSourceLabel: SourceLabel;
}>) {
  const prevDataRef = useRef<TodoProgressData>({});

  const defaultExpandedKey = useMemo(() => {
    let latest: string | null = null;
    for (const key of activeSources) {
      if (todo_progress[key] !== prevDataRef.current[key]) {
        latest = key;
      }
    }
    return latest ?? activeSources[activeSources.length - 1];
  }, [activeSources, todo_progress]);

  useEffect(() => {
    prevDataRef.current = todo_progress;
  }, [todo_progress]);

  return (
    <Box
      className={surfaceVariants({
        tone: "panel",
        pad: "none",
        className: "mt-2 mb-2 animate-scale-in p-1 w-full max-w-96",
      })}
    >
      <Accordion defaultExpandedKeys={[defaultExpandedKey]}>
        {activeSources.map((source) => {
          const todos = todo_progress[source].todos;
          const completedCount = todos.filter(
            (t) => t.status === "completed",
          ).length;
          const pct =
            todos.length > 0 ? (completedCount / todos.length) * 100 : 0;
          const progressColor = getProgressColor(pct);

          return (
            <Accordion.Item key={source} id={source} className="px-2">
              <Accordion.Heading>
                <Accordion.Trigger className={accordionStyles.trigger()}>
                  <Box className="flex items-center gap-2 w-full pr-1">
                    <Text className="text-xs font-medium text-ink-muted min-w-0 flex-1 truncate">
                      {getSourceLabel(source)}
                    </Text>
                    <ProgressBar
                      value={pct}
                      color={progressColor}
                      className="w-16 shrink-0"
                    />
                    <Chip
                      size="sm"
                      variant="soft"
                      className="shrink-0 bg-control"
                    >
                      <Chip.Label
                        className={toneVariants({
                          tone: "faint",
                          className: "text-xs",
                        })}
                      >
                        {completedCount}/{todos.length}
                      </Chip.Label>
                    </Chip>
                  </Box>
                  <Accordion.Indicator
                    className={toneVariants({
                      tone: "faint",
                      className: "size-3",
                    })}
                  />
                </Accordion.Trigger>
              </Accordion.Heading>
              <Accordion.Panel>
                <Box className="pb-2">
                  <SourceTaskList todos={todos} isStreaming={isStreaming} />
                </Box>
              </Accordion.Panel>
            </Accordion.Item>
          );
        })}
      </Accordion>
    </Box>
  );
}
