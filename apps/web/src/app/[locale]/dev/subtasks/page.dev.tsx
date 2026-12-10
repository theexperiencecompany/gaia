"use client";

import { useState } from "react";

import { DEMO_TASKS } from "../tasks/demoTasks";
import TaskPanel from "../tasks/TaskPanel";
import type { Task } from "../tasks/taskModel";

const find = (id: string): Task => {
  const task = DEMO_TASKS.find((item) => item.id === id);
  if (!task) throw new Error(`Demo task ${id} is missing`);
  return task;
};

const gaiaChild = (
  parentId: string,
  id: string,
  patch: Partial<Task>,
): Task => ({
  ...find("sam-deck"),
  id,
  parentId,
  nextCheck: undefined,
  status: undefined,
  waitingOn: undefined,
  ...patch,
});

const LEASE: Task = {
  ...find("lease"),
  offer: "Compare the new rent with three similar flats nearby",
};
const LEASE_CHILDREN = [
  gaiaChild("lease", "lease-landlord", {
    title: "Ask the landlord to fix the boiler before renewing",
    state: "waiting",
    waitingOn: "event",
    status: "Waiting on the landlord's reply",
  }),
];

const LISBON: Task = find("lisbon");
const LISBON_CHILDREN = [
  gaiaChild("lisbon", "lisbon-flat", {
    title: "Find a flat in Alfama or Príncipe Real",
    state: "running",
  }),
  gaiaChild("lisbon", "lisbon-hold", {
    title: "Hold the dates on your calendar",
    state: "waiting",
    ask: {
      kind: "approval",
      prompt: "GAIA wants to add a hold for Mar 12 to 19.",
    },
  }),
  gaiaChild("lisbon", "lisbon-priya", {
    title: "Check if Priya can join for the weekend",
    state: "waiting",
    waitingOn: "event",
    status: "Waiting on Priya",
  }),
  gaiaChild("lisbon", "lisbon-insurance", {
    title: "Get travel insurance quotes",
    state: "done",
    status: "Three quotes in your notes",
  }),
];

const DESK: Task = find("inbox-desk");
const THREADS = [
  "Reply to the landlord about the lease",
  "Send Sam the Q3 deck",
  "Confirm dinner with Alex",
  "Answer the recruiter from Northwind",
  "Thank Maya for the intro",
  "Reschedule the dentist",
  "Send the invoice to Acme",
  "Reply to the school newsletter",
  "Follow up with the accountant",
  "RSVP to Leo's birthday",
  "Ask the bank about the transfer fee",
  "Reply to Priya about the offsite",
];
const DESK_CHILDREN = THREADS.map((title, index) =>
  gaiaChild("inbox-desk", `desk-${index}`, {
    title,
    state: index % 4 === 3 ? "done" : "waiting",
    waitingOn: "event",
    status: index % 4 === 3 ? undefined : "Drafted a reply",
    ask:
      index === 11
        ? {
            kind: "approval",
            prompt: "GAIA drafted a reply and is ready to send it.",
          }
        : undefined,
  }),
);

const PANELS: { label: string; task: Task; children: Task[] }[] = [
  {
    label: "Your to-do, with your subtasks, one GAIA took on, and an offer",
    task: LEASE,
    children: LEASE_CHILDREN,
  },
  {
    label: "GAIA's task: its plan, and the subtasks it started",
    task: LISBON,
    children: LISBON_CHILDREN,
  },
  {
    label: "A repeating task with many follow-ups",
    task: DESK,
    children: DESK_CHILDREN,
  },
];

function Panel({ label, task, children }: (typeof PANELS)[number]) {
  const [current, setCurrent] = useState(task);
  const [kids, setKids] = useState(children);
  const toggle = (target: Task) =>
    setKids((all) =>
      all.map((kid) =>
        kid.id === target.id
          ? {
              ...kid,
              state: kid.state === "done" ? "waiting" : "done",
              ask: undefined,
            }
          : kid,
      ),
    );
  return (
    <section className="w-[350px] shrink-0">
      <p className="px-1 pb-3 text-[13px] text-zinc-500">{label}</p>
      <div className="h-[860px] overflow-hidden rounded-2xl bg-secondary-bg">
        <TaskPanel
          task={current}
          childTasks={kids}
          onChange={setCurrent}
          onAnswer={() => undefined}
          onDelete={() => undefined}
          onOpen={() => undefined}
          onToggleDone={toggle}
          onAcceptOffer={(_, title) => {
            setCurrent({ ...current, offer: undefined });
            setKids((all) => [
              gaiaChild(current.id, crypto.randomUUID(), {
                title,
                state: "running",
              }),
              ...all,
            ]);
          }}
        />
      </div>
    </section>
  );
}

/** The task sidebar's subtasks, in the three situations they appear in. */
export default function SubtasksReviewPage() {
  return (
    <main className="dark min-h-dvh bg-primary-bg px-8 py-10 text-zinc-100">
      <h1 className="pb-1 text-xl font-semibold">
        Subtasks in the task sidebar
      </h1>
      <p className="pb-8 text-sm text-zinc-500">
        Tick any subtask to finish it. GAIA&apos;s carry its mark at the end and
        open as their own task.
      </p>
      <div className="flex gap-8 overflow-x-auto pb-6">
        {PANELS.map((panel) => (
          <Panel key={panel.label} {...panel} />
        ))}
      </div>
    </main>
  );
}
