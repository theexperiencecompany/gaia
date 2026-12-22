import type { SFSymbol } from "expo-symbols";
import type { ReactElement } from "react";

export interface SystemMenuItem {
  label: string;
  symbol: SFSymbol;
  isDanger?: boolean;
  onPress: () => void;
}

export interface SystemMenuProps {
  accessibilityLabel: string;
  /** What is tapped to open it. */
  trigger: ReactElement;
  /** A first row naming what the menu belongs to. */
  header?: { title: string; subtitle?: string; onPress: () => void };
  sections: readonly { id: string; items: readonly SystemMenuItem[] }[];
}
