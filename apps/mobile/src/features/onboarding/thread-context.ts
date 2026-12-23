import { createContext, type ReactNode } from "react";
import type { SharedValue } from "react-native-reanimated";
import type { ThreadRowHandle } from "./resting-thread";

export interface Thread {
  addRow: (row: ThreadRowHandle) => () => void;
  offset: SharedValue<number>;
  reveal: SharedValue<number>;
}

export const ThreadContext = createContext<Thread | null>(null);

interface FooterPlace {
  show: (id: string, content: ReactNode) => void;
  hide: (id: string) => void;
}

export const FooterContext = createContext<FooterPlace | null>(null);
