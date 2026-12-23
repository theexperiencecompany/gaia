import { Image } from "expo-image";
import { Redirect, useRouter } from "expo-router";
import { StatusBar } from "expo-status-bar";
import { useState } from "react";
import { Linking, StyleSheet, Text, View } from "react-native";
import { useSafeAreaInsets } from "react-native-safe-area-context";
import { ScopedTheme } from "uniwind";
import { QrCode01Icon } from "@/components/icons";
import type { LoginProvider } from "@/features/auth/auth-api";
import { signInWithProvider } from "@/features/auth/auth-store";
import { AppleLogo } from "@/features/auth/components/AppleLogo";
import { SignInButton } from "@/features/auth/components/SignInButton";
import { webUrl } from "@/lib/constants";
import { useSessionStore } from "@/lib/session";
import { haptics } from "@/ui/haptics";
import { fonts, themedStyles, useColors } from "@/ui/theme";

function LoginScreen() {
  const colors = useColors();
  const styles = useStyles();
  const router = useRouter();
  const insets = useSafeAreaInsets();
  const status = useSessionStore((state) => state.status);
  const [busy, setBusy] = useState<LoginProvider | null>(null);
  const [error, setError] = useState<string | null>(null);

  if (status === "signedIn") return <Redirect href="/" />;

  const signIn = async (provider: LoginProvider) => {
    setBusy(provider);
    setError(null);
    try {
      const session = await signInWithProvider(provider);
      if (session) {
        haptics.success();
        router.replace("/");
      }
    } catch (cause) {
      haptics.error();
      setError(
        cause instanceof Error
          ? cause.message
          : "Sign-in could not be completed. Please try again.",
      );
    }
    setBusy(null);
  };

  return (
    <View
      testID="login-screen"
      style={[
        styles.root,
        {
          paddingTop: insets.top,
          paddingBottom: Math.max(insets.bottom, 16) + 8,
        },
      ]}
    >
      <Image
        source={require("@/assets/images/login-bands.jpg")}
        style={StyleSheet.absoluteFill}
        contentFit="cover"
      />
      <View style={[StyleSheet.absoluteFill, styles.dim]} />
      <View style={styles.brand}>
        <Image
          source={require("@/assets/icons/gaia-wordmark.png")}
          style={styles.wordmark}
          contentFit="contain"
          accessibilityLabel="GAIA"
          testID="login-wordmark"
        />
        <Text style={styles.subtitle}>
          Your personal assistant, now in your pocket.
        </Text>
      </View>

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
          onPress={() => void signIn("apple")}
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
          onPress={() => void signIn("google")}
        />
        <SignInButton
          testID="login-qr-scan-button"
          label="Scan from your computer"
          icon={<QrCode01Icon size={22} color={colors.text} />}
          disabled={busy !== null}
          onPress={() => router.push("/auth/scan")}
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
    </View>
  );
}

/** The signed-out screen: Apple, Google, or a QR code from a signed-in computer. */
export default function LoginRoute() {
  // Dark in both themes: it sits over a photo.
  return (
    <ScopedTheme theme="dark">
      <StatusBar style="light" />
      <LoginScreen />
    </ScopedTheme>
  );
}

const useStyles = themedStyles((colors) => ({
  root: { flex: 1, backgroundColor: "#000000", paddingHorizontal: 24 },
  dim: { backgroundColor: "rgba(0,0,0,0.35)" },
  brand: { flex: 1, alignItems: "center", justifyContent: "center" },
  wordmark: { width: 240, height: 70 },
  subtitle: {
    marginTop: 14,
    color: "rgba(255,255,255,0.75)",
    fontFamily: fonts.regular,
    fontSize: 17,
    lineHeight: 24,
    textAlign: "center",
  },
  actions: { width: "100%", maxWidth: 400, alignSelf: "center", gap: 12 },
  google: { width: 20, height: 20 },
  error: {
    marginBottom: 4,
    color: colors.danger,
    fontFamily: fonts.medium,
    fontSize: 14,
    lineHeight: 20,
    textAlign: "center",
  },
  legal: {
    marginTop: 8,
    color: "rgba(255,255,255,0.7)",
    fontFamily: fonts.regular,
    fontSize: 13,
    lineHeight: 18,
    textAlign: "center",
  },
  link: { color: "#ffffff", fontFamily: fonts.medium },
}));
