import { useRouter } from "expo-router";
import { toast } from "sonner-native";
import { followGaia } from "@/features/app-icon/app-icon-store";
import {
  useMyMascot,
  useSaveMascot,
} from "@/features/mascot/hooks/useMyMascot";
import { WardrobeScreen } from "@/features/mascot/wardrobe/WardrobeScreen";

/** Change what the user's GAIA wears and what it is called. */
export default function WardrobeRoute() {
  const router = useRouter();
  const mascot = useMyMascot();
  const save = useSaveMascot();
  return (
    <WardrobeScreen
      mascot={mascot}
      onClose={router.back}
      onDone={(next) => {
        save(next).then(
          (saved) =>
            // The icon only follows: a phone that refuses says why itself, and GAIA is saved.
            followGaia(saved).catch((error: unknown) =>
              console.warn("[app-icon] did not follow:", error),
            ),
          (error: unknown) => {
            console.warn("[mascot] GAIA was not saved:", error);
            toast.error("Your GAIA wasn't saved. Try again in a moment.");
          },
        );
        router.back();
      }}
    />
  );
}
