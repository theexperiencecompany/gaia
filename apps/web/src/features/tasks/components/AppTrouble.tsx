"use client";

import { Link01Icon } from "@icons";

import { GaiaButton } from "@/components/shared/GaiaButton";
import { useIntegrations } from "@/features/integrations/hooks/useIntegrations";
import { TroubleCard } from "@/features/tasks/components/TroubleCard";
import { missingApps } from "@/features/tasks/model/taskModel";
import type { Task } from "@/features/tasks/model/taskModel.types";

/** What the missing app costs this task, in a few words. */
function costOf(task: Task): string {
  if (task.pauseReason === "integration_expired")
    return "Paused until you reconnect.";
  if (task.pauseReason === "integration_never_connected")
    return "Starts once it's connected.";
  return task.when.kind === "at" && !task.when.overdue
    ? `Connect it before ${task.when.label}.`
    : "GAIA can't finish without it.";
}

/** An app this task needs and can't reach. Connecting it starts the task again by itself. */
export default function AppTrouble({
  task,
  onAsk,
}: {
  task: Task;
  onAsk: (text: string) => void;
}) {
  const { connectIntegration } = useIntegrations();
  const [app] = missingApps(task);
  if (!app || (task.need !== "connect" && task.need !== "reconnect"))
    return null;
  const isLost = task.need === "reconnect";
  return (
    <TroubleCard
      label={isLost ? `Signed out of ${app.name}` : `Needs ${app.name}`}
      Icon={Link01Icon}
      line={costOf(task)}
      fix={
        <GaiaButton
          size="sm"
          variant="primary"
          onPress={() => connectIntegration(app.id)}
          className="text-[13px] font-medium"
        >
          {isLost ? "Reconnect" : "Connect"}
        </GaiaButton>
      }
      onAsk={onAsk}
    />
  );
}
