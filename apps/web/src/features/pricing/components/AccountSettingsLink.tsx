import { LinkButton } from "@/components/shared/LinkButton";
import { ACCOUNT_PATH } from "@/features/auth/constants";

/** The wall's way to the page where an account is deleted, which it never covers. */
export function AccountSettingsLink() {
  return (
    <LinkButton
      href={ACCOUNT_PATH}
      variant="text"
      size="sm"
      tone="faint"
      hoverTone="body"
      inset="none"
      className="text-xs data-[hover=true]:underline"
    >
      Account settings
    </LinkButton>
  );
}
