import { ConnectIcon, Unlink01Icon } from "@icons";
import { surfaceVariants } from "@shared/cards/surface";

import { AppMark } from "@/features/tasks/components/asks/AppMark";
import { GaiaMark } from "@/features/tasks/components/GaiaMark";
import { isMissingApp } from "@/features/tasks/model/askModel";
import type { AskingTask } from "@/features/tasks/model/askModel.types";

const MARK_PX = 48;
const LINE = (
  <span className="w-6 border-t border-dashed border-ink-faint @xs:w-10" />
);

/** The app GAIA can't reach, across from GAIA with the line between them cut, and what is asked about it; nothing when none is missing. */
export function MissingApp({
  task,
  isAsking,
}: {
  task: AskingTask;
  /** Unset once it waits for nothing any more. */
  isAsking: boolean;
}) {
  const { connects, connects_name: name, prompt } = task.ask;
  if (!isMissingApp(task)) return null;
  return (
    <div
      className={surfaceVariants({
        className: "flex flex-col items-center gap-4 text-center",
      })}
    >
      <div aria-hidden className="flex items-center gap-2 pt-3">
        <GaiaMark size={MARK_PX} />
        {LINE}
        {isAsking ? (
          <Unlink01Icon className="size-5 text-danger" />
        ) : (
          <ConnectIcon className="size-5 text-ink-muted" />
        )}
        {LINE}
        {connects && <AppMark id={connects} size={MARK_PX} />}
      </div>
      <div className="space-y-0.5 pb-2">
        <p className="text-lg font-medium text-ink-strong">
          {isAsking ? prompt : name}
        </p>
        {isAsking && (
          <p className="text-balance text-ink-muted">
            GAIA carries on by itself after that.
          </p>
        )}
      </div>
    </div>
  );
}
