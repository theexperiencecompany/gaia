"use client";

import { withoutFinishedCall } from "@shared/cards/thread/live-steps";
import { sendingLoadingRow } from "@shared/conversation";
import type { MascotActivity, MascotState } from "@shared/mascot/activity";
import { useChatActivity } from "@shared/mascot/useChatActivity";
import { type ReactNode, useMemo, useState } from "react";
import { createPortal } from "react-dom";
import { useLiveConversation } from "@/features/chat/live/liveConversationStore";
import { useGaiaPart } from "@/features/chat/voice/useGaiaPart";
import {
  MascotMenu,
  MascotMenuProvider,
} from "@/features/mascot/components/MascotMenu";
import { useMascot } from "@/features/mascot/hooks/useMascot";
import { useChatStore } from "@/stores/chatStore";
import { FeelingMascot } from "./FeelingMascot";
import { HELD_THINGS } from "./heldThings";
import { chosenSlot, SlotsProvider } from "./slots";
import type { Slot, Slots } from "./slots.types";
import { useMovingHost } from "./useMovingHost";

const without = (closed: Slot) => (slots: readonly Slot[]) =>
  slots.filter(({ element }) => element !== closed.element);

/** The one living GAIA of the chat on screen, in the place it belongs now. */
function useStage() {
  const [slots, setSlots] = useState<readonly Slot[]>([]);
  // Between two places it waits in the last one, so it never has to wake again.
  const [last, setLast] = useState<Slot>();
  const slot = chosenSlot(slots) ?? last;
  if (slot !== last) setLast(slot);
  const { host, remember } = useMovingHost(
    slot?.element,
    slot?.name === "voice",
  );
  const holder = slot?.name;
  const doors = useMemo<Omit<Slots, "holder">>(
    () => ({
      open: (opened) => {
        setSlots((now) => [...now, opened]);
        return () => {
          remember();
          setSlots(without(opened));
        };
      },
      update: (element, act) =>
        setSlots((now) =>
          now.some((one) => one.element === element && one.act !== act)
            ? now.map((one) =>
                one.element === element ? { ...one, act } : one,
              )
            : now,
        ),
    }),
    [remember],
  );
  const places = useMemo<Slots>(() => ({ ...doors, holder }), [doors, holder]);
  return { slot, host, places };
}

const EMPTY_HANDED: MascotActivity = { state: "idle" };

/** Everything of a chat that has a place for GAIA goes in here. */
export function GaiaStage({ children }: Readonly<{ children: ReactNode }>) {
  const look = useMascot();
  const callPart = useGaiaPart();
  const conversationId = useChatStore((state) => state.activeConversationId);
  const { view, sends } = useLiveConversation(conversationId);
  const activity = useChatActivity(
    conversationId,
    view,
    withoutFinishedCall(sendingLoadingRow(view, sends), view),
  );
  const { slot, host, places } = useStage();
  // Put away until the page is loaded again.
  const [putAway, setPutAway] = useState<ReadonlySet<MascotState>>(new Set());
  const own = slot?.act?.activity;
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
    <MascotMenuProvider>
      <SlotsProvider value={places}>
        {children}
        {slot &&
          host &&
          createPortal(
            <MascotMenu held={held || undefined}>
              <FeelingMascot
                look={look}
                size={slot.size}
                isAlive
                activity={
                  callPart ?? (isPutAway ? EMPTY_HANDED : (own ?? activity))
                }
                gaze={slot.act?.gaze}
                // Beside a line it works, and is not to be played with.
                pokeLabel={
                  slot.name === "work" ? undefined : `Say hi to ${look.name}`
                }
              />
            </MascotMenu>,
            host,
          )}
      </SlotsProvider>
    </MascotMenuProvider>
  );
}
