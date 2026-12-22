import { Image } from "expo-image";
import { useLocalSearchParams, useRouter } from "expo-router";
import { Pressable, ScrollView, useWindowDimensions } from "react-native";
import { fileSource } from "@/lib/api";

/** One image, full screen: pinch to zoom, tap to close. */
export default function ImageScreen() {
  const { url } = useLocalSearchParams<{ url: string }>();
  const { width, height } = useWindowDimensions();
  const router = useRouter();
  return (
    <ScrollView
      style={{ backgroundColor: "#000000" }}
      maximumZoomScale={4}
      minimumZoomScale={1}
      centerContent
      contentInsetAdjustmentBehavior="never"
    >
      <Pressable accessibilityLabel="Close image" onPress={router.back}>
        <Image
          source={fileSource(url)}
          style={{ width, height }}
          contentFit="contain"
        />
      </Pressable>
    </ScrollView>
  );
}
