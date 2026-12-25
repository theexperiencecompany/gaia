import { ScrollShadow, Tabs } from "@heroui/react";
import { accessoriesIn, accessoryThumb } from "@shared/mascot/composeLook";
import { ACCESSORY_SLOTS } from "@shared/mascot/options";
import { tabsVariants } from "@/components/shared/tabsVariants";
import { LookTile } from "@/features/mascot/components/LookTile";
import type { MascotDraft } from "@/features/mascot/hooks/useMascotDraft";

const SLOT_TABS = tabsVariants({
  variant: "light",
  size: "sm",
  inset: "snug",
  panel: "flush",
});

/** Everything GAIA can wear, a tab for each place: one thing in each, and a second press takes it off. */
export function AccessoryPicker({ edit }: Readonly<{ edit: MascotDraft }>) {
  const { draft, toggleAccessory } = edit;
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
          <ScrollShadow hideScrollBar className="h-full pt-2">
            <div className="grid grid-cols-[repeat(auto-fill,minmax(5rem,1fr))] gap-2">
              {Object.entries(accessoriesIn(slot)).map(([id, { label }]) => (
                <LookTile
                  key={id}
                  label={label}
                  picture={accessoryThumb(slot, id)}
                  isSelected={draft[slot] === id}
                  onPress={() => toggleAccessory(slot, id)}
                />
              ))}
            </div>
          </ScrollShadow>
        </Tabs.Panel>
      ))}
    </Tabs>
  );
}
