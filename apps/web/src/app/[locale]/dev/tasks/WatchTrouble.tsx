"use client";

import { Spinner } from "@heroui/react";
import { ViewOffIcon } from "@icons";
import { addHours, format, parseISO } from "date-fns";
import { useEffect, useRef, useState } from "react";

import { GaiaButton } from "@/components/shared/GaiaButton";
import { appName } from "../marketplace/appModel";
import { CHECK_MS } from "./demoWatches";
import { TroubleCard } from "./TroubleCard";
import type { Task } from "./taskModel";
import { BLIND, BLIND_PAUSE_HOURS } from "./watchModel";

/**
 * A watch that can't see what it watches: why, when GAIA gives up, and the one fix,
 * in the same place a question or an approval would be. Never silence.
 */
export default function WatchTrouble({
  task,
  update,
  onChangeWatch,
  onAsk,
}: {
  task: Task;
  update: (patch: Partial<Task>) => void;
  /** Opens the When editor on the watch, to say what to watch instead. */
  onChangeWatch: () => void;
  onAsk: (text: string) => void;
}) {
  const [isTrying, setIsTrying] = useState(false);
  const timer = useRef<ReturnType<typeof setTimeout>>(undefined);
  useEffect(() => () => clearTimeout(timer.current), []);
  const watch = task.when.watch;
  if (!watch?.blind || task.state === "done") return null;
  // Stopped by you: the stopped banner says so, and nothing is asked.
  if (task.state === "paused" && !task.pauseReason) return null;

  const { source, blind, reading } = watch;
  const where = (source.app ? appName(source.app) : source.site) ?? "the site";
  const { label, fix } = BLIND[blind.reason];
  const pausesOn = format(
    addHours(parseISO(blind.since), BLIND_PAUSE_HOURS),
    "EEEE",
  );

  // Seeing it again clears the reason and starts the watch where it left off.
  const seen = () =>
    update({
      state: "waiting",
      pauseReason: undefined,
      disconnected: undefined,
      when: {
        ...task.when,
        watch: {
          ...watch,
          blind: undefined,
          reading: reading && { ...reading, at: new Date().toISOString() },
        },
      },
    });

  const tryAgain = () => {
    setIsTrying(true);
    timer.current = setTimeout(() => {
      setIsTrying(false);
      seen();
    }, CHECK_MS);
  };

  return (
    <TroubleCard
      label={label(where)}
      Icon={ViewOffIcon}
      line={
        task.state === "paused"
          ? "GAIA stopped checking."
          : `GAIA stops checking on ${pausesOn}.`
      }
      fix={
        <GaiaButton
          size="sm"
          variant="primary"
          isPending={isTrying}
          onPress={
            fix === "Reconnect"
              ? seen
              : fix === "Retry"
                ? tryAgain
                : onChangeWatch
          }
          className="text-[13px] font-medium"
        >
          {isTrying && <Spinner size="sm" color="current" />}
          {fix}
        </GaiaButton>
      }
      onStop={() => update({ state: "paused", pauseReason: undefined })}
      onAsk={onAsk}
    />
  );
}
