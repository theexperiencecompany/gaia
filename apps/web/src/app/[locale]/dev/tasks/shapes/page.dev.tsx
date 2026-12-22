"use client";

import { useSearchParams } from "next/navigation";
import { Suspense, useState } from "react";

import { LinkButton } from "@/components/shared/LinkButton";
import {
  DEFAULT_PANEL_STYLE,
  type PanelStyle,
  PanelStyleContext,
} from "../panelStyle";
import Segmented from "../Segmented";
import TaskPanel from "../TaskPanel";
import TasksBoard from "../TasksBoard";
import type { Task } from "../taskModel";
import { SHAPE_GROUPS, SHAPE_TASKS, type Shape } from "./shapeTasks";

const PATH = "/dev/tasks/shapes";

const NOTES: { key: PanelStyle["note"]; label: string }[] = [
  { key: "edge", label: "Note at the edge" },
  { key: "title", label: "Note under title" },
];
const RECORDS: { key: PanelStyle["record"]; label: string }[] = [
  { key: "folded", label: "Runs folded" },
  { key: "open", label: "Runs open" },
];

/** One panel at the sidebar's real width. It holds its own copy, so an edit redraws only itself. */
function ShapePanel({ note, task: { id } }: Shape) {
  const [tasks, setTasks] = useState(SHAPE_TASKS);
  const task = tasks.find((item) => item.id === id);
  const change = (next: Task) =>
    setTasks((current) =>
      current.map((item) => (item.id === next.id ? next : item)),
    );
  if (!task) return null;
  return (
    <figure className="w-[350px] space-y-2">
      <figcaption className="px-1 text-[13px] text-zinc-500">{note}</figcaption>
      <div className="max-h-[46rem] overflow-hidden rounded-2xl bg-secondary-bg pt-4 [&>div]:h-auto [&>div]:max-h-[45rem]">
        <TaskPanel
          task={task}
          childTasks={tasks.filter((item) => item.parentId === id)}
          related={tasks.filter((item) => task.related?.includes(item.id))}
          onChange={change}
          onAnswer={(answered) =>
            change({
              ...answered,
              ask: undefined,
              waitingOn: undefined,
              state: "running",
            })
          }
          onDelete={() => undefined}
          onOpen={() => undefined}
          onToggleDone={(child) =>
            change({
              ...child,
              state: child.state === "done" ? "open" : "done",
            })
          }
          onAcceptOffer={() => undefined}
        />
      </div>
    </figure>
  );
}

function AllPanels() {
  const [style, setStyle] = useState(DEFAULT_PANEL_STYLE);
  return (
    <div className="dark h-full w-full overflow-y-auto bg-primary-bg px-8 pt-14 pb-24 text-zinc-100">
      <div className="mb-10 flex flex-wrap items-center gap-4">
        <h1 className="text-2xl font-semibold tracking-[-0.02em] text-white">
          Every kind of task
        </h1>
        <LinkButton href={`${PATH}?view=list`} size="sm" variant="default-soft">
          See them in the list
        </LinkButton>
        <div className="w-72">
          <Segmented
            label="Note"
            options={NOTES}
            value={style.note}
            onChange={(note) => setStyle({ ...style, note })}
          />
        </div>
        <div className="w-56">
          <Segmented
            label="Runs"
            options={RECORDS}
            value={style.record}
            onChange={(record) => setStyle({ ...style, record })}
          />
        </div>
      </div>
      <PanelStyleContext.Provider value={style}>
        <div className="space-y-14">
          {SHAPE_GROUPS.map((group) => (
            <section
              key={group.id}
              aria-labelledby={`shapes-${group.id}`}
              className="space-y-4"
            >
              <h2
                id={`shapes-${group.id}`}
                className="text-[17px] font-semibold text-zinc-50"
              >
                {group.title}
              </h2>
              <div className="flex flex-wrap items-start gap-5">
                {group.shapes.map((shape) => (
                  <ShapePanel key={shape.task.id} {...shape} />
                ))}
              </div>
            </section>
          ))}
        </div>
      </PanelStyleContext.Provider>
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
