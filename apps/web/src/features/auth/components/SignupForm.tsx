"use client";

import { Input, Label, TextField } from "@heroui/react";
import { useRouter } from "next/navigation";
import { type FormEvent, useState, useSyncExternalStore } from "react";
import { FormError } from "@/components/shared/FormError";
import { fieldVariants } from "@/components/shared/fieldVariants";
import { GaiaButton } from "@/components/shared/GaiaButton";
import { SecretInput } from "@/components/shared/SecretInput";
import { authApi, getLocalAuthError } from "@/features/auth/api/authApi";
import { RegistrationClosedNotice } from "@/features/auth/components/RegistrationClosedNotice";
import { MIN_PASSWORD_LENGTH } from "@/features/auth/constants";
import { API_ERROR_CODES } from "@/lib/api/errorCodes";
import { getSetupLinkToken } from "@/lib/setupLinkToken";

const INVITE_INVALID_COPY =
  "This invite link was already used or has expired. Ask for a new one.";
const GENERIC_ERROR_COPY = "Could not create your account. Please try again.";
const SETUP_TOKEN_HELP =
  "It's in the setup link gaia up printed (gaia status shows it again), or under SETUP_TOKEN in your hosting platform's variables.";

// The link is read once, before the app starts, so there is no change to watch.
const subscribeToNothing = () => () => undefined;
const unknownOnServer = () => undefined;

/**
 * Local-mode (self-host) signup. The first account administers the instance
 * and continues into the setup wizard; later accounts are members, admitted by
 * an invite link or by open registration, and land in the app.
 */
interface SignupFormProps {
  /**
   * Called after the account is created instead of navigating — the setup
   * wizard embeds this form as its first step and continues in place.
   */
  onCreated?: () => void;
  /** The token from an invite link, sent with the signup. */
  invite?: string;
  /** Where a new account goes next; the first account goes to /setup. */
  redirectTo?: string;
  /** Whether the server asks for its setup token: it has no owner yet. */
  needsSetupToken?: boolean;
}

export function SignupForm({
  onCreated,
  invite,
  redirectTo = "/setup",
  needsSetupToken = false,
}: Readonly<SignupFormProps>) {
  const router = useRouter();
  const [name, setName] = useState("");
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const linkToken = useSyncExternalStore(
    subscribeToNothing,
    getSetupLinkToken,
    unknownOnServer,
  );
  const [typedToken, setTypedToken] = useState("");
  const [isLinkTokenRefused, setIsLinkTokenRefused] = useState(false);
  const asksForToken =
    needsSetupToken && (linkToken === null || isLinkTokenRefused);
  const setupToken = asksForToken ? typedToken.trim() : linkToken;
  const [isSubmitting, setIsSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [isRegistrationClosed, setIsRegistrationClosed] = useState(false);

  async function onSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (isSubmitting) return;
    if (password.length < MIN_PASSWORD_LENGTH) {
      setError(`Password must be at least ${MIN_PASSWORD_LENGTH} characters.`);
      return;
    }

    setIsSubmitting(true);
    setError(null);
    try {
      await authApi.localSignup({
        name,
        email: email.trim(),
        password,
        invite,
        setup_token: needsSetupToken ? setupToken : undefined,
      });
      if (onCreated) {
        onCreated();
        return;
      }
      router.push(redirectTo);
    } catch (err) {
      const authError = getLocalAuthError(err);
      if (authError.errorCode === API_ERROR_CODES.REGISTRATION_CLOSED) {
        setIsRegistrationClosed(true);
      } else if (authError.errorCode === API_ERROR_CODES.INVITE_INVALID) {
        setError(INVITE_INVALID_COPY);
      } else {
        if (authError.errorCode === API_ERROR_CODES.SETUP_TOKEN_INVALID) {
          setIsLinkTokenRefused(true);
        }
        setError(authError.message ?? GENERIC_ERROR_COPY);
      }
      setIsSubmitting(false);
    }
  }

  if (isRegistrationClosed) {
    return <RegistrationClosedNotice />;
  }

  return (
    <form onSubmit={onSubmit} className="flex flex-col gap-4">
      <TextField
        className={fieldVariants({ labelPlacement: "inside" })}
        value={name}
        onChange={setName}
        isDisabled={isSubmitting}
      >
        <Label>Name</Label>
        <Input placeholder="Optional" autoComplete="name" />
      </TextField>
      <TextField
        className={fieldVariants({ labelPlacement: "inside" })}
        value={email}
        onChange={setEmail}
        isRequired
        isDisabled={isSubmitting}
      >
        <Label>Email</Label>
        <Input
          type="email"
          placeholder="you@example.com"
          autoComplete="email"
        />
      </TextField>
      <SecretInput
        subject="password"
        label="Password"
        value={password}
        onValueChange={setPassword}
        autoComplete="new-password"
        description={`At least ${MIN_PASSWORD_LENGTH} characters`}
        isRequired
        isDisabled={isSubmitting}
      />
      {asksForToken && (
        <SecretInput
          subject="setup token"
          label="Setup token"
          value={typedToken}
          onValueChange={setTypedToken}
          autoComplete="off"
          description={SETUP_TOKEN_HELP}
          isRequired
          isDisabled={isSubmitting}
        />
      )}

      {error && <FormError>{error}</FormError>}

      <GaiaButton
        type="submit"
        variant="primary"
        isPending={isSubmitting}
        className="w-full"
      >
        Create account
      </GaiaButton>
    </form>
  );
}
