import { BOT_AUTH_COMMAND, E164_PHONE_PATTERN } from "@gaia/shared/settings";
import * as Clipboard from "expo-clipboard";
import { useState } from "react";
import { Linking } from "react-native";
import { toast } from "sonner-native";
import { Button } from "@/components/card-kit/button";
import { Text } from "@/components/card-kit/elements";
import { Field } from "@/components/card-kit/field";
import { Sheet } from "@/components/card-kit/sheet";

interface PhoneLinkSheetProps {
  platformName: string;
  isOpen: boolean;
  /** Whether a number must be registered before GAIA hands one back. */
  needsPhone: boolean;
  isSubmitting: boolean;
  target: { contactNumber: string; actionLink?: string } | null;
  onSubmit: (phone: string) => void;
  onClose: () => void;
}

export function PhoneLinkSheet({
  platformName,
  isOpen,
  needsPhone,
  isSubmitting,
  target,
  onSubmit,
  onClose,
}: PhoneLinkSheetProps) {
  const [phone, setPhone] = useState("");
  const number = phone.replace(/[\s()-]/g, "");
  const copy = (value: string) =>
    void Clipboard.setStringAsync(value).then(() => toast.success("Copied"));

  return (
    <Sheet title={platformName} isOpen={isOpen} onClose={onClose}>
      {target ? (
        <>
          <Text className="text-ink-muted">
            Send {BOT_AUTH_COMMAND} to {target.contactNumber}
            {needsPhone ? " from the phone you just registered." : "."}
          </Text>
          <Button
            variant="secondary"
            onPress={() => copy(target.contactNumber)}
          >
            <Text>Copy number</Text>
          </Button>
          <Button variant="secondary" onPress={() => copy(BOT_AUTH_COMMAND)}>
            <Text>Copy message</Text>
          </Button>
          {target.actionLink ? (
            <Button
              onPress={() => void Linking.openURL(target.actionLink ?? "")}
            >
              <Text>Open {platformName}</Text>
            </Button>
          ) : null}
        </>
      ) : needsPhone ? (
        <>
          <Text className="text-ink-muted">
            {platformName} delivers to registered numbers only, so GAIA needs
            the number you text from.
          </Text>
          <Field
            label="Phone number with country code"
            value={phone}
            onChange={setPhone}
            placeholder="+15551234567"
          />
          <Button
            isDisabled={!E164_PHONE_PATTERN.test(number)}
            isPending={isSubmitting}
            onPress={() => onSubmit(number)}
          >
            <Text>Continue</Text>
          </Button>
        </>
      ) : null}
    </Sheet>
  );
}
