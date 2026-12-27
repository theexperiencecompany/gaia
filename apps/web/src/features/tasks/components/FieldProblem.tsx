import { AlertCircleIcon } from "@icons";

/** What is off about what you are typing, straight under it. */
export function FieldProblem({ children }: { children: string }) {
  return (
    <p
      role="status"
      className="flex items-center gap-2 px-1 text-sm leading-5 text-warning"
    >
      <AlertCircleIcon className="size-4 shrink-0" />
      {children}
    </p>
  );
}
