import { APPLE_SUBSCRIPTIONS_URL } from "@shared/constants/billing";
import { LinkButton } from "@/components/shared/LinkButton";

/** Opens the page where Apple lets a buyer change or cancel. */
export function OpenAppleSubscriptions() {
  return (
    <LinkButton
      variant="default-soft"
      size="sm"
      href={APPLE_SUBSCRIPTIONS_URL}
      target="_blank"
      rel="noopener noreferrer"
    >
      Open Apple subscriptions
    </LinkButton>
  );
}
