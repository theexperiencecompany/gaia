import { Redirect, useRouter } from "expo-router";
import { toast } from "sonner-native";
import { followGaia } from "@/features/app-icon/app-icon-store";
import {
  useMyMascot,
  useSaveMascot,
} from "@/features/mascot/hooks/useMyMascot";
import { WardrobeScreen } from "@/features/mascot/wardrobe/WardrobeScreen";
import { useSessionStore } from "@/lib/session";

/** Change what the user's GAIA wears and what it is called. */
export default function WardrobeRoute() {
  const router = useRouter();
  const mascot = useMyMascot();
  const save = useSaveMascot();
  const isLocked = useSessionStore(({ session }) => session?.user.eraseAfter);
  if (isLocked) return <Redirect href="/" />;
  return (
    <WardrobeScreen
      mascot={mascot}
      onClose={router.back}
      onDone={(next) => {
        save(next).then(followGaia, (error: unknown) => {
          console.warn("[mascot] GAIA was not saved:", error);
          toast.error("Your GAIA wasn't saved. Try again in a moment.");
        });
        router.back();
      }}
    />
  );
}
