import type { ReactElement } from "react";
import type { IconName } from "@/components/icons";

export interface SystemMenuItem {
  label: string;
  icon: IconName;
  isDanger?: boolean;
  onPress: () => void;
}

export interface SystemMenuProps {
  accessibilityLabel: string;
  /** What is tapped to open it. */
  trigger: ReactElement;
  /** A first row naming what the menu belongs to. */
  header?: { title: string; subtitle?: string; onPress: () => void };
  sections: readonly {
    id: string;
    items: readonly SystemMenuItem[];
    /** Its items sit side by side in one row, up to four of them. */
    isRow?: boolean;
  }[];
}
