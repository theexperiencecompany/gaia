import { ScrollShadow, Tabs } from "@heroui/react";
import { useState } from "react";
import { tabsVariants } from "@/components/shared/tabsVariants";
import { AccessoryPicker } from "@/features/mascot/components/AccessoryPicker";
import { BodyPicker } from "@/features/mascot/components/BodyPicker";
import { MascotPreview } from "@/features/mascot/components/MascotPreview";
import type { MascotDraft } from "@/features/mascot/hooks/useMascotDraft";
import { cn } from "@/lib/utils";

const SIDE_TABS = tabsVariants({ size: "sm" });

const SIDES = [
  { side: "body", label: "Eyes and skin" },
  { side: "accessories", label: "Accessories" },
] as const;

type Side = (typeof SIDES)[number]["side"];

/**
 * The makeover: skins on the left, GAIA in the middle, what it wears on the right. On a phone
 * GAIA stays on top and one side shows at a time. It fills its parent, which has a height.
 */
export function MascotCustomiser({ edit }: Readonly<{ edit: MascotDraft }>) {
  const [side, setSide] = useState<Side>("body");
  const sideClass = (own: Side) =>
    cn("min-h-0 max-lg:flex-1", own !== side && "max-lg:hidden");
  return (
    <div className="flex h-full min-h-0 flex-col gap-3 lg:grid lg:grid-cols-[minmax(17rem,1fr)_minmax(0,1.3fr)_minmax(17rem,1fr)] lg:grid-rows-[minmax(0,1fr)] lg:gap-4">
      <div className="shrink-0 lg:order-2 lg:min-h-0">
        <MascotPreview edit={edit} />
      </div>
      <Tabs
        selectedKey={side}
        onSelectionChange={(key) => setSide(key as Side)}
        className={SIDE_TABS.base({ className: "shrink-0 lg:hidden" })}
      >
        <Tabs.ListContainer>
          <Tabs.List
            aria-label="What to change"
            className={SIDE_TABS.tabList({ className: "w-full" })}
          >
            {SIDES.map((each) => (
              <Tabs.Tab
                key={each.side}
                id={each.side}
                className={SIDE_TABS.tab()}
              >
                {each.label}
                <Tabs.Indicator className={SIDE_TABS.tabIndicator()} />
              </Tabs.Tab>
            ))}
          </Tabs.List>
        </Tabs.ListContainer>
      </Tabs>
      <ScrollShadow
        hideScrollBar
        className={cn("lg:order-1", sideClass("body"))}
      >
        <BodyPicker edit={edit} />
      </ScrollShadow>
      <div className={cn("lg:order-3", sideClass("accessories"))}>
        <AccessoryPicker edit={edit} />
      </div>
    </div>
  );
}
