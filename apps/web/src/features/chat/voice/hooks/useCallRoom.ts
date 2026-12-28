import { useQueryClient } from "@tanstack/react-query";
import {
  DisconnectReason,
  ParticipantEvent,
  Room,
  RoomEvent,
} from "livekit-client";
import { useEffect, useEffectEvent, useState } from "react";
import useConnectionDetails from "@/features/chat/voice/hooks/useConnectionDetails";
import { track } from "@/lib/analytics";
import { toast } from "@/lib/toast";
import { useDiscoveredConversationId } from "@/stores/voiceModeStore";

/** GAIA should be in the call by now. */
const READY_TIMEOUT_MS = 10_000;
/** The worker closes the room when it has said all it had to say. */
const ENDED_BY_GAIA: ReadonlySet<DisconnectReason> = new Set([
  DisconnectReason.ROOM_DELETED,
  DisconnectReason.ROOM_CLOSED,
  DisconnectReason.PARTICIPANT_REMOVED,
]);

const whyNot = (error: Error) =>
  error.name === "NotAllowedError"
    ? // The browser asks only once for each site; after a no it refuses without a word.
      "Microphone access is blocked. Click the mic icon in the address bar to allow it, then start voice again."
    : `Voice could not start: ${error.message}`;

/** The room of one call, joined at once and left with the page; `canHear` once the microphone is open. */
export function useCallRoom(onEnd: () => void): {
  room: Room | null;
  canHear: boolean;
} {
  const [room, setRoom] = useState<Room | null>(null);
  const [canHear, setCanHear] = useState(false);
  // The token is for the conversation the call began in; one named later must not ask for another.
  const discoveredId = useDiscoveredConversationId();
  const [conversationId] = useState(() => discoveredId ?? undefined);
  const { existingOrRefreshConnectionDetails } =
    useConnectionDetails(conversationId);
  const queryClient = useQueryClient();

  const join = useEffectEvent(async (room: Room) => {
    await Promise.all([
      // What you say from here on is kept until GAIA is there to hear it.
      room.localParticipant.setMicrophoneEnabled(true, undefined, {
        preConnectBuffer: true,
      }),
      existingOrRefreshConnectionDetails().then((details) => {
        if (!details.serverUrl)
          throw new Error("the server gave no room to join");
        return room.connect(details.serverUrl, details.participantToken);
      }),
    ]);
    track("voice:mode_started", { conversation_id: conversationId });
  });
  const noteStop = useEffectEvent(() =>
    track("voice:mode_stopped", { conversation_id: discoveredId ?? undefined }),
  );
  const fail = useEffectEvent((message: string) => {
    toast.error(message);
    onEnd();
  });
  const endQuietly = useEffectEvent(onEnd);

  useEffect(() => {
    let isLeaving = false;
    let hasJoined = false;
    // Never joined twice: leaving a room stops the microphone it was given.
    const room = new Room();
    setRoom(room);
    // The click that started the call may still unlock sound; GAIA's first word comes too late for that.
    room.startAudio().catch(() => {
      // The page then shows a button for it.
    });
    room.localParticipant.once(ParticipantEvent.AudioStreamAcquired, () => {
      if (!isLeaving) setCanHear(true);
    });
    const end = (reason?: DisconnectReason) => {
      if (isLeaving) return;
      if (reason !== undefined && ENDED_BY_GAIA.has(reason)) endQuietly();
      else fail("The call was cut off. Start voice again to go on.");
    };
    room.on(RoomEvent.Disconnected, end);
    join(room).then(
      () => {
        hasJoined = true;
      },
      (error: Error) => {
        if (!isLeaving) fail(whyNot(error));
      },
    );
    const timer = setTimeout(() => {
      if (room.remoteParticipants.size === 0)
        fail("GAIA did not pick up. Try again in a moment.");
    }, READY_TIMEOUT_MS);
    return () => {
      isLeaving = true;
      clearTimeout(timer);
      room.off(RoomEvent.Disconnected, end);
      void room.disconnect();
      if (hasJoined) noteStop();
      // A token is for one room, which ends with the call.
      queryClient.removeQueries({ queryKey: ["connectionDetails"] });
    };
  }, [queryClient]);

  return { room, canHear };
}
