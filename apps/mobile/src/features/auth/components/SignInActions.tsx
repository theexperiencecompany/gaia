import { Image } from "expo-image";
import { useState } from "react";
import { Linking, StyleSheet, Text, View } from "react-native";
import { QrCode01Icon } from "@/components/icons";
import type { LoginProvider } from "@/features/auth/auth-api";
import { AppleLogo } from "@/features/auth/components/AppleLogo";
import { SignInButton } from "@/features/auth/components/SignInButton";
import { webUrl } from "@/lib/constants";
import { haptics } from "@/ui/haptics";
import { colors, fonts } from "@/ui/theme";

interface SignInActionsProps {
  /** Done once they are in or have changed their mind. */
  signIn: (provider: LoginProvider) => Promise<void>;
  onScan: () => void;
  onBusy: (isBusy: boolean) => void;
}

/** The ways in: Apple, Google, or a QR code from a signed-in computer. */
export function SignInActions({ signIn, onScan, onBusy }: SignInActionsProps) {
  const [busy, setBusy] = useState<LoginProvider | null>(null);
  const [error, setError] = useState<string | null>(null);

  const choose = async (provider: LoginProvider) => {
    setBusy(provider);
    onBusy(true);
    setError(null);
    try {
      await signIn(provider);
    } catch (cause) {
      haptics.error();
      setError(
        cause instanceof Error
          ? cause.message
          : "Sign-in could not be completed. Please try again.",
      );
    }
    setBusy(null);
    onBusy(false);
  };

  return (
    <View style={styles.actions}>
      {error ? (
        <Text style={styles.error} testID="login-error">
          {error}
        </Text>
      ) : null}
      <SignInButton
        testID="apple-sign-in-button"
        label="Continue with Apple"
        tone="light"
        icon={<AppleLogo size={20} color="#000000" />}
        busy={busy === "apple"}
        disabled={busy !== null}
        onPress={() => void choose("apple")}
      />
      <SignInButton
        testID="google-sign-in-button"
        label="Continue with Google"
        icon={
          <Image
            source={require("@/assets/icons/google-logo.png")}
            style={styles.google}
            contentFit="contain"
          />
        }
        busy={busy === "google"}
        disabled={busy !== null}
        onPress={() => void choose("google")}
      />
      <SignInButton
        testID="login-qr-scan-button"
        label="Scan from your computer"
        icon={<QrCode01Icon size={22} color={colors.text} />}
        disabled={busy !== null}
        onPress={onScan}
      />
      <Text style={styles.legal}>
        By continuing, you agree to our{" "}
        <Text
          accessibilityRole="link"
          style={styles.link}
          onPress={() => void Linking.openURL(webUrl("/terms"))}
        >
          Terms
        </Text>{" "}
        and{" "}
        <Text
          accessibilityRole="link"
          style={styles.link}
          onPress={() => void Linking.openURL(webUrl("/privacy"))}
        >
          Privacy Policy
        </Text>
        .
      </Text>
    </View>
  );
}

/** GAIA's own dark blue: the glass is brightest here, and white cannot be read on it. */
const ON_BRIGHT_GLASS = "#071a35";

const styles = StyleSheet.create({
  actions: { width: "100%", gap: 12 },
  google: { width: 20, height: 20 },
  error: {
    marginBottom: 4,
    // Red cannot be read on the window's blue.
    color: "#ffffff",
    fontFamily: fonts.medium,
    fontSize: 14,
    lineHeight: 20,
    textAlign: "center",
  },
  legal: {
    marginTop: 8,
    color: ON_BRIGHT_GLASS,
    fontFamily: fonts.regular,
    fontSize: 13,
    lineHeight: 18,
    textAlign: "center",
  },
  link: { fontFamily: fonts.semibold },
});
