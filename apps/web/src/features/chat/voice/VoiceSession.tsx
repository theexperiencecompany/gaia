"use client";

import {
  RoomAudioRenderer,
  RoomContext,
  StartAudio,
  useLocalParticipant,
  useVoiceAssistant,
} from "@livekit/components-react";
import { useEffect, useState } from "react";
import { useCallConversation } from "@/features/chat/voice/hooks/useCallConversation";
import { useCallRoom } from "@/features/chat/voice/hooks/useCallRoom";
import { useCallTurns } from "@/features/chat/voice/hooks/useCallTurns";
import { followSound } from "@/features/chat/voice/sound";
import { toast } from "@/lib/toast";
import { useVoiceModeActions } from "@/stores/voiceModeStore";

/** Everything that needs the room; it shows itself only through the call's state. */
function Call({ canHear }: Readonly<{ canHear: boolean }>) {
  const { setControls } = useVoiceModeActions();
  const { localParticipant, microphoneTrack } = useLocalParticipant();
  const { audioTrack } = useVoiceAssistant();
  // What was asked for: the track itself only follows once it is published.
  const [isMuted, setIsMuted] = useState(false);
  const { say } = useCallConversation();
  useCallTurns(canHear, isMuted);

  const yours = microphoneTrack?.track?.mediaStreamTrack ?? null;
  const gaias = audioTrack?.publication.track?.mediaStreamTrack ?? null;
  useEffect(() => followSound(yours, gaias), [yours, gaias]);

  useEffect(() => {
    setControls({
      say,
      toggleMute: () => {
        setIsMuted(!isMuted);
        localParticipant
          .setMicrophoneEnabled(isMuted)
          .catch((error: unknown) => {
            setIsMuted(isMuted);
            console.error("[voice] the microphone did not change", error);
            toast.error("Your microphone did not respond. Try again.");
          });
      },
    });
  }, [setControls, say, isMuted, localParticipant]);
  return null;
}

/** One live call. The chat around it stays as it is; this loads LiveKit and keeps the call's state. */
export function VoiceSession({ onEnd }: Readonly<{ onEnd: () => void }>) {
  const { room, canHear } = useCallRoom(onEnd);
  if (!room) return null;
  return (
    <RoomContext.Provider value={room}>
      <Call canHear={canHear} />
      <RoomAudioRenderer />
      {/* Shown only while the browser keeps the page silent. */}
      <StartAudio
        label="Tap to hear GAIA"
        className="fixed top-16 left-1/2 z-nav -translate-x-1/2 cursor-pointer rounded-full bg-accent px-5 py-2.5 text-sm font-medium text-accent-foreground"
      />
    </RoomContext.Provider>
  );
}
