import type { AskButton } from "@shared/api/generated";

import type { KeptEdits } from "@/features/tasks/stores/askEditsStore";

/** What you did on an ask before you answer it. */
export interface AskEdits
  extends Pick<KeptEdits, "words" | "picked" | "own" | "filesOut"> {
  /** The actions still ticked. */
  ticked: string[];
  /** GAIA is changing a text of it. */
  isChanging?: boolean;
}

/** A button of an ask as it stands now. */
export interface ShownButton {
  button: AskButton;
  label: string;
  /** Where there is little room. */
  short: string;
  /** It can be pressed; until then its label says what is missing. */
  isReady: boolean;
}

/** A button as it is drawn, wherever it stands. */
export interface Pressable {
  label: string;
  onPress: () => void;
  /** It needs something of you first, which its label says. */
  isDisabled?: boolean;
}

/** What stands at the foot of an ask: the ways to answer it. */
export interface AskFoot {
  isBusy: boolean;
  /** Unset when it is answered in words. */
  main?: Pressable;
  other?: Pressable;
  /** Unset when it cannot wait. */
  onLater?: () => void;
}
