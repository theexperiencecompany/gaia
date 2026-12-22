import { ChevronLeft } from "@gaia/shared/cards/brand-icons";
import { CameraView, useCameraPermissions } from "expo-camera";
import * as ExpoLinking from "expo-linking";
import { useRouter } from "expo-router";
import { useCallback, useRef, useState } from "react";
import {
  ActivityIndicator,
  Linking,
  Pressable,
  StyleSheet,
  Text,
  View,
} from "react-native";
import { useSafeAreaInsets } from "react-native-safe-area-context";
import { completeQrLogin } from "@/features/auth/auth-store";
import { ApiError } from "@/lib/api";
import { CLOUD_API_ORIGIN } from "@/lib/constants";
import { GlassIconButton } from "@/ui/GlassIconButton";
import { GlassSurface } from "@/ui/glass";
import { haptics } from "@/ui/haptics";
import { colors, fonts, radii } from "@/ui/theme";

type Phase = "scanning" | "working" | "error";

/** Reads `code` and `api` from a connect-phone URL or `gaiamobile://auth/qr` link. */
export function parseQrPayload(
  data: string,
): { code: string; api?: string } | null {
  const parsed = ExpoLinking.parse(data.trim());
  const rawCode = parsed.queryParams?.code;
  const rawApi = parsed.queryParams?.api;
  const code = typeof rawCode === "string" ? rawCode.trim() : "";
  if (!code) return null;
  const api =
    typeof rawApi === "string" && rawApi.trim() ? rawApi.trim() : undefined;
  return { code, api };
}

/** In-app scanner for the QR shown on Settings → Link mobile. */
export default function ScanQrScreen() {
  const router = useRouter();
  const insets = useSafeAreaInsets();
  const [permission, requestPermission] = useCameraPermissions();
  const [phase, setPhase] = useState<Phase>("scanning");
  const [message, setMessage] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const busyRef = useRef(false);

  const handleScanned = useCallback(
    ({ data }: { data: string }) => {
      if (busyRef.current) return;
      const payload = parseQrPayload(data);
      if (!payload) return;
      busyRef.current = true;
      setPhase("working");
      setMessage(null);
      setNotice(null);
      haptics.tap();
      void completeQrLogin(payload.api ?? CLOUD_API_ORIGIN, payload.code)
        .then(() => {
          haptics.success();
          router.replace("/");
        })
        .catch((cause: unknown) => {
          busyRef.current = false;
          haptics.error();
          // Expired code: the web QR refreshes itself, so keep the camera live for the new code.
          if (cause instanceof ApiError && cause.status === 410) {
            setPhase("scanning");
            setNotice("That code expired. Scan the new one.");
            return;
          }
          setPhase("error");
          setMessage(
            cause instanceof Error
              ? cause.message
              : "This QR code could not be used. Scan a fresh one.",
          );
        });
    },
    [router],
  );

  const scanning = phase === "scanning";
  const granted = permission?.granted === true;

  const handleAllow = () => {
    if (permission?.canAskAgain === false) {
      void Linking.openSettings();
      return;
    }
    void requestPermission();
  };

  return (
    <View style={styles.root} testID="qr-scanner-screen">
      <View style={[styles.header, { paddingTop: insets.top + 8 }]}>
        <GlassIconButton
          icon={ChevronLeft}
          accessibilityLabel="Back"
          testID="qr-scanner-back"
          onPress={() => router.back()}
        />
      </View>

      <View style={styles.content}>
        <Text style={styles.title}>Scan to sign in</Text>
        <Text style={styles.subtitle}>
          On your computer, open GAIA and go to{" "}
          <Text style={styles.strong}>Settings</Text>, then{" "}
          <Text style={styles.strong}>Link mobile</Text>.
        </Text>

        <View style={styles.frame}>
          {granted ? (
            <CameraView
              style={StyleSheet.absoluteFill}
              facing="back"
              barcodeScannerSettings={{ barcodeTypes: ["qr"] }}
              onBarcodeScanned={scanning ? handleScanned : undefined}
            />
          ) : (
            <View style={styles.permission}>
              {permission === null ? (
                <ActivityIndicator color={colors.accent} />
              ) : (
                <>
                  <Text style={styles.permissionTitle}>
                    Camera access needed
                  </Text>
                  <Pressable
                    testID="qr-scanner-allow"
                    accessibilityRole="button"
                    onPress={handleAllow}
                    style={({ pressed }) => [
                      styles.button,
                      pressed && styles.pressed,
                    ]}
                  >
                    <Text style={styles.buttonLabel}>
                      {permission.canAskAgain === false
                        ? "Open Settings"
                        : "Allow camera"}
                    </Text>
                  </Pressable>
                </>
              )}
            </View>
          )}
        </View>

        {notice && scanning ? (
          <Text style={styles.notice} testID="qr-scanner-notice">
            {notice}
          </Text>
        ) : null}

        {phase === "working" ? (
          <View style={styles.statusRow}>
            <ActivityIndicator size="small" color={colors.accent} />
            <Text style={styles.statusText}>Signing you in…</Text>
          </View>
        ) : null}

        {phase === "error" && message ? (
          <GlassSurface glassStyle="regular" style={styles.errorCard}>
            <Text style={styles.errorText} testID="qr-scanner-error">
              {message}
            </Text>
            <Pressable
              testID="qr-scanner-retry"
              accessibilityRole="button"
              onPress={() => {
                busyRef.current = false;
                setPhase("scanning");
                setMessage(null);
              }}
              style={({ pressed }) => [
                styles.button,
                pressed && styles.pressed,
              ]}
            >
              <Text style={styles.buttonLabel}>Scan again</Text>
            </Pressable>
          </GlassSurface>
        ) : null}
      </View>
    </View>
  );
}

const styles = StyleSheet.create({
  root: { flex: 1, backgroundColor: colors.bg },
  header: {
    paddingHorizontal: 16,
    paddingBottom: 4,
    flexDirection: "row",
  },
  content: {
    flex: 1,
    alignItems: "center",
    paddingHorizontal: 24,
    paddingTop: 12,
    gap: 10,
  },
  title: {
    color: colors.text,
    fontFamily: fonts.semibold,
    fontSize: 28,
    letterSpacing: -0.6,
  },
  subtitle: {
    maxWidth: 300,
    color: colors.textSecondary,
    fontFamily: fonts.regular,
    fontSize: 16,
    lineHeight: 23,
    textAlign: "center",
  },
  strong: { color: colors.text, fontFamily: fonts.semibold },
  frame: {
    width: "100%",
    maxWidth: 340,
    aspectRatio: 1,
    borderRadius: 32,
    borderCurve: "continuous",
    overflow: "hidden",
    backgroundColor: "#000000",
    marginTop: 24,
    alignItems: "center",
    justifyContent: "center",
  },
  permission: {
    alignItems: "center",
    justifyContent: "center",
    gap: 12,
    padding: 24,
  },
  permissionTitle: {
    color: colors.text,
    fontFamily: fonts.semibold,
    fontSize: 15,
    textAlign: "center",
  },
  button: {
    paddingHorizontal: 18,
    paddingVertical: 11,
    borderRadius: radii.pill,
    backgroundColor: "rgba(255,255,255,0.10)",
  },
  pressed: { opacity: 0.82 },
  buttonLabel: {
    color: colors.text,
    fontFamily: fonts.semibold,
    fontSize: 14,
  },
  statusRow: {
    flexDirection: "row",
    alignItems: "center",
    gap: 8,
    marginTop: 6,
  },
  statusText: {
    color: colors.textSecondary,
    fontFamily: fonts.medium,
    fontSize: 14,
  },
  notice: {
    marginTop: 4,
    color: "rgba(255,214,102,0.95)",
    fontFamily: fonts.medium,
    fontSize: 14,
    textAlign: "center",
  },
  errorCard: {
    marginTop: 6,
    borderRadius: radii.lg,
    padding: 16,
    alignItems: "center",
    gap: 10,
    maxWidth: 320,
    overflow: "hidden",
  },
  errorText: {
    color: colors.text,
    fontFamily: fonts.medium,
    fontSize: 14,
    lineHeight: 20,
    textAlign: "center",
  },
});
