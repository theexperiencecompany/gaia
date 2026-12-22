import { usePathname } from "next/navigation";
import {
  useCurrentUser,
  useCurrentUserIsFresh,
} from "@/features/auth/hooks/useCurrentUser";

const CHAT_PATH = "/c";

/** Whether to introduce the user to their GAIA: once, in the first chat after onboarding. */
export function useMascotIntroduction(): boolean {
  const user = useCurrentUser();
  // A user cached before they saved one must not be introduced again.
  const isFresh = useCurrentUserIsFresh();
  const pathname = usePathname();
  const isInChat =
    pathname === CHAT_PATH || pathname.startsWith(`${CHAT_PATH}/`);
  return Boolean(
    isFresh && isInChat && user?.onboarding.completed && !user.mascot,
  );
}
