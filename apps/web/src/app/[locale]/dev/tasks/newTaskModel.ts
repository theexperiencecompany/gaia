import { readSentence, type SentenceReading } from "./sentenceModel";
import { type Assignee, deliveryOf, isRepeating, type Task } from "./taskModel";

/** A task with nothing set: the starting point for every way of creating one. */
export function blankTask(assignee: Assignee): Task {
  return {
    id: crypto.randomUUID(),
    title: "",
    assignee,
    state: assignee === "you" ? "open" : "running",
    when: { kind: "anytime" },
    priority: "none",
    integrations: [],
    checklist: [],
    runs: [],
    delivery: "now",
  };
}

/** Where a new GAIA task starts: repeating, watching, waiting for its date, or at work now. */
function firstState(task: Task): Pick<Task, "state" | "status"> {
  if (task.assignee === "you") return { state: "open" };
  if (isRepeating(task.when)) return { state: "standing" };
  if (task.when.kind === "watch") return { state: "waiting" };
  if (task.when.kind === "at") return { state: "scheduled" };
  return { state: "running", status: "Getting started" };
}

/** The task a sentence makes. Its title already says what to do, so the brief holds only what you add. */
export function taskFrom(
  { marks: _marks, ...read }: SentenceReading,
  details = "",
): Task {
  const task: Task = {
    ...blankTask(read.assignee),
    ...read,
    delivery: deliveryOf(read),
    instructions: details.trim() || undefined,
  };
  return { ...task, ...firstState(task) };
}

/** A line typed into your own list. Only GAIA can wait for an event, so one named here stays in the title. */
export function readTodo(text: string): SentenceReading {
  const read = readSentence(text);
  const isDated = read.when.kind === "at" || read.when.kind === "schedule";
  const isWhole = !read.title || (!isDated && read.when.kind !== "anytime");
  return {
    ...read,
    assignee: "you",
    integrations: [],
    ...(isWhole && { title: text.trim(), when: { kind: "anytime" } }),
  };
}
