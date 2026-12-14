"use client";

import { useState } from "react";

import { GaiaButton } from "@/components/shared/GaiaButton";
import { cn } from "@/lib/utils";
import { DEMO_TASKS } from "../demoTasks";
import Segmented from "../Segmented";
import TaskPanel from "../TaskPanel";
import type { Task } from "../taskModel";

type Frame = "sidebar" | "wide" | "modal";

const FRAMES: { key: Frame; label: string }[] = [
  { key: "sidebar", label: "Sidebar" },
  { key: "wide", label: "Wide sidebar" },
  { key: "modal", label: "Modal" },
];

/** What each frame is for, in one line under the switch. */
const FRAME_NOTE: Record<Frame, string> = {
  sidebar:
    "Today: 350px beside the list. The list stays usable; long records scroll.",
  wide: "A Linear-style peek: 560px, still beside the list, room for runs and long briefs.",
  modal:
    "The old workflow window: centred, the record in its own column. The list is covered.",
};

const PICKS = ["morning-brief", "inbox-desk", "dentist", "lease", "invoices"];

const byId = (id: string) => DEMO_TASKS.find((task) => task.id === id);

/** One task in each of the three places it could open, to choose between them. */
export default function TaskViewsPage() {
  const [frame, setFrame] = useState<Frame>("sidebar");
  const [taskId, setTaskId] = useState(PICKS[0]);
  const [edits, setEdits] = useState<Record<string, Task>>({});
  const base = byId(taskId);
  if (!base) throw new Error(`Demo task ${taskId} is missing`);
  const task = edits[taskId] ?? base;
  const children = DEMO_TASKS.filter((other) => other.parentId === task.id);
  const panel = (
    <TaskPanel
      key={`${task.id}-${frame}`}
      task={task}
      childTasks={children}
      layout={frame === "modal" ? "split" : "column"}
      onChange={(next) => setEdits({ ...edits, [next.id]: next })}
      onAnswer={() => undefined}
      onDelete={() => undefined}
      onOpen={(other) => PICKS.includes(other.id) && setTaskId(other.id)}
      onToggleDone={() => undefined}
      onAcceptOffer={() => undefined}
    />
  );

  return (
    <div className="dark flex h-dvh w-full bg-primary-bg text-zinc-100">
      <main className="min-w-0 flex-1 overflow-y-auto px-10 py-10">
        <h1 className="text-xl font-semibold">Where a task opens</h1>
        <div className="mt-6 max-w-md space-y-3">
          <Segmented
            label="Frame"
            options={FRAMES}
            value={frame}
            onChange={setFrame}
          />
          <p className="text-[13px] leading-5 text-zinc-500">
            {FRAME_NOTE[frame]}
          </p>
        </div>
        <ul className="mt-8 max-w-md space-y-0.5">
          {PICKS.map((id) => {
            const pick = byId(id);
            if (!pick) return null;
            return (
              <li key={id}>
                <GaiaButton
                  variant="row"
                  shape="md"
                  inset="tight"
                  aria-pressed={id === taskId}
                  onPress={() => setTaskId(id)}
                  className={cn(
                    "h-10 w-full min-w-0 justify-start text-[15px]",
                    id === taskId ? "text-zinc-50" : "text-zinc-300",
                  )}
                >
                  {pick.title}
                </GaiaButton>
              </li>
            );
          })}
        </ul>
      </main>

      {frame !== "modal" && (
        <aside
          className={cn(
            "h-full shrink-0 bg-secondary-bg",
            frame === "wide" ? "w-[560px]" : "w-[350px]",
          )}
        >
          {panel}
        </aside>
      )}

      {frame === "modal" && (
        <div className="fixed inset-0 z-40 flex items-center justify-center bg-black/60 p-10">
          <div className="flex h-[min(860px,90vh)] w-[min(960px,100%)] overflow-hidden rounded-2xl bg-secondary-bg shadow-2xl">
            <div className="min-w-0 flex-1">{panel}</div>
          </div>
        </div>
      )}
    </div>
  );
}
