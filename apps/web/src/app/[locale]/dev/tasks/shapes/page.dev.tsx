"use client";

import { useSearchParams } from "next/navigation";
import { Suspense, useState } from "react";

import { LinkButton } from "@/components/shared/LinkButton";
import { type PropertyNames, PropertyNamesContext } from "../Property";
import Segmented from "../Segmented";
import TaskPanel from "../TaskPanel";
import TasksBoard from "../TasksBoard";
import type { Task } from "../taskModel";
import { SHAPE_GROUPS, SHAPE_TASKS, type ShapeGroup } from "./shapeTasks";

const PATH = "/dev/tasks/shapes";

const NAMES: { key: PropertyNames; label: string }[] = [
  { key: "hidden", label: "No names" },
  { key: "shown", label: "Names" },
];

/** One group's panels at the sidebar's real width, side by side and editable. */
function PanelRow({
  group,
  tasks,
  onChange,
}: {
  group: ShapeGroup;
  tasks: Task[];
  onChange: (task: Task) => void;
}) {
  return (
    <section aria-labelledby={`shapes-${group.id}`} className="space-y-4">
      <h2
        id={`shapes-${group.id}`}
        className="text-[17px] font-semibold text-zinc-50"
      >
        {group.title}
      </h2>
      <div className="flex flex-wrap items-start gap-5">
        {group.shapes.map(({ note, task: { id } }) => {
          const task = tasks.find((item) => item.id === id);
          if (!task) return null;
          return (
            <figure key={id} className="w-[350px] space-y-2">
              <figcaption className="px-1 text-[13px] text-zinc-500">
                {note}
              </figcaption>
              <div className="max-h-[46rem] overflow-hidden rounded-2xl bg-secondary-bg pt-4 [&>div]:h-auto [&>div]:max-h-[45rem]">
                <TaskPanel
                  task={task}
                  childTasks={tasks.filter((item) => item.parentId === id)}
                  related={tasks.filter((item) =>
                    task.related?.includes(item.id),
                  )}
                  onChange={onChange}
                  onAnswer={(answered) =>
                    onChange({
                      ...answered,
                      ask: undefined,
                      waitingOn: undefined,
                      state: "running",
                    })
                  }
                  onDelete={() => undefined}
                  onOpen={() => undefined}
                  onToggleDone={(child) =>
                    onChange({
                      ...child,
                      state: child.state === "done" ? "open" : "done",
                    })
                  }
                  onAcceptOffer={() => undefined}
                />
              </div>
            </figure>
          );
        })}
      </div>
    </section>
  );
}

function AllPanels() {
  const [tasks, setTasks] = useState(SHAPE_TASKS);
  const [names, setNames] = useState<PropertyNames>("hidden");
  return (
    <div className="dark h-full w-full overflow-y-auto bg-primary-bg px-8 pt-14 pb-24 text-zinc-100">
      <div className="mb-10 flex items-center gap-4">
        <h1 className="text-2xl font-semibold tracking-[-0.02em] text-white">
          Every kind of task
        </h1>
        <LinkButton href={`${PATH}?view=list`} size="sm" variant="default-soft">
          See them in the list
        </LinkButton>
        <div className="w-48">
          <Segmented
            label="Property names"
            options={NAMES}
            value={names}
            onChange={setNames}
          />
        </div>
      </div>
      <PropertyNamesContext.Provider value={names}>
        <div className="space-y-14">
          {SHAPE_GROUPS.map((group) => (
            <PanelRow
              key={group.id}
              group={group}
              tasks={tasks}
              onChange={(next) =>
                setTasks((current) =>
                  current.map((item) => (item.id === next.id ? next : item)),
                )
              }
            />
          ))}
        </div>
      </PropertyNamesContext.Provider>
    </div>
  );
}

function Shapes() {
  if (useSearchParams().get("view") !== "list") return <AllPanels />;
  return (
    <TasksBoard
      initialTasks={SHAPE_TASKS}
      initialOpenId="s-inbox"
      belowHeading={
        <LinkButton href={PATH} size="sm" variant="default-soft">
          See every panel at once
        </LinkButton>
      }
    />
  );
}

/** Every shape a task takes: all panels at once, or ?view=list for the real page. */
export default function TaskShapesPage() {
  return (
    <Suspense>
      <Shapes />
    </Suspense>
  );
}
