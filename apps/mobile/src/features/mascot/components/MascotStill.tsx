import { composeStill } from "@gaia/shared/mascot/composeStill";
import { stillBoxes } from "@gaia/shared/mascot/figure";
import type { MascotLook } from "@gaia/shared/mascot/options";
import { MASCOT_SKINS } from "@gaia/shared/mascot/skinCatalog";
import { Image } from "expo-image";
import { StyleSheet, View } from "react-native";
import { artSource } from "../lib/art";

interface MascotStillProps {
  look: MascotLook;
  /** The ball's width in points; a hat or wings reach past it without taking room. */
  size: number;
}

/** GAIA standing still: a few pictures on top of each other, light enough for a long list. */
export function MascotStill({ look, size }: MascotStillProps) {
  const boxes = stillBoxes(size, MASCOT_SKINS[look.skin].size);
  return (
    <View pointerEvents="none" style={{ width: size, height: size }}>
      {composeStill(look).map(({ path, box, tint }) => (
        <Image
          key={path}
          source={artSource(path)}
          tintColor={tint}
          contentFit="contain"
          style={[styles.layer, boxes[box]]}
        />
      ))}
    </View>
  );
}

const styles = StyleSheet.create({ layer: { position: "absolute" } });
