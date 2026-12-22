import { Link01Icon } from "@icons";

import { GaiaButton } from "@/components/shared/GaiaButton";
import { appName } from "../marketplace/appModel";
import { AskShell } from "./AskShell";
import { MessageField } from "./MessageField";
import { needLabel } from "./statusModel";
import { isRepeating, needOf, type Task, withApp } from "./taskModel";

/** Why the app matters here: what stopped without it, or what will. */
function whyOf(task: Task, app: string): string {
  const starts = isRepeating(task.when) ? "runs" : "starts";
  if (task.pauseReason === "integration_expired")
    return `GAIA lost access to ${app}, so this is paused. It ${starts} again once you reconnect.`;
  if (task.pauseReason === "integration_missing")
    return `This needs ${app}, which isn't connected yet. It ${starts} once you connect it.`;
  const by =
    task.when.kind === "at" && !task.when.overdue
      ? ` before ${task.when.label}`
      : "";
  return `This also needs ${app}, which isn't connected yet. Connect it${by}, or GAIA can't finish.`;
}

/** An app this task needs and can't reach: which one, what that stops, and the way to connect it. */
export default function AppTrouble({
  task,
  update,
  onAsk,
}: {
  task: Task;
  update: (patch: Partial<Task>) => void;
  onAsk: (text: string) => void;
}) {
  const app = task.disconnected?.[0];
  const need = needOf(task);
  if (!app || (need !== "connect" && need !== "reconnect")) return null;
  return (
    <AskShell label={`Needs ${appName(app)}`} Icon={Link01Icon}>
      <p className="text-sm leading-6 text-zinc-100">
        {whyOf(task, appName(app))}
      </p>
      <GaiaButton
        size="sm"
        variant="primary"
        className="font-medium"
        onPress={() => update(withApp(task, app))}
      >
        {needLabel(task)}
      </GaiaButton>
      <MessageField label="Ask GAIA about this" onSend={onAsk} />
    </AskShell>
  );
}
