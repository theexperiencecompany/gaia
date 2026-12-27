"use client";

import * as m from "motion/react-m";

import { SectionHeading } from "@/features/tasks/components/SectionHeading";
import { TaskRows } from "@/features/tasks/components/TaskRows";
import type { TaskCategory } from "@/features/tasks/model/categoryLooks";
import { MOM, NUMBERS, PHOTOS } from "@/features/tasks/model/guideTasks";
import type { Task } from "@/features/tasks/model/taskModel.types";

const nothing = () => undefined;

const PLACES: {
  was: string;
  title: string;
  category: TaskCategory;
  tasks: Task[];
}[] = [
  {
    was: "Todos",
    title: "Your to-dos",
    category: "todos",
    tasks: [MOM, PHOTOS],
  },
  {
    was: "Workflows",
    title: "What GAIA is doing",
    category: "gaia",
    tasks: [NUMBERS],
  },
];

/** Where what you had before is now. */
export function AllHere() {
  return (
    <div className="space-y-6">
      {PLACES.map(({ was, title, category, tasks }, at) => (
        <m.section
          key={was}
          initial={{ opacity: 0, x: at % 2 === 0 ? -32 : 32 }}
          animate={{ opacity: 1, x: 0 }}
          transition={{ duration: 0.5, delay: 0.2 + at * 0.5, ease: "easeOut" }}
          className="space-y-1"
        >
          <p className="px-2 text-sm text-ink-faint line-through">{was}</p>
          <SectionHeading
            id={`guide-${category}`}
            category={category}
            title={title}
            count={tasks.length}
          />
          <TaskRows tasks={tasks} onOpen={nothing} onToggleDone={nothing} />
        </m.section>
      ))}
    </div>
  );
}
