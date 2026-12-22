import { ScrollShadow, Tabs } from "@heroui/react";
import { tabsVariants } from "@/components/shared/tabsVariants";
import { LookTile } from "@/features/mascot/components/LookTile";
import {
  ACCESSORY_SLOTS,
  type AccessorySlot,
  type MascotLook,
} from "@/features/mascot/config/mascot";
import {
  accessoriesIn,
  accessoryThumb,
} from "@/features/mascot/utils/composeLook";

const SLOT_TABS = tabsVariants({
  variant: "light",
  size: "sm",
  panel: "flush",
});

interface AccessoryPickerProps {
  look: MascotLook;
  onToggle: (slot: AccessorySlot, id: string) => void;
}

/** Everything GAIA can wear, a tab for each place: one thing in each, and a second press takes it off. */
export function AccessoryPicker({ look, onToggle }: AccessoryPickerProps) {
  return (
    <Tabs
      className={SLOT_TABS.base({ className: "flex h-full min-h-0 flex-col" })}
      variant="primary"
    >
      <Tabs.ListContainer className="w-full shrink-0 bg-transparent">
        <Tabs.List
          aria-label="Accessories"
          className={SLOT_TABS.tabList({ className: "w-full gap-0 px-0" })}
        >
          {ACCESSORY_SLOTS.map(({ slot, label }) => (
            <Tabs.Tab
              key={slot}
              id={slot}
              className={SLOT_TABS.tab({ className: "px-1.5" })}
            >
              <span className="relative">
                {label}
                {look[slot] && (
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
      </Tabs.ListContainer>
      {ACCESSORY_SLOTS.map(({ slot }) => (
        <Tabs.Panel
          key={slot}
          id={slot}
          className={SLOT_TABS.tabPanel({ className: "min-h-0 flex-1 pt-2" })}
        >
          <ScrollShadow hideScrollBar className="lg:h-full lg:overflow-y-auto">
            <div className="grid grid-cols-[repeat(auto-fill,minmax(5rem,1fr))] gap-2">
              {Object.entries(accessoriesIn(slot)).map(([id, accessory]) => (
                <LookTile
                  key={id}
                  label={accessory.label}
                  src={accessoryThumb(slot, id)}
                  isSelected={look[slot] === id}
                  onPress={() => onToggle(slot, id)}
                />
              ))}
            </div>
          </ScrollShadow>
        </Tabs.Panel>
      ))}
    </Tabs>
  );
}
