import type { PurchasePhase } from "@gaia/shared/billing";
import { useRouter } from "expo-router";
import { View } from "react-native";
import { Button } from "@/components/card-kit/button";
import { Text } from "@/components/card-kit/elements";
import { Spinner } from "@/components/card-kit/loading";
import { confirmSignOut } from "@/features/auth/confirm-sign-out";
import { sayOtherAccount } from "./other-account";
import { purchaseDesk } from "./purchases";

type ShownPhase = Exclude<
  PurchasePhase,
  { name: "idle" | "opening" | "failed" }
>;

const WORDS: Record<
  Exclude<ShownPhase["name"], "other-account">,
  { title: string; body?: string }
> = {
  confirming: { title: "Confirming with Apple" },
  unconfirmed: {
    title: "Almost there",
    body: "Apple took your payment, but we can't reach GAIA yet. We'll keep trying. You won't be charged twice.",
  },
  waiting: {
    title: "Waiting for approval",
    body: "We've sent the request. GAIA Pro turns on as soon as it's approved, and you can close this.",
  },
  done: {
    title: "You're all set.",
    body: "GAIA Pro is on, here and everywhere else you use GAIA.",
  },
  "already-pro": { title: "You already have GAIA Pro." },
};

interface PurchaseProgressProps {
  phase: ShownPhase;
  onDone: () => void;
}

/** What happened after the tap on Subscribe, until there is nothing left to say. */
export function PurchaseProgress({ phase, onDone }: PurchaseProgressProps) {
  const router = useRouter();
  const { title, body } =
    phase.name === "other-account"
      ? { title: "Another account", body: sayOtherAccount(phase.account) }
      : WORDS[phase.name];

  const renderButtons = () => {
    switch (phase.name) {
      case "confirming":
        return <Spinner />;
      case "unconfirmed":
        return (
          <Button
            fullWidth
            onPress={() => void purchaseDesk.settleUnfinished()}
          >
            <Text>Try again</Text>
          </Button>
        );
      case "other-account":
        return (
          <>
            <Button fullWidth onPress={confirmSignOut}>
              <Text>Sign out</Text>
            </Button>
            <Button
              variant="ghost"
              fullWidth
              onPress={() => router.push("/settings/help")}
            >
              <Text>Get help</Text>
            </Button>
          </>
        );
      default:
        return (
          <Button fullWidth onPress={onDone}>
            <Text>Done</Text>
          </Button>
        );
    }
  };

  return (
    <View className="gap-3 py-6" testID={`purchase-${phase.name}`}>
      <Text className="text-2xl font-semibold">{title}</Text>
      {body ? <Text className="text-zinc-400">{body}</Text> : null}
      <View className="gap-2 pt-3">{renderButtons()}</View>
    </View>
  );
}
