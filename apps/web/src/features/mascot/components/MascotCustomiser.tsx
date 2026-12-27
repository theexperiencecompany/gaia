import { ScrollShadow, Tabs } from "@heroui/react";
import type { ReactNode } from "react";
import { tabsVariants } from "@/components/shared/tabsVariants";
import { AccessoryPicker } from "@/features/mascot/components/AccessoryPicker";
import { BodyPicker } from "@/features/mascot/components/BodyPicker";
import { MascotPreview } from "@/features/mascot/components/MascotPreview";
import type { MascotDraft } from "@/features/mascot/hooks/useMascotDraft";
import { useAfterPaint } from "@/hooks/ui/useAfterPaint";
import useMediaQuery from "@/hooks/ui/useMediaQuery";

const THREE_COLUMNS = "(min-width: 1024px)";
const SIDE_TABS = tabsVariants({ size: "sm", panel: "flush" });

/** One side at a time, for a screen without room for both. */
function SideTabs({
  sides,
}: Readonly<{ sides: readonly { label: string; picker: ReactNode }[] }>) {
  return (
    <Tabs
      className={SIDE_TABS.base({
        className: "flex min-h-0 flex-1 flex-col gap-3",
      })}
    >
      <Tabs.ListContainer className="shrink-0">
        <Tabs.List
          aria-label="What to change"
          className={SIDE_TABS.tabList({ className: "w-full" })}
        >
          {sides.map(({ label }) => (
            <Tabs.Tab key={label} id={label} className={SIDE_TABS.tab()}>
              {label}
              <Tabs.Indicator className={SIDE_TABS.tabIndicator()} />
            </Tabs.Tab>
          ))}
        </Tabs.List>
      </Tabs.ListContainer>
      {sides.map(({ label, picker }) => (
        <Tabs.Panel
          key={label}
          id={label}
          className={SIDE_TABS.tabPanel({ className: "min-h-0 flex-1" })}
        >
          {picker}
        </Tabs.Panel>
      ))}
    </Tabs>
  );
}

/**
 * The makeover: skins on the left, GAIA in the middle, what it wears on the right. On a phone
 * GAIA stays on top and one side shows at a time. It fills its parent, which has a height.
 */
export function MascotCustomiser({ edit }: Readonly<{ edit: MascotDraft }>) {
  const hasThreeColumns = useMediaQuery(THREE_COLUMNS);
  // A picture of GAIA first, then a hundred tiles, then GAIA alive: a slow computer takes a moment over each.
  const hasTiles = useAfterPaint();
  const body = hasTiles ? (
    <ScrollShadow hideScrollBar className="h-full">
      <BodyPicker edit={edit} />
    </ScrollShadow>
  ) : (
    <div />
  );
  const accessories = hasTiles ? <AccessoryPicker edit={edit} /> : <div />;
  if (!hasThreeColumns)
    return (
      <div className="flex h-full min-h-0 flex-col gap-3">
        <MascotPreview edit={edit} isAlive={hasTiles} />
        <SideTabs
          sides={[
            { label: "Eyes and skin", picker: body },
            { label: "Accessories", picker: accessories },
          ]}
        />
      </div>
    );
  return (
    <div className="grid h-full min-h-0 grid-cols-[minmax(17rem,1fr)_minmax(0,1.3fr)_minmax(17rem,1fr)] grid-rows-[minmax(0,1fr)] gap-4">
      {body}
      <MascotPreview edit={edit} isAlive={hasTiles} />
      {accessories}
    </div>
  );
}
