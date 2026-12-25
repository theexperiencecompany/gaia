"use client";

import { useState } from "react";

import { GaiaButton } from "@/components/shared/GaiaButton";
import { LinkButton } from "@/components/shared/LinkButton";
import { HomeSection } from "@/features/home/components/HomeSection";
import { AskItemLine } from "@/features/tasks/components/asks/AskItemLine";
import { taskPath } from "@/features/tasks/constants";
import type { AskItem } from "@/features/tasks/model/askModel.types";

/** As many as are read at a glance; the rest wait behind one press. */
const SHOWN = 6;

/** What needs you, the same lines and cards as on the Tasks page. */
export function HomeAsks({
  asks,
  onOpenPage,
}: {
  asks: AskItem[];
  onOpenPage: (item: AskItem) => void;
}) {
  const [openId, setOpenId] = useState<string>();
  const [isAll, setIsAll] = useState(false);
  if (asks.length === 0) return null;
  const hidden = isAll ? 0 : Math.max(0, asks.length - SHOWN);
  return (
    <HomeSection
      title="Needs you"
      count={asks.length}
      action={
        asks.length > 1 && (
          <LinkButton
            href={taskPath(asks[0].id)}
            size="sm"
            variant="default-soft"
            className="text-sm"
          >
            Go one by one
          </LinkButton>
        )
      }
    >
      <ul>
        {asks.slice(0, asks.length - hidden).map((item) => (
          <AskItemLine
            key={item.id}
            item={item}
            isOpen={item.id === openId}
            onToggle={() => setOpenId(item.id === openId ? undefined : item.id)}
            onOpenPage={() => onOpenPage(item)}
          />
        ))}
      </ul>
      {hidden > 0 && (
        <GaiaButton
          size="sm"
          variant="quiet"
          tone="muted"
          hoverTone="ink"
          onPress={() => setIsAll(true)}
          className="ml-9 text-sm"
        >
          Show {hidden} more
        </GaiaButton>
      )}
    </HomeSection>
  );
}
