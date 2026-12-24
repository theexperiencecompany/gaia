import { Alert } from "react-native";
import { toast } from "sonner-native";
import { signOut } from "./auth-store";

async function signOutAndReport(): Promise<void> {
  if (await signOut()) return;
  toast("Signed out on this phone", {
    description:
      "GAIA couldn't be reached, so it will finish when this phone is back online. Until then you can also unlink it on the web, in Settings.",
  });
}

/** Ask before signing this phone out. */
export function confirmSignOut(): void {
  Alert.alert("Sign out?", "You will need to sign in again on this phone.", [
    { text: "Cancel", style: "cancel" },
    {
      text: "Sign out",
      style: "destructive",
      onPress: () =>
        void signOutAndReport().catch(() => toast.error("Couldn't sign out")),
    },
  ]);
}
