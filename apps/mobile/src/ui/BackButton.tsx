import { ChevronLeft } from "@gaia/shared/cards/brand-icons";
import { useRouter } from "expo-router";
import { GlassIconButton } from "./GlassIconButton";

interface BackButtonProps {
  testID?: string;
  /** Goes back within the screen instead of leaving it. */
  onPress?: () => void;
}

/** The one way back out of a screen. */
export function BackButton({ testID, onPress }: BackButtonProps) {
  const router = useRouter();
  return (
    <GlassIconButton
      icon={ChevronLeft}
      iconSize={22}
      accessibilityLabel="Back"
      testID={testID}
      onPress={onPress ?? router.back}
    />
  );
}
