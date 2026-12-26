"use client";

import { withoutFinishedCall } from "@shared/cards/thread/live-steps";
import { sendingLoadingRow } from "@shared/conversation";
import { useChatActivity } from "@shared/mascot/useChatActivity";
import { type ReactNode, useMemo, useState } from "react";
import { createPortal } from "react-dom";
import { useLiveConversation } from "@/features/chat/live/liveConversationStore";
import { Mascot } from "@/features/mascot/components/Mascot";
import {
  MascotMenu,
  MascotMenuProvider,
} from "@/features/mascot/components/MascotMenu";
import { useMascot } from "@/features/mascot/hooks/useMascot";
import { useChatStore } from "@/stores/chatStore";
import { chosenSlot, SlotsProvider } from "./slots";
import type { Slot, Slots } from "./slots.types";
import { useMovingHost } from "./useMovingHost";

/** The one living GAIA of the chat on screen, in the place it belongs now. */
function useStage() {
  const [slots, setSlots] = useState<readonly Slot[]>([]);
  // Between two places it waits in the last one, so it never has to wake again.
  const [last, setLast] = useState<Slot>();
  const slot = chosenSlot(slots) ?? last;
  if (slot !== last) setLast(slot);
  const { host, remember } = useMovingHost(slot?.element);
  const places = useMemo<Slots>(
    () => ({
      open: (opened) => {
        setSlots((now) => [...now, opened]);
        return () => {
          remember();
          setSlots((now) =>
            now.filter(({ element }) => element !== opened.element),
          );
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
  return { slot, host, places };
}

/** Everything of a chat that has a place for GAIA goes in here. */
export function GaiaStage({ children }: Readonly<{ children: ReactNode }>) {
  const look = useMascot();
  const conversationId = useChatStore((state) => state.activeConversationId);
  const { view, sends } = useLiveConversation(conversationId);
  const activity = useChatActivity(
    conversationId,
    view,
    withoutFinishedCall(sendingLoadingRow(view, sends), view),
  );
  const { slot, host, places } = useStage();
  return (
    <MascotMenuProvider>
      <SlotsProvider value={places}>
        {children}
        {slot &&
          host &&
          createPortal(
            <MascotMenu>
              <Mascot
                look={look}
                size={slot.size}
                isAlive
                activity={slot.act?.activity ?? activity}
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
