import { DEFAULT_MASCOT } from "@gaia/shared/mascot/options";
import { LinearGradient } from "expo-linear-gradient";
import { type ReactNode, useState } from "react";
import { StyleSheet, Text, View } from "react-native";
import {
  useSafeAreaFrame,
  useSafeAreaInsets,
} from "react-native-safe-area-context";
import { MascotStill } from "@/features/mascot/components/MascotStill";
import { fonts } from "@/ui/theme";
import { EDGE_RADIUS, layOut, ROOM_COLOUR } from "../lib/layout";
import { LAST } from "../words";
import { WindowContent } from "./WindowContent";

const GLASS = ["#1273b0", "#1a86cb", "#2b9fe4"] as const;

/** The finished window without anything that can fail: no canvas, no animation, no sound. */
export function PlainLaunch({ children }: { children: ReactNode }) {
  const { width, height } = useSafeAreaFrame();
  const insets = useSafeAreaInsets();
  const [content, setContent] = useState(0);
  const { box, column, ball } = layOut({ width, height, insets, content });
  return (
    <View style={styles.room} testID="first-launch-plain">
      <LinearGradient
        colors={GLASS}
        style={[
          styles.glass,
          { left: box.x, top: box.y, width: box.w, height: box.h },
        ]}
      />
      <View style={{ alignSelf: "center", marginTop: box.y, width: column }}>
        <WindowContent
          title={<Text style={styles.title}>{LAST.join("\n")}</Text>}
          isOpen
          isThere
          height={height - box.y}
          screenHeight={height}
          onHeight={setContent}
          onReach={() => undefined}
        >
          {children}
        </WindowContent>
      </View>
      <View
        pointerEvents="none"
        style={[styles.gaia, { left: (width - ball) / 2, top: box.y - ball }]}
      >
        <MascotStill look={DEFAULT_MASCOT} size={ball} />
      </View>
    </View>
  );
}

const styles = StyleSheet.create({
  room: { flex: 1, backgroundColor: ROOM_COLOUR },
  glass: {
    position: "absolute",
    borderRadius: EDGE_RADIUS,
    borderCurve: "continuous",
    borderWidth: 1,
    borderColor: "rgba(196,244,255,0.55)",
  },
  gaia: { position: "absolute" },
  title: {
    color: "#ffffff",
    fontFamily: fonts.title,
    fontSize: 40,
    lineHeight: 47,
    textAlign: "center",
  },
});
