"use client";

import { GaiaButton } from "@/components/shared/GaiaButton";
import { AppIcon } from "../../tasks/AppIcon";
import { GaiaMark } from "../../tasks/TaskIconTile";

/** Logos a tile shows: enough to recognise the area, few enough to read at a glance. */
const LOGOS = 5;

/** A collection as a large tile: the apps it works in, its name, one line, and a way in. */
export function CollectionTile({
  title,
  description,
  apps,
  count,
  onOpen,
}: {
  title: string;
  description: string;
  apps: string[];
  count: number;
  onOpen: () => void;
}) {
  return (
    <GaiaButton
      variant="sunken"
      shape="md"
      inset="none"
      onPress={onOpen}
      className="h-full w-full min-w-0 text-left"
    >
      <span className="flex w-full min-w-0 flex-col whitespace-normal">
        <span className="flex h-32 items-center justify-center gap-4">
          {apps.length > 0 ? (
            apps
              .slice(0, LOGOS)
              .map((id) => <AppIcon key={id} id={id} size={32} />)
          ) : (
            <GaiaMark size={32} />
          )}
        </span>
        <span className="flex items-end justify-between gap-3 px-5 pb-5">
          <span className="min-w-0">
            <span className="block text-[17px] font-semibold text-zinc-50">
              {title}
            </span>
            <span className="block text-[13px] text-zinc-400">
              {description}
            </span>
          </span>
          <span className="shrink-0 text-[13px] text-zinc-500">
            {count} recipes
          </span>
        </span>
      </span>
    </GaiaButton>
  );
}
