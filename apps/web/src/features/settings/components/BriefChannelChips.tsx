"use client";

import type { BriefChannel } from "@gaia/shared/api/generated";
import { ToggleButton, ToggleButtonGroup } from "@heroui/react";
import Image from "next/image";
import { LinkButton } from "@/components/shared/LinkButton";
import {
  NOTIFICATION_CHANNEL_ICONS,
  NOTIFICATION_CHANNEL_LABELS,
} from "@/features/notification/constants";
import { LINKED_ACCOUNTS_SETTINGS_PATH } from "@/features/settings/constants";
import type { ReachPlace } from "@/features/settings/utils/chatChannelOrder";

const CHANNEL_ORDER: readonly BriefChannel[] = ["email", "chat"];
const CHANNEL_ICON_PX = 16;

/** The place a brief's chat channel names: the only one by name, several as "Message". */
export type BriefChatTarget = ReachPlace | "several" | null;

interface BriefChannelChipsProps {
  /** Names the brief kind to a screen reader, e.g. "Daily brief". */
  kind: string;
  channels: BriefChannel[];
  chat: BriefChatTarget;
  isDisabled: boolean;
  onChange: (channels: BriefChannel[]) => void;
}

function ChipIcon({ src }: Readonly<{ src: string }>) {
  return (
    <Image
      src={src}
      alt=""
      width={CHANNEL_ICON_PX}
      height={CHANNEL_ICON_PX}
      className="rounded"
    />
  );
}

/** Where a brief goes besides GAIA: email, and the phone or chat app when there is one. */
export function BriefChannelChips({
  kind,
  channels,
  chat,
  isDisabled,
  onChange,
}: Readonly<BriefChannelChipsProps>) {
  return (
    <div className="flex flex-wrap items-center justify-end gap-2">
      <ToggleButtonGroup
        aria-label={`${kind} also goes to`}
        size="sm"
        isDetached
        selectionMode="multiple"
        selectedKeys={channels}
        isDisabled={isDisabled}
        onSelectionChange={(keys) =>
          onChange(CHANNEL_ORDER.filter((channel) => keys.has(channel)))
        }
      >
        <ToggleButton id="email">
          <ChipIcon src={NOTIFICATION_CHANNEL_ICONS.email} />
          {NOTIFICATION_CHANNEL_LABELS.email}
        </ToggleButton>
        {chat !== null && (
          <ToggleButton id="chat">
            {chat !== "several" && (
              <ChipIcon src={NOTIFICATION_CHANNEL_ICONS[chat]} />
            )}
            {chat === "several" ? "Message" : NOTIFICATION_CHANNEL_LABELS[chat]}
          </ToggleButton>
        )}
      </ToggleButtonGroup>
      {chat === null && (
        <LinkButton
          href={LINKED_ACCOUNTS_SETTINGS_PATH}
          size="sm"
          variant="text"
        >
          Link a chat app
        </LinkButton>
      )}
    </div>
  );
}
