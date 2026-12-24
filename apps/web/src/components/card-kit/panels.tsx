import { Popover, Tabs } from "@heroui/react";
import type { ReactNode } from "react";
import { overlayVariants } from "@/components/shared/controlVariants";
import { GaiaButton } from "@/components/shared/GaiaButton";
import { tabsVariants } from "@/components/shared/tabsVariants";

const tabsStyles = tabsVariants({ variant: "light", color: "accent" });

interface TabPanelsProps {
  "aria-label": string;
  tabs: { id: string; label: string; icon?: ReactNode; content: ReactNode }[];
}

export function TabPanels({
  "aria-label": label,
  tabs,
}: Readonly<TabPanelsProps>) {
  return (
    <Tabs className={tabsStyles.base()}>
      <Tabs.List aria-label={label} className={tabsStyles.tabList()}>
        {tabs.map((tab) => (
          <Tabs.Tab key={tab.id} id={tab.id} className={tabsStyles.tab()}>
            <div className="flex items-center space-x-2">
              {tab.icon}
              <span>{tab.label}</span>
            </div>
            <Tabs.Indicator className={tabsStyles.tabIndicator()} />
          </Tabs.Tab>
        ))}
      </Tabs.List>
      {tabs.map((tab) => (
        <Tabs.Panel key={tab.id} id={tab.id} className={tabsStyles.tabPanel()}>
          {tab.content}
        </Tabs.Panel>
      ))}
    </Tabs>
  );
}

interface PopupProps {
  /** What the pill button that opens it holds. */
  label: ReactNode;
  children: ReactNode;
}

/** A list behind a pill button: a popover here, a bottom sheet on the phone. */
export function Popup({ label, children }: Readonly<PopupProps>) {
  return (
    <Popover>
      <GaiaButton shape="pill" variant="default-soft" size="sm">
        {label}
      </GaiaButton>
      <Popover.Content
        placement="top"
        className={overlayVariants({ surface: "bare" })}
      >
        {children}
      </Popover.Content>
    </Popover>
  );
}
