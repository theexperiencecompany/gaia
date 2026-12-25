import type { AuthenticatedUserResponse } from "@gaia/shared/api/generated";
import { draftFromServerPreferences } from "@gaia/shared/onboarding/state/derive";
import { firstNameOf } from "@gaia/shared/utils/firstName";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { Redirect, useRouter } from "expo-router";
import { BootScreen } from "@/components/BootScreen";
import { signOut } from "@/features/auth/auth-store";
import { usePlanStore } from "@/features/billing/usePlanStore";
import { conversationActions } from "@/features/chat/conversation-sync";
import { useIntegrations } from "@/features/integrations/hooks/useIntegrations";
import { useSaveMascot } from "@/features/mascot/hooks/useMyMascot";
import { OnboardingFlow } from "@/features/onboarding/components/OnboardingFlow";
import { useSignedInHome } from "@/features/onboarding/hooks/useSignedInHome";
import { markOnboarded } from "@/features/onboarding/mark-onboarded";
import { onboardingApi } from "@/features/onboarding/onboarding-api";
import type {
  InboxPort,
  PlanStatus,
} from "@/features/onboarding/onboarding-ports.types";
import {
  onboardingProgress,
  passedSteps,
} from "@/features/onboarding/onboarding-progress";
import { reachPort } from "@/features/onboarding/reach-port";
import {
  accountQuery,
  subscriptionStatusQuery,
} from "@/features/settings/settings-api";
import { type UserProfile, useSessionStore } from "@/lib/session";

function usePlan(): PlanStatus {
  const { data, isError, refetch } = useQuery({
    ...subscriptionStatusQuery,
    // A plan can start while another app is in front.
    refetchOnWindowFocus: "always",
  });
  const answered = data?.plan_type === "pro" ? "active" : "none";
  const state = data ? answered : isError ? "failed" : "loading";
  return { state, check: refetch };
}

const GMAIL = "gmail";

function useInbox(isPaid: boolean): InboxPort {
  const { integrations, connectIntegration } = useIntegrations({
    isEnabled: isPaid,
  });
  return {
    isConnected: integrations.some(
      ({ id, status }) => id === GMAIL && status === "connected",
    ),
    connect: async () => {
      const { status } = await connectIntegration(GMAIL);
      return status === "error" ? "failed" : status;
    },
  };
}

interface OnboardingProps {
  user: UserProfile;
  account: AuthenticatedUserResponse;
}

function Onboarding({ user, account }: OnboardingProps) {
  const router = useRouter();
  const cache = useQueryClient();
  const plan = usePlan();
  const inbox = useInbox(plan.state === "active");
  const saveMascot = useSaveMascot();
  // From the first screen on, so the prices are there before the plans are.
  const planStore = usePlanStore();
  const openChat = async () => {
    await markOnboarded();
    router.replace("/");
  };
  return (
    <OnboardingFlow
      ports={{
        user,
        firstName: firstNameOf(account),
        mascot: account.mascot ?? undefined,
        saveMascot,
        serverDraft: draftFromServerPreferences(
          account.onboarding ?? undefined,
          account.mascot,
        ),
        progress: onboardingProgress,
        passedSteps,
        ...onboardingApi,
        complete: async (request) => {
          const finished = await onboardingApi.complete(request);
          const { getting_started_conversation_id: firstChat } =
            finished.user.onboarding;
          await conversationActions
            .open(firstChat ?? null)
            .catch((error: unknown) =>
              console.warn("[onboarding] first chat did not open:", error),
            );
          return finished;
        },
        onSaved: () =>
          void cache.invalidateQueries({ queryKey: accountQuery.queryKey }),
        inbox,
        plan,
        planStore,
        reach: reachPort,
        onFinished: () => void openChat(),
        onSignOut: () => void signOut(),
        onContactSupport: () => router.push("/settings/help"),
      }}
    />
  );
}

/** For a signed-in person the server says has not finished; anyone else goes to their chat. */
export default function OnboardingRoute() {
  const user = useSessionStore(({ session }) => session?.user);
  const status = useSessionStore((state) => state.status);
  const home = useSignedInHome();
  const { data: account } = useQuery({
    ...accountQuery,
    enabled: !!user,
    // There is nothing to show without it, so a bad connection is waited out.
    retry: true,
  });
  if (status === "loading") return <BootScreen />;
  if (!user) return <Redirect href="/login" />;
  if (user.eraseAfter) return <Redirect href="/" />;
  if (home === "chat") return <Redirect href="/" />;
  if (!account) return <BootScreen />;
  // Each account has its own progress, so another one starts its own flow.
  return <Onboarding key={user.id} user={user} account={account} />;
}
