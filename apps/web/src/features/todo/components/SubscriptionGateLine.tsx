"use client";

import type { AuthoredGateView, SystemGateView } from "@shared/api/generated";
import { useSubscriptionGate } from "@/features/todo/hooks/useSubscriptionGate";
import { MAIL_TRIGGER_NAMES } from "@/features/workflows/constants/gates";
import { GateRow } from "@/features/workflows/triggers/components/GateRow";
import { useTriggerSchemas } from "@/features/workflows/triggers/hooks/useTriggerSchemas";

interface SubscriptionGateLineProps {
  todoId: string;
  subscriptionId: string;
  triggerName: string;
  gate: AuthoredGateView | SystemGateView;
}

/** A tracked todo's rule row for one gated run watch. */
export function SubscriptionGateLine({
  todoId,
  subscriptionId,
  triggerName,
  gate,
}: Readonly<SubscriptionGateLineProps>) {
  const { saveCondition, setEnabled } = useSubscriptionGate(
    todoId,
    subscriptionId,
    gate,
  );
  const { data: triggerSchemas } = useTriggerSchemas();
  const source = triggerSchemas?.find(({ slug }) => slug === triggerName)?.name;

  return (
    <GateRow
      condition={gate.display_condition}
      enabled={gate.enabled}
      saved={gate}
      editable={gate.kind === "authored"}
      watchesMail={MAIL_TRIGGER_NAMES.has(triggerName)}
      source={source}
      onConditionSave={saveCondition}
      onEnabledChange={setEnabled}
    />
  );
}
