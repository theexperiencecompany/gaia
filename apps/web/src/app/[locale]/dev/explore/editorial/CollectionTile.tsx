"use client";

import { GaiaButton } from "@/components/shared/GaiaButton";
import { AppIcon } from "../../tasks/AppIcon";
import { GaiaMark } from "../../tasks/TaskIconTile";

/** Logos a tile shows: enough to recognise the area, few enough to read at a glance. */
const LOGOS = 4;

/** A collection as a large card: the apps it works in, then its name and how many automations it holds. */
export function CollectionTile({
  title,
  apps,
  count,
  onOpen,
}: {
  title: string;
  apps: string[];
  count: number;
  onOpen: () => void;
}) {
  return (
    <GaiaButton
      variant="card"
      shape="card"
      inset="none"
      onPress={onOpen}
      className="h-full w-full min-w-0 text-left"
    >
      <span className="flex w-full min-w-0 flex-col gap-10 p-6 whitespace-normal">
        <span className="flex h-10 items-center gap-3">
          {apps.length > 0 ? (
            apps
              .slice(0, LOGOS)
              .map((id) => <AppIcon key={id} id={id} size={30} />)
          ) : (
            <GaiaMark size={30} />
          )}
        </span>
        <span className="space-y-0.5">
          <span className="block text-[17px] font-semibold text-zinc-50">
            {title}
          </span>
          <span className="block text-[13px] text-zinc-500">
            {count} automations
          </span>
        </span>
      </span>
    </GaiaButton>
  );
}
