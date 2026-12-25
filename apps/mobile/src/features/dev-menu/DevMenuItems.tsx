import { registerDevMenuItems } from "expo-dev-client";
import { type Href, useRouter } from "expo-router";
import { useEffect } from "react";
import { toast } from "sonner-native";
import { signInAsTestPerson } from "@/features/test-people/people";
import { TEST_ORIGIN } from "@/lib/test-server";

/** GAIA's own buttons in Expo's developer menu, which opens when the phone is shaken. */
export function DevMenuItems() {
  const router = useRouter();

  useEffect(() => {
    if (!__DEV__) return;
    const open = (name: string, href: Href) => ({
      name,
      callback: () => router.push(href),
      shouldCollapse: true,
    });
    const startOnboarding = async () => {
      try {
        await signInAsTestPerson("new", { startOver: true });
        router.dismissTo("/");
      } catch (error) {
        toast.error(
          error instanceof Error ? error.message : "Couldn't start over.",
        );
      }
    };
    const needsTestServer = TEST_ORIGIN
      ? [
          {
            name: "Start onboarding as a new person",
            callback: () => void startOnboarding(),
            shouldCollapse: true,
          },
          open("Switch test person", "/dev/people"),
        ]
      : [];
    registerDevMenuItems([
      ...needsTestServer,
      open("Play the opening", "/dev/first-launch"),
      open("Play the opening, white room", "/dev/first-launch?day=1"),
      open("Chat states", "/dev/chat"),
    ]).catch((error: unknown) =>
      console.warn("[dev-menu] our buttons are missing:", error),
    );
  }, [router]);

  return null;
}
