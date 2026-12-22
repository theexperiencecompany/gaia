import { Image } from "expo-image";
import { Redirect, useRouter } from "expo-router";
import { SymbolView } from "expo-symbols";
import { useState } from "react";
import {
  ActivityIndicator,
  Pressable,
  ScrollView,
  StyleSheet,
  Text,
  View,
} from "react-native";
import { useSafeAreaInsets } from "react-native-safe-area-context";
import { signInWithGoogle } from "@/features/auth/auth-store";
import { useSessionStore } from "@/lib/session";
import { LandingBackground } from "@/ui/background";
import { GlassSurface } from "@/ui/glass";
import { haptics } from "@/ui/haptics";
import { colors, fonts, radii } from "@/ui/theme";

export default function LoginScreen() {
  const router = useRouter();
  const insets = useSafeAreaInsets();
  const status = useSessionStore((state) => state.status);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  if (status === "signedIn") return <Redirect href="/" />;

  const handleGoogle = async () => {
    if (busy) return;
    haptics.tap();
    setBusy(true);
    setError(null);
    try {
      const session = await signInWithGoogle();
      if (session) {
        haptics.success();
        router.replace("/");
      }
    } catch (cause) {
      haptics.error();
      setError(
        cause instanceof Error
          ? cause.message
          : "Google sign-in could not be completed. Please try again.",
      );
    } finally {
      setBusy(false);
    }
  };

  return (
    <View style={styles.root} testID="login-screen">
      <LandingBackground />
      <ScrollView
        contentContainerStyle={[
          styles.scroll,
          {
            paddingTop: insets.top + 24,
            paddingBottom: Math.max(insets.bottom, 16) + 16,
          },
        ]}
        showsVerticalScrollIndicator={false}
        bounces={false}
      >
        <View style={styles.brand}>
          <Image
            source={require("@/assets/icons/gaia-wordmark.png")}
            style={styles.wordmark}
            contentFit="contain"
            accessibilityLabel="GAIA"
            testID="login-wordmark"
          />
          <Text style={styles.subtitle}>Your personal AI assistant</Text>
        </View>

        <View style={styles.actions}>
          <Pressable
            testID="google-sign-in-button"
            accessibilityRole="button"
            accessibilityLabel="Continue with Google"
            disabled={busy}
            onPress={() => void handleGoogle()}
            style={({ pressed }) => [
              styles.googlePressable,
              pressed && styles.pressed,
            ]}
          >
            <GlassSurface
              glassStyle="regular"
              interactive
              style={styles.googleGlass}
              fallbackColor="rgba(20,28,44,0.82)"
            >
              <View style={styles.googleRow}>
                {busy ? (
                  <ActivityIndicator size="small" color={colors.text} />
                ) : (
                  <Image
                    source={require("@/assets/icons/google-logo.png")}
                    style={styles.googleLogo}
                    contentFit="contain"
                  />
                )}
                <Text style={styles.googleLabel}>Continue with Google</Text>
              </View>
            </GlassSurface>
          </Pressable>

          {error ? (
            <Text style={styles.error} testID="login-error">
              {error}
            </Text>
          ) : null}

          <View style={styles.dividerRow}>
            <View style={styles.dividerLine} />
            <Text style={styles.dividerText}>or</Text>
            <View style={styles.dividerLine} />
          </View>

          <Pressable
            testID="login-qr-scan-button"
            accessibilityRole="button"
            onPress={() => {
              haptics.tap();
              router.push("/auth/scan");
            }}
            style={({ pressed }) => [
              styles.qrPressable,
              pressed && styles.pressed,
            ]}
          >
            <GlassSurface glassStyle="regular" style={styles.qrCard}>
              <View style={styles.qrRow}>
                <GlassSurface
                  glassStyle="clear"
                  style={styles.qrIconWrap}
                  fallbackColor="rgba(0,187,255,0.12)"
                >
                  <SymbolView
                    name="qrcode.viewfinder"
                    size={24}
                    tintColor={colors.accent}
                    weight="medium"
                  />
                </GlassSurface>
                <View style={styles.qrCopy}>
                  <Text style={styles.qrTitle} testID="login-qr-title">
                    Sign in from your computer
                  </Text>
                  <Text style={styles.qrBody} testID="login-qr-hint">
                    Tap to scan → Settings → Link mobile
                  </Text>
                </View>
              </View>
            </GlassSurface>
          </Pressable>
        </View>
      </ScrollView>
    </View>
  );
}

const styles = StyleSheet.create({
  root: { flex: 1, backgroundColor: colors.bg },
  scroll: {
    flexGrow: 1,
    paddingHorizontal: 24,
    justifyContent: "space-between",
  },
  brand: {
    alignItems: "center",
    marginTop: 44,
    gap: 12,
  },
  wordmark: { width: 248, height: 72 },
  subtitle: {
    color: "rgba(244,246,251,0.86)",
    fontFamily: fonts.regular,
    fontSize: 15,
    letterSpacing: 0.1,
    textShadowColor: "rgba(0,0,0,0.45)",
    textShadowOffset: { width: 0, height: 1 },
    textShadowRadius: 8,
  },
  actions: {
    width: "100%",
    maxWidth: 380,
    alignSelf: "center",
    gap: 14,
    paddingTop: 24,
    paddingBottom: 8,
  },
  googlePressable: { borderRadius: radii.xl },
  pressed: { opacity: 0.86, transform: [{ scale: 0.99 }] },
  googleGlass: {
    borderRadius: radii.xl,
    overflow: "hidden",
  },
  googleRow: {
    flexDirection: "row",
    alignItems: "center",
    justifyContent: "center",
    gap: 12,
    paddingVertical: 17,
    paddingHorizontal: 22,
  },
  googleLogo: { width: 20, height: 20 },
  googleLabel: {
    color: "#ffffff",
    fontFamily: fonts.semibold,
    fontSize: 16,
    letterSpacing: -0.1,
  },
  error: {
    color: colors.danger,
    fontFamily: fonts.medium,
    fontSize: 13,
    textAlign: "center",
    paddingHorizontal: 8,
    lineHeight: 18,
  },
  dividerRow: {
    flexDirection: "row",
    alignItems: "center",
    gap: 12,
    paddingVertical: 2,
  },
  dividerLine: {
    flex: 1,
    height: 1,
    backgroundColor: "rgba(255,255,255,0.24)",
  },
  dividerText: {
    color: "rgba(244,246,251,0.78)",
    fontFamily: fonts.medium,
    fontSize: 12,
    letterSpacing: 0.4,
    textShadowColor: "rgba(0,0,0,0.4)",
    textShadowOffset: { width: 0, height: 1 },
    textShadowRadius: 6,
  },
  qrPressable: { borderRadius: radii.lg + 2 },
  qrCard: {
    borderRadius: radii.lg + 2,
    padding: 16,
    overflow: "hidden",
  },
  qrRow: { flexDirection: "row", alignItems: "flex-start", gap: 12 },
  qrIconWrap: {
    width: 40,
    height: 40,
    borderRadius: 20,
    alignItems: "center",
    justifyContent: "center",
    overflow: "hidden",
  },
  qrCopy: { flex: 1, gap: 4 },
  qrTitle: {
    color: colors.text,
    fontFamily: fonts.semibold,
    fontSize: 15,
    letterSpacing: -0.1,
  },
  qrBody: {
    color: colors.textSecondary,
    fontFamily: fonts.regular,
    fontSize: 13.5,
    lineHeight: 20,
  },
});
