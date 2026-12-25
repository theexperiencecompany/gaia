import type { BriefsOffBlock } from "@gaia/shared/settings";
import {
  BRIEF_FREE_DELIVERIES,
  type BriefFreeDelivery,
  WORKFLOW_DELIVERY_COPY,
} from "@gaia/shared/workflows";
import { useState } from "react";
import { View } from "react-native";
import { Button } from "@/components/card-kit/button";
import { Text } from "@/components/card-kit/elements";
import { Sheet } from "@/components/card-kit/sheet";
import { Tick02Icon } from "@/components/icons";
import { SettingsGroup } from "./SettingsGroup";
import { SettingsRow } from "./SettingsRow";

interface BriefsOffSheetProps {
  block: BriefsOffBlock | null;
  isSaving: boolean;
  onTurnOff: (deliveries: Record<string, BriefFreeDelivery>) => void;
  onClose: () => void;
}

/** Briefs carry some workflows' results: each needs somewhere else to go before briefs turn off. */
export function BriefsOffSheet({
  block,
  isSaving,
  onTurnOff,
  onClose,
}: BriefsOffSheetProps) {
  const [choices, setChoices] = useState<Record<string, BriefFreeDelivery>>({});
  const workflows = block?.workflows ?? [];
  const isReady = workflows.every(({ id }) => choices[id]);
  return (
    <Sheet
      title="Turn off briefs"
      isOpen={block !== null}
      onClose={onClose}
      footer={
        <Button
          variant="primary"
          isDisabled={!isReady || isSaving}
          onPress={() => onTurnOff(choices)}
        >
          <Text>Turn off briefs</Text>
        </Button>
      }
    >
      <Text className="text-sm text-ink-muted">
        {block?.message} With briefs off, their results would go nowhere, so
        choose where each one goes.
      </Text>
      {workflows.map(({ id, title }) => (
        <View key={id} className="gap-2">
          <Text className="px-4 text-sm font-medium">{title}</Text>
          <SettingsGroup>
            {BRIEF_FREE_DELIVERIES.map((delivery) => (
              <SettingsRow
                key={delivery}
                label={WORKFLOW_DELIVERY_COPY[delivery].label}
                trailing={
                  choices[id] === delivery ? (
                    <Tick02Icon size={18} className="text-accent" />
                  ) : null
                }
                onPress={() =>
                  setChoices((current) => ({ ...current, [id]: delivery }))
                }
              />
            ))}
          </SettingsGroup>
        </View>
      ))}
    </Sheet>
  );
}
