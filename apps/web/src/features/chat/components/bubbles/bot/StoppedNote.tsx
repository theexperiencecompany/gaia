import { StopCircleIcon } from "@icons";
import { STOPPED_NOTE } from "@shared/conversation";

/** The quiet line under a turn the user stopped, in the same strip style as a failed reply's line. */
export function StoppedNote() {
  return (
    <div className="mt-1 flex items-center gap-2 text-ink-muted">
      <StopCircleIcon className="shrink-0" height={15} width={15} />
      <span className="text-xs">{STOPPED_NOTE}</span>
    </div>
  );
}
