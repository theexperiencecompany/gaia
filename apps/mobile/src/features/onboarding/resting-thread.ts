import { type Row, restingPlace } from "@gaia/shared/onboarding/restingPlace";
import { Keyboard, type View } from "react-native";
import type { SharedValue } from "react-native-reanimated";
import { FOOTER_GAP_ABOVE, FOOTER_GAP_BELOW } from "@/ui/FloatingFooter";
import type { ThreadMover } from "./hooks/useThreadMover";
import type { Motion } from "./motion";

/** Let go this close to the resting place, and the thread finishes the way there. */
const NEARLY_THERE = 56;

/** What floats while they write in their own words. */
export const OWN_WORDS_FOOTER = "own-words";

export interface RowPlace {
  bottom: number;
  height: number;
}

export interface ThreadRowHandle {
  view: View;
  canStart: boolean;
  /** Where the row is, for hiding it once it has gone under the header. */
  place: SharedValue<RowPlace | null>;
  last?: RowPlace;
}

interface Surroundings {
  mover: ThreadMover;
  motion: Motion;
  headerSpace: number;
  /** Under the footer when no keyboard is up. */
  footerRest: number;
  /** Room kept for a button that is not there yet, so its coming moves nothing. */
  reservedFooter: number;
  /** They are reading what was said before, and may want the way back down. */
  onReading: (isReadingBack: boolean) => void;
}

/**
 * Keeps a conversation at its resting place (see restingPlace). It measures right after React
 * changes the rows and before they are drawn, so a move starts with what caused it.
 */
export class RestingThread {
  private readonly rows = new Set<ThreadRowHandle>();
  private around: Surroundings | null = null;
  private content: View | null = null;
  private viewport = 0;
  private lift = 0;
  /** The box is always there, so its height is known before it opens. */
  private boxHeight = 0;
  private footerHeight = 0;
  private floating: string | null = null;
  private stepKey: string | null = null;
  private hasRested = false;
  private isReading = false;
  private isCheckDue = false;
  private isPutAway = false;
  private isDragged = false;
  /** How much of the end the footer covers at rest. */
  private hidden = 0;

  surroundWith = (around: Surroundings) => {
    this.around = around;
  };
  setContent = (view: View | null) => {
    this.content = view;
  };

  addRow = (row: ThreadRowHandle) => {
    this.rows.add(row);
    this.check();
    return () => {
      this.rows.delete(row);
      this.check();
    };
  };

  /** Something changed size, came or went. Many changes at once are looked at once. */
  check = () => {
    if (this.isCheckDue) return;
    this.isCheckDue = true;
    queueMicrotask(() => {
      this.isCheckDue = false;
      this.settle();
    });
  };

  float = (id: string) => {
    if (this.floating === id) return;
    if (id === OWN_WORDS_FOOTER) this.around?.mover.markPlace();
    this.floating = id;
    this.check();
  };
  unfloat = (id: string) => {
    if (this.floating !== id) return;
    this.floating = null;
    this.check();
  };

  onViewport = (height: number) => {
    if (height === this.viewport) return;
    this.viewport = height;
    this.settle(true);
  };
  onBox = (height: number) => {
    this.boxHeight = height;
    this.settle();
  };
  onFooter = (height: number) => {
    this.footerHeight = height;
    this.settle();
  };
  onKeyboard = (height: number) => {
    if (height > 0) this.isPutAway = false;
    const rest = this.around?.footerRest ?? 0;
    this.lift = height > 0 ? Math.max(0, height + FOOTER_GAP_BELOW - rest) : 0;
    this.settle();
  };

  putKeyboardAway = () => {
    this.isPutAway = true;
    Keyboard.dismiss();
  };
  /** Whether a finger sent the keyboard away: a tap on the thread, or a drag. iOS may too, unasked. */
  wasKeyboardPutAway = () => this.isPutAway;

  /** A new step always takes the view, and starts without a keyboard. */
  takeStep = (stepKey: string) => {
    if (stepKey === this.stepKey) return;
    this.stepKey = stepKey;
    Keyboard.dismiss();
    this.lift = 0;
    this.stopReading();
    this.settle();
  };

  onDragStart = () => {
    this.isDragged = true;
    this.isPutAway = true;
    this.isReading = true;
    this.around?.mover.stop();
    this.around?.mover.setReveal(true, this.around.motion);
  };
  /** Whether a finger is moving the thread: then what is under it was not tapped. */
  isBeingDragged = () => this.isDragged;
  onLetGo = () => {
    this.isDragged = false;
  };
  /** The thread stands still again after a drag. */
  onDragEnd = () => {
    if (!this.isReading || !this.around) return;
    const { offset, rest } = this.around.mover;
    const distance = offset.get() - rest.get();
    // Scrolled towards what the footer covers, however little that is, they came to read it.
    const isReadingOn = this.hidden > 0 && distance > 0;
    if (Math.abs(distance) < NEARLY_THERE && !isReadingOn) this.returnToRest();
    else this.around.onReading(distance < 0);
  };
  returnToRest = () => {
    this.around?.onReading(false);
    this.stopReading();
    this.settle();
  };

  private stopReading() {
    if (!this.isReading) return;
    this.isReading = false;
    this.around?.mover.setReveal(false, this.around.motion);
  }

  private measure(): Row[] {
    const { content } = this;
    if (!content) return [];
    const measured: Row[] = [];
    for (const row of this.rows)
      row.view.measureLayout(content, (_x, top, _width, height) => {
        if (height === 0) return;
        const bottom = top + height;
        measured.push({ top, bottom, canStart: row.canStart });
        if (row.last?.bottom === bottom && row.last.height === height) return;
        row.last = { bottom, height };
        row.place.set(row.last);
      });
    return measured;
  }

  private settle(isInstant = false) {
    if (this.viewport === 0 || !this.around) return;
    const { mover, motion, headerSpace, footerRest, reservedFooter } =
      this.around;
    const rows = this.measure();
    if (rows.length === 0) return;
    const { lift } = this;
    const isWriting = this.floating === OWN_WORDS_FOOTER;
    const buttonHeight = this.floating === null ? 0 : this.footerHeight;
    const footer =
      Math.max(
        lift > 0 ? 0 : reservedFooter,
        isWriting ? this.boxHeight : buttonHeight,
      ) +
      footerRest +
      lift +
      FOOTER_GAP_ABOVE;
    const height = this.viewport - headerSpace;
    const place = restingPlace(rows, height - footer);
    if (!place) return;
    this.hidden = place.hidden;
    const shape = { height, footer, lift };
    // What they scrolled on to read has gone, and there is nothing where they are.
    if (
      this.isReading &&
      !this.isDragged &&
      mover.offset.get() > place.anchorTop + place.hidden + 1
    )
      this.stopReading();
    if (this.isReading) {
      mover.go("here", shape, motion, false);
      return;
    }
    // Writing with the keyboard away: the thread is where it was before they began.
    const isAside = isWriting && lift === 0;
    const isFirst = !this.hasRested;
    this.hasRested = true;
    mover.go(
      isAside ? "beforeKeyboard" : place.anchorTop,
      shape,
      motion,
      isInstant || isFirst || motion.isStill,
    );
  }
}
