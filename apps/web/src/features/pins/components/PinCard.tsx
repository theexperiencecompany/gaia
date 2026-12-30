import { surfaceVariants } from "@shared/cards/surface";
import { itemText } from "@shared/conversation";
import { formatMessageTime } from "@shared/utils";
import Link from "next/link";
import type React from "react";
import { memo } from "react";
import { track } from "@/lib/analytics";
import type { PinCardProps } from "@/types/features/pinTypes";

export const PinCard: React.FC<PinCardProps> = memo(function PinCard({
  item,
  conversation_id,
}) {
  const text = itemText(item);
  return (
    <Link
      key={item.id}
      className={surfaceVariants({
        size: "sm",
        className:
          "relative flex h-full max-h-48.75 min-h-37.5 flex-col gap-2 overflow-hidden transition-colors hover:bg-tint",
      })}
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
      <div className="max-h-33.75 overflow-hidden text-sm">
        {text.slice(0, 350)}
        {text.length > 350 ? "..." : ""}
      </div>

      <div className="mt-auto text-xs text-ink-muted" suppressHydrationWarning>
        {formatMessageTime(item.at)}
      </div>
    </Link>
  );
});
