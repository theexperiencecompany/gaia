import type { AccessorySlot } from "@gaia/shared/mascot/options";
import {
  BowTieIcon,
  EyeIcon,
  type GaiaIconComponent,
  HatIcon,
  HeadphonesIcon,
  MaskTheater01Icon,
  PaintBrush01Icon,
  PuzzleIcon,
  SparklesIcon,
  SunglassesIcon,
} from "@/components/icons";

export type Tab = "colour" | "accessories" | "eyes" | "looks";

export const TABS: readonly {
  tab: Tab;
  label: string;
  icon: GaiaIconComponent;
}[] = [
  { tab: "colour", label: "Colour", icon: PaintBrush01Icon },
  { tab: "accessories", label: "Accessories", icon: HatIcon },
  { tab: "eyes", label: "Eyes", icon: EyeIcon },
  { tab: "looks", label: "Looks", icon: SparklesIcon },
];

/** The places for something to wear, in the order they are swiped through. */
export const KINDS: readonly {
  slot: AccessorySlot;
  label: string;
  none: string;
  icon: GaiaIconComponent;
}[] = [
  { slot: "headwear", label: "Hats", none: "No hat", icon: HatIcon },
  {
    slot: "eyewear",
    label: "Glasses",
    none: "No glasses",
    icon: SunglassesIcon,
  },
  {
    slot: "earwear",
    label: "Ears",
    none: "Nothing on its ears",
    icon: HeadphonesIcon,
  },
  {
    slot: "neckwear",
    label: "Neck",
    none: "Nothing round its neck",
    icon: BowTieIcon,
  },
  { slot: "companion", label: "Extras", none: "No extras", icon: PuzzleIcon },
  {
    slot: "gag",
    label: "Silly",
    none: "Nothing silly",
    icon: MaskTheater01Icon,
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
