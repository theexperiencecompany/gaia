"use client";

import { ViewOffIcon } from "@icons";

import { GaiaButton } from "@/components/shared/GaiaButton";
import { useIntegrations } from "@/features/integrations/hooks/useIntegrations";
import { TroubleCard } from "@/features/tasks/components/TroubleCard";
import { useAppName } from "@/features/tasks/hooks/useAppName";
import type { Task } from "@/features/tasks/model/taskModel.types";
import { BLIND } from "@/features/tasks/model/watchModel";

/** "the page asks for a sign-in" as a sentence of its own. */
const asSentence = (words: string) =>
  `${words.charAt(0).toUpperCase()}${words.slice(1).replace(/\.$/, "")}.`;

/**
 * A watch that can't see what it watches: why, that GAIA goes on trying, and the one fix,
 * in the same place a question or an approval would be. Never silence.
 */
export default function WatchTrouble({
  task,
  onRetry,
  onChangeWatch,
  onStop,
  onAsk,
}: {
  task: Task;
  /** Starts the watch over, which looks at its source right away. */
  onRetry: () => void;
  /** Opens the When editor on the watch, to say what to watch instead. */
  onChangeWatch: () => void;
  onStop: () => void;
  onAsk: (text: string) => void;
}) {
  const appName = useAppName();
  const { connectIntegration } = useIntegrations();
  const { watch } = task.when;
  if (task.need !== "blind" || !watch?.blind) return null;

  const { source, blind } = watch;
  const app = source.integration_id;
  const where = (app ? appName(app) : source.site) ?? "the site";
  const { label, fix } = BLIND[blind.reason];
  const act = () => {
    if (fix === "Change") onChangeWatch();
    else if (fix === "Reconnect" && app) void connectIntegration(app);
    else onRetry();
  };

  return (
    <TroubleCard
      label={label(where)}
      Icon={ViewOffIcon}
      line={
        task.state === "paused"
          ? "GAIA stopped checking."
          : `${blind.why ? `${asSentence(blind.why)} ` : ""}GAIA is still trying.`
      }
      fix={
        <GaiaButton
          size="sm"
          variant="primary"
          onPress={act}
          className="text-sm font-medium"
        >
          {fix}
        </GaiaButton>
      }
      onStop={task.state === "paused" ? undefined : onStop}
      onAsk={onAsk}
    />
  );
}
