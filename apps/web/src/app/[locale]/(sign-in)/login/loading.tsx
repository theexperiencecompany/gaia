import { StillCard } from "@/features/auth/components/StillCard";
import { isSelfhostWeb } from "@/lib/selfhost";

/** The card before its buttons. A self-hosted server's page looks different, so there it waits unseen. */
export default function Loading() {
  return isSelfhostWeb() ? null : <StillCard />;
}
