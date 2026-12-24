"use client";

import { ListBox, Select } from "@heroui/react";
import { inputVariants } from "@/components/shared/controlVariants";
import { GaiaListBoxItem } from "@/components/shared/GaiaListBoxItem";
import { GaiaSelectValue } from "@/components/shared/GaiaSelectValue";
import { NOTIFICATION_CHANNEL_LABELS } from "@/features/notification/constants";
import type { ReachPlace } from "@/features/settings/utils/chatChannelOrder";

/** The setting's name, said by its row and to a screen reader. */
export const CHAT_CHANNEL_SELECT_LABEL = "Message me on";

interface ChatChannelSelectProps {
  /** The places the user can be reached on, the one GAIA uses leading. */
  placeOrder: ReachPlace[];
  saving: boolean;
  putFirst: (place: ReachPlace) => void;
}

/** Picks the one place GAIA messages the user on its own. */
export function ChatChannelSelect({
  placeOrder,
  saving,
  putFirst,
}: Readonly<ChatChannelSelectProps>) {
  return (
    <Select
      className={inputVariants({ size: "sm", className: "w-36" })}
      aria-label={CHAT_CHANNEL_SELECT_LABEL}
      value={placeOrder[0]}
      isDisabled={saving}
      onChange={(key) => {
        const next = placeOrder.find((place) => place === key);
        if (next) putFirst(next);
      }}
    >
      <Select.Trigger>
        <GaiaSelectValue />
        <Select.Indicator />
      </Select.Trigger>
      <Select.Popover>
        <ListBox>
          {placeOrder.map((place) => (
            <GaiaListBoxItem
              key={place}
              id={place}
              textValue={NOTIFICATION_CHANNEL_LABELS[place]}
            />
          ))}
        </ListBox>
      </Select.Popover>
    </Select>
  );
}
