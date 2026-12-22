import { GaiaButton } from "@/components/shared/GaiaButton";
import { appName } from "../marketplace/appModel";
import { AskShell } from "./AskShell";
import { NEEDS } from "./taskIcons";
import { isRepeating, type Task, waitsOnApps, withApp } from "./taskModel";

/** A task paused for want of an app: which one, what that stopped, and the way to connect it. */
export default function AppTrouble({
  task,
  update,
}: {
  task: Task;
  update: (patch: Partial<Task>) => void;
}) {
  const app = task.disconnected?.[0];
  if (!app || !waitsOnApps(task)) return null;
  const wasConnected = task.pauseReason === "integration_expired";
  const { label, Icon } = NEEDS[wasConnected ? "reconnect" : "connect"];
  const name = appName(app);
  const starts = isRepeating(task.when) ? "runs" : "starts";
  return (
    <AskShell label={label} Icon={Icon}>
      <p className="text-sm leading-6 text-zinc-100">
        {wasConnected
          ? `GAIA lost access to ${name}, so this is paused. It ${starts} again once you reconnect.`
          : `This needs ${name}, which isn't connected yet. It ${starts} once you connect it.`}
      </p>
      <GaiaButton
        size="sm"
        variant="primary"
        className="font-medium"
        onPress={() => update(withApp(task, app))}
      >
        {wasConnected ? "Reconnect" : "Connect"} {name}
      </GaiaButton>
    </AskShell>
  );
}
