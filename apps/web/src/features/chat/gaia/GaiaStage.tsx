"use client";

import { withoutFinishedCall } from "@shared/cards/thread/live-steps";
import { sendingLoadingRow } from "@shared/conversation";
import type { MascotActivity, MascotState } from "@shared/mascot/activity";
import { useChatActivity } from "@shared/mascot/useChatActivity";
import { type ReactNode, useMemo, useState } from "react";
import { createPortal } from "react-dom";
import { useLiveConversation } from "@/features/chat/live/liveConversationStore";
import {
  MascotMenu,
  MascotMenuProvider,
} from "@/features/mascot/components/MascotMenu";
import { useChatStore } from "@/stores/chatStore";
import { FeelingMascot } from "./FeelingMascot";
import { HELD_THINGS } from "./heldThings";
import { chosenSlot, SlotsProvider } from "./slots";
import type { Slot, Slots } from "./slots.types";
import { useChatLook } from "./useChatLook";
import { useMovingHost } from "./useMovingHost";

const without = (closed: Slot) => (slots: readonly Slot[]) =>
  slots.filter(({ element }) => element !== closed.element);

interface StageState {
  slots: readonly Slot[];
  last: Slot | undefined;
}

const withNextSlots = (
  prev: StageState,
  nextSlots: readonly Slot[],
): StageState => ({
  slots: nextSlots,
  last: chosenSlot(nextSlots) ?? prev.last,
});

/** The one living GAIA of the chat on screen, in the place it belongs now. */
function useStage() {
  // Between two places it waits in the last one, so it never has to wake again.
  const [state, setState] = useState<StageState>({
    slots: [],
    last: undefined,
  });
  const slot = chosenSlot(state.slots) ?? state.last;
  const { host, remember } = useMovingHost(slot?.element);
  const places = useMemo<Slots>(
    () => ({
      open: (opened) => {
        setState((prev) => withNextSlots(prev, [...prev.slots, opened]));
        return () => {
          remember();
          setState((prev) => withNextSlots(prev, without(opened)(prev.slots)));
        };
      },
      update: (element, act) =>
        setState((prev) =>
          prev.slots.some((one) => one.element === element && one.act !== act)
            ? withNextSlots(
                prev,
                prev.slots.map((one) =>
                  one.element === element ? { ...one, act } : one,
                ),
              )
            : prev,
        ),
    }),
    [remember],
  );
  return { slot, host, places };
}

const EMPTY_HANDED: MascotActivity = { state: "idle" };

/** Portal-only mascot leaf so live SSE conversation updates never re-render GaiaStage itself. */
function StageMascot({ slot }: Readonly<{ slot: Slot }>) {
  const look = useChatLook();
  const conversationId = useChatStore((state) => state.activeConversationId);
  const { view, sends } = useLiveConversation(conversationId);
  const activity = useChatActivity(
    conversationId,
    view,
    withoutFinishedCall(sendingLoadingRow(view, sends), view),
  );
  // Put away until the page is loaded again.
  const [putAway, setPutAway] = useState<ReadonlySet<MascotState>>(new Set());
  const own = slot.act?.activity;
  const thing = own && HELD_THINGS[own.state];
  const isPutAway = own !== undefined && putAway.has(own.state);
  const held = own &&
    thing && {
      label: thing,
      isHeld: !isPutAway,
      onChange: (isHeld: boolean) =>
        setPutAway((now) => {
          const next = new Set(now);
          if (isHeld) next.delete(own.state);
          else next.add(own.state);
          return next;
        }),
    };

  return (
    <MascotMenu held={held || undefined}>
      <FeelingMascot
        look={look}
        size={slot.size}
        isAlive
        activity={isPutAway ? EMPTY_HANDED : (own ?? activity)}
        gaze={slot.act?.gaze}
        // Beside a line it works, and is not to be played with.
        pokeLabel={slot.name === "work" ? undefined : `Say hi to ${look.name}`}
      />
    </MascotMenu>
  );
}

/** Everything of a chat that has a place for GAIA goes in here. */
export function GaiaStage({ children }: Readonly<{ children: ReactNode }>) {
  const { slot, host, places } = useStage();
  return (
    <MascotMenuProvider>
      <SlotsProvider value={places}>
        {children}
        {slot && host && createPortal(<StageMascot slot={slot} />, host)}
      </SlotsProvider>
    </MascotMenuProvider>
  );
}
