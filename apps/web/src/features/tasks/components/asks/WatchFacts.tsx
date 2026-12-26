import { FactList } from "@/features/tasks/components/asks/FactList";
import type { WatchView } from "@/features/tasks/model/taskModel.types";
import { ago } from "@/features/tasks/model/watchModel";

/** What GAIA was told to watch, where it looks, and what it last saw there. */
export function WatchFacts({ watch }: { watch: WatchView }) {
  const { sentence, source, reading } = watch;
  return (
    <FactList
      facts={[
        { label: "You said", value: sentence },
        { label: "Looks at", value: source.site ?? source.label },
        ...(reading
          ? [
              {
                label: "Last saw",
                value: `${reading.value}, ${ago(reading.at)}`,
              },
            ]
          : []),
      ]}
    />
  );
}
