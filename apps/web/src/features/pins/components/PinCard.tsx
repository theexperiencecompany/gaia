import { itemText } from "@shared/conversation";
import { formatMessageTime } from "@shared/utils";
import Link from "next/link";
import type React from "react";
import { track } from "@/lib/analytics";
import type { PinCardProps } from "@/types/features/pinTypes";

export const PinCard: React.FC<PinCardProps> = ({ item, conversation_id }) => {
  const text = itemText(item);
  return (
    <Link
      key={item.id}
      className="relative flex h-full max-h-[195px] min-h-[150px] flex-col gap-2 overflow-hidden rounded-xl bg-card p-3 transition-colors hover:bg-tint"
      href={{
        pathname: `/c/${conversation_id}`,
        query: { messageId: item.id },
      }}
      onClick={() => {
        track("pin:viewed", {
          message_id: item.id,
          conversation_id,
        });
      }}
    >
      <div className="max-h-[135px] overflow-hidden text-sm">
        {text.slice(0, 350)}
        {text.length > 350 ? "..." : ""}
      </div>

      <div className="mt-auto text-xs text-ink-muted" suppressHydrationWarning>
        {formatMessageTime(item.at)}
      </div>
    </Link>
  );
};
