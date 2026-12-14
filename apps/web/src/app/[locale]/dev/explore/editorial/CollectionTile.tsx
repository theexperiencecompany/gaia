"use client";

import { GaiaButton } from "@/components/shared/GaiaButton";
import { AppIcon } from "../../tasks/AppIcon";

/** A collection as a card of the apps it runs on, laid out as a small dock, then its name and count. */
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
      className="h-full w-full min-w-0 overflow-hidden text-left"
    >
      <span className="flex w-full min-w-0 flex-col gap-8 p-6 whitespace-normal">
        <span className="grid grid-cols-4 gap-2.5 [mask-image:linear-gradient(to_bottom,black_55%,transparent)]">
          {apps.map((id) => (
            <span
              key={id}
              className="flex aspect-square items-center justify-center rounded-2xl bg-white/[0.05]"
            >
              <AppIcon id={id} size={26} />
            </span>
          ))}
        </span>
        <span className="space-y-0.5">
          <span className="block text-[19px] font-semibold tracking-[-0.015em] text-zinc-50">
            {title}
          </span>
          <span className="block text-[13px] text-zinc-500">
            {count} templates
          </span>
        </span>
      </span>
    </GaiaButton>
  );
}
