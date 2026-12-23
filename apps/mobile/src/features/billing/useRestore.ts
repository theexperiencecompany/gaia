import type { RestoreOutcome } from "@gaia/shared/billing";
import { useMutation } from "@tanstack/react-query";
import { Alert } from "react-native";
import { toast } from "sonner-native";
import { sayOtherAccount } from "./other-account";
import { purchaseDesk } from "./purchases";

function say(outcome: RestoreOutcome): void {
  switch (outcome.name) {
    case "restored":
      toast.success("GAIA Pro is back on.");
      return;
    case "nothing":
      Alert.alert("We didn't find a purchase on this Apple Account.");
      return;
    case "other-account":
      Alert.alert(sayOtherAccount(outcome.account));
      return;
    case "unreachable":
      toast.error("We couldn't reach GAIA. Try again.");
      return;
    case "closed":
      return;
  }
}

/** Look for a purchase this phone's Apple Account already pays for. */
export function useRestore() {
  const restore = useMutation({
    mutationFn: purchaseDesk.restore,
    onSuccess: say,
  });
  return { restore: () => restore.mutate(), isRestoring: restore.isPending };
}
