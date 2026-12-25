import { LinkButton } from "@/components/shared/LinkButton";
import { TASKS_PATH } from "@/features/tasks/constants";

/** A page with no cards: nothing waits, or the link does not open. */
export function DeckMessage({ title, line }: { title: string; line: string }) {
  return (
    <main className="mx-auto flex h-dvh w-full max-w-md flex-col items-center justify-center gap-1.5 px-6 text-center">
      <h1 className="text-xl font-medium text-ink-strong">{title}</h1>
      <p className="text-base text-ink-muted">{line}</p>
      <LinkButton
        href={TASKS_PATH}
        variant="default-solid"
        shape="pill"
        className="mt-5"
      >
        Open GAIA
      </LinkButton>
    </main>
  );
}
