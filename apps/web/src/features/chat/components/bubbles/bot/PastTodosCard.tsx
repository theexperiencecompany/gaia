import { CheckmarkCircle02Icon } from "@icons";
import type { TodoCardData } from "@shared/api/generated";

/** To-dos an old message listed, as they were then. */
export default function PastTodosCard({ card }: { card: TodoCardData }) {
  const todos = card.todos ?? [];
  if (todos.length === 0)
    return card.message ? (
      <p className="mt-3 w-fit rounded-2xl rounded-bl-none bg-zinc-800 p-4 text-sm">
        {card.message}
      </p>
    ) : null;
  return (
    <ul className="mt-3 w-full max-w-xl space-y-2 rounded-2xl rounded-bl-none bg-zinc-800 p-4">
      {todos.map((todo) => (
        <li key={todo.id} className="flex items-start gap-2 text-sm leading-5">
          {todo.completed ? (
            <CheckmarkCircle02Icon className="mt-0.5 size-4 shrink-0 text-zinc-500" />
          ) : (
            <span className="mt-0.5 size-4 shrink-0 rounded-full border border-zinc-600" />
          )}
          <span
            className={
              todo.completed ? "text-zinc-500 line-through" : "text-zinc-200"
            }
          >
            {todo.title}
          </span>
        </li>
      ))}
    </ul>
  );
}
