import { Redirect } from "expo-router";
import { AppIconScreen } from "@/features/app-icon/AppIconScreen";
import { useMyMascot } from "@/features/mascot/hooks/useMyMascot";
import { DEV_SCREENS } from "@/lib/constants";

/** The app icon's settings page without signing in. In a version that cannot change it, it says so. */
export default function AppIconPreview() {
  const look = useMyMascot();
  if (!DEV_SCREENS) return <Redirect href="/" />;
  return <AppIconScreen look={look} />;
}
