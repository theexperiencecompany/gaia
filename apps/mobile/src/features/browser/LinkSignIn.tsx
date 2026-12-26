import type { SignInPageResponse } from "@gaia/shared/api/generated";
import { chatAppOf } from "@gaia/shared/constants/chat-apps";
import type { MascotActivity } from "@gaia/shared/mascot/activity";
import { useMutation, useQuery } from "@tanstack/react-query";
import { Redirect, useRouter } from "expo-router";
import { useEffect } from "react";
import { Linking } from "react-native";
import { browserApi } from "@/components/card-kit/browser";
import { Alert01Icon, Globe02Icon } from "@/components/icons";
import { AuthStatusScreen } from "@/features/auth/components/AuthStatusScreen";
import { Mascot } from "@/features/mascot/components/Mascot";
import { useMyMascot } from "@/features/mascot/hooks/useMyMascot";
import { ApiError, api } from "@/lib/api";
import { webUrl } from "@/lib/constants";
import { useColors } from "@/ui/theme";
import { signInToSite } from "../../../modules/site-sign-in";

const HTTP_NOT_FOUND = 404;
const MASCOT_PT = 96;
const DONE: MascotActivity = { state: "done" };

/** The live browser behind a texted link, for a step that is not a sign-in made here. */
export function LivePageRedirect({ code }: Readonly<{ code: string }>) {
  const url = webUrl(`/live/${encodeURIComponent(code)}`);
  return (
    <Redirect
      href={{ pathname: "/file", params: { url, name: "Live browser" } }}
    />
  );
}

/** Closing the site hands nothing over: null, and it can be opened again. */
async function signIn({ handoff_id, url, sites }: SignInPageResponse) {
  const login = await signInToSite(url, sites);
  if (!login) return null;
  // Sent as the signed-in user, not by the link's code: a link made by someone else gets no login.
  return (await browserApi.finishSignIn(handoff_id, login)).status;
}

/** A texted sign-in link, opened in the app: straight to the real site, then back to the chat. */
export function LinkSignIn({
  code,
  chat,
}: Readonly<{
  code: string;
  /** The chat app the link was sent in, as the link says it. */
  chat?: string;
}>) {
  const mascot = useMyMascot();
  const router = useRouter();
  const colors = useColors();
  const page = useQuery({
    queryKey: ["browser-link-sign-in", code],
    queryFn: () =>
      api.get<SignInPageResponse>(
        `/browser/live/${encodeURIComponent(code)}/sign-in`,
      ),
    staleTime: Number.POSITIVE_INFINITY,
    gcTime: 0,
    retry: false,
  });
  const { mutate, ...made } = useMutation({ mutationFn: signIn });

  useEffect(() => {
    if (page.data) mutate(page.data);
  }, [page.data, mutate]);

  if (page.error instanceof ApiError && page.error.status === HTTP_NOT_FOUND)
    return <LivePageRedirect code={code} />;

  const shared = {
    testID: "link-sign-in",
    backLabel: "Open GAIA",
    onBack: () => router.replace("/"),
  };
  const failure = page.error ?? made.error;
  if (failure)
    return (
      <AuthStatusScreen
        {...shared}
        phase="confirm"
        icon={<Alert01Icon size={24} color={colors.danger} />}
        title="That didn't work"
        message={failure.message}
        confirmLabel="Try again"
        onConfirm={() => (page.data ? mutate(page.data) : void page.refetch())}
      />
    );
  const chatApp = chatAppOf(chat);
  if (made.data === "completed")
    return (
      <AuthStatusScreen
        {...shared}
        phase="done"
        figure={
          <Mascot
            look={mascot}
            size={MASCOT_PT}
            label={mascot.name}
            activity={DONE}
            isAlive
          />
        }
        confirmLabel={chatApp && `Back to ${chatApp.name}`}
        onConfirm={chatApp && (() => void Linking.openURL(chatApp.url))}
        title="You're signed in"
        message="Go back to your chat. GAIA is carrying on."
      />
    );
  if (made.data)
    return (
      <AuthStatusScreen
        {...shared}
        phase="error"
        title="GAIA has moved on"
        message="This step was already over, so your sign-in was not needed."
      />
    );
  if (made.data === null)
    return (
      <AuthStatusScreen
        {...shared}
        phase="confirm"
        icon={<Globe02Icon size={24} color={colors.accent} />}
        title="Not signed in yet"
        message="GAIA is still waiting. Your password stays between you and the site."
        confirmLabel="Open the site again"
        onConfirm={() => page.data && mutate(page.data)}
      />
    );
  return (
    <AuthStatusScreen
      {...shared}
      phase="working"
      title="Opening the site"
      message="Sign in there, and GAIA carries on."
    />
  );
}
