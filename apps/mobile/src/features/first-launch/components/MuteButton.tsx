import { useState } from "react";
import { Pressable, StyleSheet } from "react-native";
import { VolumeHighIcon, VolumeMute01Icon } from "@/components/icons";
import { ROOM_COLOUR } from "../lib/layout";
import { isSoundMuted, setMuted } from "../lib/sound";

/** As small as it can be and still be hit. */
export function MuteButton({ isOnWhite }: { isOnWhite: boolean }) {
  const [isMuted, setIsMuted] = useState(isSoundMuted);
  const Icon = isMuted ? VolumeMute01Icon : VolumeHighIcon;
  return (
    <Pressable
      testID="first-launch-mute"
      accessibilityRole="button"
      accessibilityLabel={isMuted ? "Unmute" : "Mute"}
      hitSlop={8}
      onPress={() => {
        setMuted(!isMuted);
        setIsMuted(!isMuted);
      }}
      style={styles.button}
    >
      <Icon size={14} color={isOnWhite ? ROOM_COLOUR : "#ffffff"} />
    </Pressable>
  );
}

const styles = StyleSheet.create({
  button: {
    width: 30,
    height: 30,
    alignItems: "center",
    justifyContent: "center",
    opacity: 0.5,
  },
});
