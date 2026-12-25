import { InboxGroups } from "@/features/tasks/components/inbox/InboxGroups";
import { ReplySwitches } from "@/features/tasks/components/inbox/ReplySwitches";

/** What the Inbox desk shows beside its tasks: the rest of your mail, and what it sends by itself. */
export function InboxDesk() {
  return (
    <div className="space-y-4 border-t border-line pt-3">
      <InboxGroups />
      <ReplySwitches />
    </div>
  );
}
