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
} from "@/features/notification/constants";
import { platformLinksQuery } from "@/features/settings/api/platformLinksApi";
import { chatChannelPriorityQuery } from "@/features/settings/api/preferencesApi";
import { linkedInPriorityOrder } from "@/features/settings/utils/chatChannelOrder";
import type { WorkflowFormData } from "../../schemas/workflowFormSchema";
import WorkflowSection from "./WorkflowSection";

const FIELD_LABEL = "Send results to";
const USE_DEFAULT_KEY = "default";
const USE_DEFAULT_LABEL = "My default chat app";

interface WorkflowChannelFieldProps {
  control: Control<WorkflowFormData>;
  isDisabled?: boolean;
}

/**
 * Which chat app a "now" result is sent to. Optional: until the user picks one
 * the field holds null and the default chat app applies, shown dimmed as the
 * select's placeholder. Offered only for "now" and only with a chat app linked.
 */
export default function WorkflowChannelField({
  control,
  isDisabled = false,
}: WorkflowChannelFieldProps) {
  const delivery = useWatch({ control, name: "delivery" });
  const { data: links } = useQuery(platformLinksQuery());
  const { data: priority } = useQuery(chatChannelPriorityQuery());

  const linked = NOTIFICATION_PLATFORMS.filter(
    (platform) => links?.platform_links?.[platform]?.platformUserId != null,
  );
  const linkedOrder =
    priority && linkedInPriorityOrder(priority.priority, linked);
  if (delivery !== "now" || !linkedOrder || linkedOrder.length === 0) {
    return null;
  }

  return (
    <Controller
      name="delivery_channel"
      control={control}
      render={({ field }) => (
        <WorkflowSection label={FIELD_LABEL}>
          <Select
            className={inputVariants({ size: "sm", className: "w-full" })}
            aria-label={FIELD_LABEL}
            placeholder={NOTIFICATION_CHANNEL_LABELS[linkedOrder[0]]}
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
                {linkedOrder.map((platform) => (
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
