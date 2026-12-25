"use client";

import {
  normalizePairingCode,
  PAIRING_CODE_GROUP_LENGTH,
  PAIRING_CODE_LENGTH,
  PAIRING_CODE_PATTERN,
} from "@shared/cards/pairing-code";
import {
  InputOTP,
  InputOTPGroup,
  InputOTPSeparator,
  InputOTPSlot,
} from "@/components/ui/input-otp";

interface PairingCodeInputProps {
  /** The code without its separator, e.g. "ABCD2345". */
  value: string;
  onChange: (value: string) => void;
  onComplete: (value: string) => void;
  isDisabled: boolean;
}

const SLOT_INDEXES = Array.from(
  { length: PAIRING_CODE_LENGTH },
  (_, index) => index,
);
const FIRST_GROUP = SLOT_INDEXES.slice(0, PAIRING_CODE_GROUP_LENGTH);
const SECOND_GROUP = SLOT_INDEXES.slice(PAIRING_CODE_GROUP_LENGTH);

export function PairingCodeInput({
  value,
  onChange,
  onComplete,
  isDisabled,
}: Readonly<PairingCodeInputProps>) {
  return (
    <InputOTP
      id="pairing-code"
      maxLength={PAIRING_CODE_LENGTH}
      pattern={PAIRING_CODE_PATTERN}
      value={value}
      onChange={(next) => onChange(next.toUpperCase())}
      onComplete={onComplete}
      // A code copied from chat carries the "-" separator (and can be
      // lowercase); without this transformer the paste is rejected wholesale by
      // the pattern regexp and nothing lands in the slots.
      pasteTransformer={normalizePairingCode}
      disabled={isDisabled}
      autoFocus
      // Not an SMS code — it is read off a terminal, and Chrome otherwise
      // refills the field with a previously submitted code on a fresh load.
      autoComplete="off"
      containerClassName="gap-1.5"
      aria-label="Pairing code"
    >
      <InputOTPGroup className="gap-1.5">
        {FIRST_GROUP.map((slot) => (
          <InputOTPSlot key={slot} index={slot} />
        ))}
      </InputOTPGroup>
      <InputOTPSeparator />
      <InputOTPGroup className="gap-1.5">
        {SECOND_GROUP.map((slot) => (
          <InputOTPSlot key={slot} index={slot} />
        ))}
      </InputOTPGroup>
    </InputOTP>
  );
}
