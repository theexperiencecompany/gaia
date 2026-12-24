"use client";

import { Clock01Icon } from "@icons";
import type { TriggerSubscriptionView } from "@shared/api/generated";
import { describeSubscriptionLifetime, eventLabel } from "@shared/todos";
import { PanelRowContent } from "@/components/shared/PanelRow";

interface SubscriptionLifetimeLineProps {
  subscription: TriggerSubscriptionView;
  timeZone?: string;
}

/** A tracked todo's row for a watch that ends: its fires so far and its deadline. */
export function SubscriptionLifetimeLine({
  subscription,
  timeZone,
}: Readonly<SubscriptionLifetimeLineProps>) {
  const lifetime = describeSubscriptionLifetime(subscription, timeZone);
  if (lifetime === null) return null;

  return (
    <div className="flex min-h-12 w-full min-w-0 items-center gap-3 px-3 py-2">
      <PanelRowContent
        icon={Clock01Icon}
        label={`Watch ${eventLabel(subscription.trigger_name)}`}
        summary={lifetime}
        hasDisclosure={false}
      />
    </div>
  );
}
