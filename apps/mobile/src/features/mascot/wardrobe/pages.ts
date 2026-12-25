import type { AccessorySlot } from "@gaia/shared/mascot/options";
import {
  BowTieIcon,
  CapIcon,
  type GaiaIconComponent,
  GlassesIcon,
  HeadphonesIcon,
  MaskTheater01Icon,
  PaintBoardIcon,
  PuzzleIcon,
  SparklesIcon,
  SunglassesIcon,
} from "@/components/icons";
import { type OutlineIcon, outlineIcon } from "@/components/icons/outlines";

export type Tab = "colour" | "accessories" | "eyes" | "looks";

/** In lines at rest, filled once picked. */
export interface TabIcon {
  outline: OutlineIcon;
  filled: GaiaIconComponent;
}

const CAP: TabIcon = { outline: outlineIcon("CapIcon"), filled: CapIcon };

export const TABS: readonly {
  tab: Tab;
  label: string;
  icon: TabIcon;
}[] = [
  {
    tab: "colour",
    label: "Colour",
    icon: { outline: outlineIcon("PaintBoardIcon"), filled: PaintBoardIcon },
  },
  { tab: "accessories", label: "Accessories", icon: CAP },
  {
    tab: "eyes",
    label: "Eyes",
    icon: { outline: outlineIcon("SunglassesIcon"), filled: SunglassesIcon },
  },
  {
    tab: "looks",
    label: "Looks",
    icon: { outline: outlineIcon("SparklesIcon"), filled: SparklesIcon },
  },
];

/** The places for something to wear, in the order they are swiped through. */
export const KINDS: readonly {
  slot: AccessorySlot;
  label: string;
  none: string;
  icon: TabIcon;
}[] = [
  { slot: "headwear", label: "Hats", none: "No hat", icon: CAP },
  {
    slot: "eyewear",
    label: "Glasses",
    none: "No glasses",
    icon: { outline: outlineIcon("GlassesIcon"), filled: GlassesIcon },
  },
  {
    slot: "earwear",
    label: "Ears",
    none: "Nothing on its ears",
    icon: { outline: outlineIcon("HeadphonesIcon"), filled: HeadphonesIcon },
  },
  {
    slot: "neckwear",
    label: "Neck",
    none: "Nothing round its neck",
    icon: { outline: outlineIcon("BowTieIcon"), filled: BowTieIcon },
  },
  {
    slot: "companion",
    label: "Extras",
    none: "No extras",
    icon: { outline: outlineIcon("PuzzleIcon"), filled: PuzzleIcon },
  },
  {
    slot: "gag",
    label: "Silly",
    none: "Nothing silly",
    icon: {
      outline: outlineIcon("MaskTheater01Icon"),
      filled: MaskTheater01Icon,
    },
  },
];

/** One screenful to swipe to. The kinds are pages of their own, so one swipe moves through all of it. */
export type Page =
  | { tab: "colour" | "eyes" | "looks" }
  | { tab: "accessories"; kind: number };

export const PAGES: readonly Page[] = TABS.flatMap(({ tab }): Page[] =>
  tab === "accessories"
    ? KINDS.map((_kind, kind) => ({ tab, kind }))
    : [{ tab }],
);

/** The page a tab opens on. */
export const firstPageOf = (tab: Tab): number =>
  PAGES.findIndex((page) => page.tab === tab);
export const pageOfKind = (kind: number): number =>
  firstPageOf("accessories") + kind;

/** For each page, which tab it is under: what the tab bar follows while a finger drags. */
export const TAB_OF_PAGE: readonly number[] = PAGES.map(({ tab }) =>
  TABS.findIndex((each) => each.tab === tab),
);
