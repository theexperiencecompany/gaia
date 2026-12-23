import { Alert } from "react-native";
import { toast } from "sonner-native";
import { signOut } from "./auth-store";

/** Ask before signing this phone out. */
export function confirmSignOut(): void {
  Alert.alert("Sign out?", "You will need to sign in again on this phone.", [
    { text: "Cancel", style: "cancel" },
    {
      text: "Sign out",
      style: "destructive",
      onPress: () =>
        void signOut().catch(() => toast.error("Couldn't sign out")),
    },
  ]);
}
