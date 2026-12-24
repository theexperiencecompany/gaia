"use client";

import { ListBox, Select } from "@heroui/react";
import { useQuery } from "@tanstack/react-query";
import { type Control, Controller, useWatch } from "react-hook-form";
import { inputVariants } from "@/components/shared/controlVariants";
import { GaiaListBoxItem } from "@/components/shared/GaiaListBoxItem";
import { GaiaSelectValue } from "@/components/shared/GaiaSelectValue";
import {
  NOTIFICATION_CHANNEL_LABELS,
  NOTIFICATION_PLATFORMS,
  type NotificationChannel,
} from "@/features/notification/constants";
import { platformLinksQuery } from "@/features/settings/api/platformLinksApi";
import { chatChannelPriorityQuery } from "@/features/settings/api/preferencesApi";
import {
  usableInPriorityOrder,
  usablePlaces,
} from "@/features/settings/utils/chatChannelOrder";
import type { WorkflowFormData } from "../../schemas/workflowFormSchema";
import WorkflowSection from "./WorkflowSection";

const FIELD_LABEL = "Send results to";
const USE_DEFAULT_KEY = "default";
const USE_DEFAULT_LABEL = "My default";

interface WorkflowChannelFieldProps {
  control: Control<WorkflowFormData>;
  isDisabled?: boolean;
}

/**
 * Where a "now" result is sent: a chat app or the phone. Optional: until the user
 * picks one the field holds null and the server picks the default place, which the
 * placeholder names without guessing which. Offered only for "now", with a place to
 * send to or a saved choice to keep in sight, so an unlinked app can be cleared.
 */
export default function WorkflowChannelField({
  control,
  isDisabled = false,
}: Readonly<WorkflowChannelFieldProps>) {
  const delivery = useWatch({ control, name: "delivery" });
  const saved = useWatch({ control, name: "delivery_channel" });
  const { data: links } = useQuery(platformLinksQuery());
  const { data: priority } = useQuery(chatChannelPriorityQuery());

  const linked = NOTIFICATION_PLATFORMS.filter(
    (platform) => links?.platform_links?.[platform]?.platformUserId != null,
  );
  const placeOrder: NotificationChannel[] = priority
    ? usableInPriorityOrder(priority.priority, usablePlaces(priority, linked))
    : linked;
  const options =
    saved != null && !placeOrder.includes(saved)
      ? [...placeOrder, saved]
      : placeOrder;
  if (delivery !== "now" || options.length === 0) return null;

  return (
    <Controller
      name="delivery_channel"
      control={control}
      render={({ field }) => (
        <WorkflowSection label={FIELD_LABEL}>
          <Select
            className={inputVariants({ size: "sm", className: "w-full" })}
            aria-label={FIELD_LABEL}
            placeholder={USE_DEFAULT_LABEL}
            value={field.value}
            isDisabled={isDisabled}
            onChange={(key) =>
              field.onChange(
                key == null || key === USE_DEFAULT_KEY ? null : String(key),
              )
            }
          >
            <Select.Trigger>
              <GaiaSelectValue />
              <Select.Indicator />
            </Select.Trigger>
            <Select.Popover>
              <ListBox>
                <GaiaListBoxItem
                  id={USE_DEFAULT_KEY}
                  textValue={USE_DEFAULT_LABEL}
                />
                {options.map((platform) => (
                  <GaiaListBoxItem
                    key={platform}
                    id={platform}
                    textValue={NOTIFICATION_CHANNEL_LABELS[platform]}
                  />
                ))}
              </ListBox>
            </Select.Popover>
          </Select>
        </WorkflowSection>
      )}
    />
  );
}
