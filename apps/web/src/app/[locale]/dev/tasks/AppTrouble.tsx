import { Link01Icon } from "@icons";

import { GaiaButton } from "@/components/shared/GaiaButton";
import { appName } from "../marketplace/appModel";
import { TroubleCard } from "./TroubleCard";
import { needOf, type Task, withApp } from "./taskModel";

/** What the missing app costs this task, in a few words. */
function costOf(task: Task): string {
  if (task.pauseReason === "integration_expired")
    return "Paused until you reconnect.";
  if (task.pauseReason === "integration_missing")
    return "Starts once it's connected.";
  return task.when.kind === "at" && !task.when.overdue
    ? `Connect it before ${task.when.label}.`
    : "GAIA can't finish without it.";
}

/** An app this task needs and can't reach. */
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
  const isLost = need === "reconnect";
  return (
    <TroubleCard
      label={isLost ? `Signed out of ${appName(app)}` : `Needs ${appName(app)}`}
      Icon={Link01Icon}
      line={costOf(task)}
      fix={
        <GaiaButton
          size="sm"
          variant="primary"
          onPress={() => update(withApp(task, app))}
          className="text-[13px] font-medium"
        >
          {isLost ? "Reconnect" : "Connect"}
        </GaiaButton>
      }
      onAsk={onAsk}
    />
  );
}
