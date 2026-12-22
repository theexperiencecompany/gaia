import { Cancel01Icon, SparklesIcon } from "@icons";

import { GaiaButton } from "@/components/shared/GaiaButton";

/** The one thing GAIA offers to take off your to-do, at the foot of its panel until you answer. */
export function TaskOffer({
  offer,
  onAccept,
  onDismiss,
}: {
  offer: string;
  onAccept: () => void;
  onDismiss: () => void;
}) {
  return (
    <section
      aria-label="GAIA's suggestion"
      className="mx-3 rounded-2xl border border-dashed border-zinc-700 p-3"
    >
      <div className="flex h-5 items-center gap-1.5 text-[13px] text-zinc-500">
        <SparklesIcon className="size-3.5" />
        GAIA can help
        <GaiaButton
          isIconOnly
          size="sm"
          variant="text"
          inset="none"
          tone="faint"
          hoverTone="bright"
          aria-label="Dismiss suggestion"
          onPress={onDismiss}
          className="ml-auto size-5 min-w-5"
        >
          <Cancel01Icon className="size-3.5" />
        </GaiaButton>
      </div>
      <p className="mt-1.5 text-sm leading-5 text-zinc-200">{offer}</p>
      <GaiaButton
        size="sm"
        variant="default-soft"
        onPress={onAccept}
        className="mt-3 text-[13px]"
      >
        Let GAIA do it
      </GaiaButton>
    </section>
  );
}
