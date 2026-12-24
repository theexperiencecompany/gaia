import { ChevronLeft } from "@gaia/shared/cards/brand-icons";
import { useRouter } from "expo-router";
import { GlassIconButton } from "./GlassIconButton";

/** The one way back out of a screen. */
export function BackButton({ testID }: { testID?: string }) {
  const router = useRouter();
  return (
    <GlassIconButton
      icon={ChevronLeft}
      iconSize={22}
      accessibilityLabel="Back"
      testID={testID}
      onPress={router.back}
    />
  );
}
