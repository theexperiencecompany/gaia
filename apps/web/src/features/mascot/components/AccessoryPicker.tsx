import { ScrollShadow, Tabs } from "@heroui/react";
import {
  accessoriesIn,
  accessoryFiles,
  accessoryThumb,
} from "@shared/mascot/composeLook";
import { ACCESSORY_SLOTS, type AccessorySlot } from "@shared/mascot/options";
import { useCallback, useEffect } from "react";
import { tabsVariants } from "@/components/shared/tabsVariants";
import { LookTile } from "@/features/mascot/components/LookTile";
import type { MascotDraft } from "@/features/mascot/hooks/useMascotDraft";
import { usePrepareLook } from "@/features/mascot/hooks/usePrepareLook";
import { artFile } from "@/features/mascot/lib/pictures";

const SLOT_TABS = tabsVariants({
  variant: "light",
  size: "sm",
  inset: "snug",
  panel: "flush",
});

/** What GAIA can wear in one place. */
function SlotTiles({
  slot,
  edit: { draft, toggleAccessory },
}: Readonly<{ slot: AccessorySlot; edit: MascotDraft }>) {
  const prepare = usePrepareLook(draft);
  const onPick = useCallback(
    (id: string) => toggleAccessory(slot, id),
    [slot, toggleAccessory],
  );
  const onNear = useCallback(
    (id: string) => prepare({ [slot]: id }),
    [slot, prepare],
  );
  // Any of them may be next, and most of the wait for one is its download.
  useEffect(() => {
    for (const id of Object.keys(accessoriesIn(slot)))
      for (const { path } of accessoryFiles(slot, id))
        artFile(path, "low").catch(() => {
          // Picking it asks again, and reports it if that fails too.
        });
  }, [slot]);
  return (
    <div className="grid grid-cols-[repeat(auto-fill,minmax(5rem,1fr))] gap-2 pt-2">
      {Object.entries(accessoriesIn(slot)).map(([id, { label }]) => (
        <LookTile
          key={id}
          id={id}
          label={label}
          picture={accessoryThumb(slot, id)}
          isSelected={draft[slot] === id}
          onPick={onPick}
          onNear={onNear}
        />
      ))}
    </div>
  );
}

/** Everything GAIA can wear, a tab for each place: one thing in each, and a second press takes it off. */
export function AccessoryPicker({ edit }: Readonly<{ edit: MascotDraft }>) {
  const { draft } = edit;
  return (
    <Tabs
      className={SLOT_TABS.base({ className: "flex h-full min-h-0 flex-col" })}
    >
      <Tabs.List
        aria-label="Accessories"
        className={SLOT_TABS.tabList({ className: "w-full shrink-0 gap-0" })}
      >
        {ACCESSORY_SLOTS.map(({ slot, label }) => (
          <Tabs.Tab key={slot} id={slot} className={SLOT_TABS.tab()}>
            <span className="relative">
              {label}
              {draft[slot] && (
                <span
                  aria-hidden
                  className="absolute -top-0.5 -right-2 size-1.5 rounded-full bg-accent"
                />
              )}
            </span>
            <Tabs.Indicator className={SLOT_TABS.tabIndicator()} />
          </Tabs.Tab>
        ))}
      </Tabs.List>
      {ACCESSORY_SLOTS.map(({ slot }) => (
        <Tabs.Panel
          key={slot}
          id={slot}
          className={SLOT_TABS.tabPanel({ className: "min-h-0 flex-1" })}
        >
          <ScrollShadow hideScrollBar className="h-full">
            <SlotTiles slot={slot} edit={edit} />
          </ScrollShadow>
        </Tabs.Panel>
      ))}
    </Tabs>
  );
}
