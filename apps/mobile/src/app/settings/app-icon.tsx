import { AppIconScreen } from "@/features/app-icon/AppIconScreen";
import { useMyMascot } from "@/features/mascot/hooks/useMyMascot";

export default function AppIconRoute() {
  return <AppIconScreen look={useMyMascot()} />;
}
