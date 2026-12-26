import type { ReactNode } from "react";
import { ActivityIndicator, Pressable, Text, View } from "react-native";
import { RaisedButton } from "@/components/card-kit/raised-button";
import { Alert01Icon, Tick02Icon } from "@/components/icons";
import { GlassSurface } from "@/ui/glass";
import { fonts, radii, themedStyles, useColors } from "@/ui/theme";

interface AuthStatusScreenProps {
  testID: string;
  phase: "confirm" | "working" | "done" | "error";
  /** Stands for the way of signing in while the card asks. */
  icon?: ReactNode;
  /** Stands in the icon's whole place, larger than one. */
  figure?: ReactNode;
  title: string;
  message: string;
  onBack: () => void;
  /** What the way out says; by default it leads to the sign-in screen. */
  backLabel?: string;
  /** What the button does while the card asks, or once it is done. */
  onConfirm?: () => void;
  confirmLabel?: string;
}

/** Shared card for the QR / OAuth deep-link landing routes: asks, signs in, or says what went wrong. */
export function AuthStatusScreen({
  testID,
  phase,
  icon,
  figure,
  title,
  message,
  onBack,
  backLabel,
  onConfirm,
  confirmLabel = "Sign in",
}: AuthStatusScreenProps) {
  const colors = useColors();
  const styles = useStyles();
  return (
    <View style={styles.root} testID={testID}>
      <GlassSurface glassStyle="regular" style={styles.card}>
        {figure ?? (
          <View style={styles.iconWrap}>
            {phase === "working" && (
              <ActivityIndicator size="small" color={colors.accent} />
            )}
            {phase === "error" && (
              <Alert01Icon size={24} color={colors.danger} />
            )}
            {phase === "done" && (
              <Tick02Icon size={24} color={colors.success} />
            )}
            {phase === "confirm" && icon}
          </View>
        )}
        <Text style={styles.title}>{title}</Text>
        <Text style={styles.message} testID={`${testID}-message`}>
          {message}
        </Text>
        {onConfirm && (phase === "confirm" || phase === "done") && (
          <View style={styles.confirm}>
            <RaisedButton
              testID={`${testID}-confirm`}
              label={confirmLabel}
              onPress={onConfirm}
            />
          </View>
        )}
        {phase !== "working" && (
          <Pressable
            testID={`${testID}-back`}
            accessibilityRole="button"
            onPress={onBack}
            style={({ pressed }) => [
              styles.button,
              pressed && { opacity: 0.8 },
            ]}
          >
            <Text style={styles.buttonLabel}>
              {backLabel ??
                (phase === "confirm" ? "Not now" : "Back to sign in")}
            </Text>
          </Pressable>
        )}
      </GlassSurface>
    </View>
  );
}

const useStyles = themedStyles((colors) => ({
  root: {
    flex: 1,
    backgroundColor: colors.bg,
    alignItems: "center",
    justifyContent: "center",
    padding: 24,
  },
  card: {
    width: "100%",
    maxWidth: 360,
    borderRadius: radii.xl,
    padding: 24,
    alignItems: "center",
    gap: 10,
    overflow: "hidden",
  },
  iconWrap: {
    width: 48,
    height: 48,
    borderRadius: 24,
    alignItems: "center",
    justifyContent: "center",
    backgroundColor: colors.surface,
    marginBottom: 4,
  },
  title: {
    color: colors.text,
    fontFamily: fonts.semibold,
    fontSize: 19,
    textAlign: "center",
  },
  message: {
    color: colors.textSecondary,
    fontFamily: fonts.regular,
    fontSize: 14,
    lineHeight: 20,
    textAlign: "center",
  },
  confirm: { alignSelf: "stretch", marginTop: 8 },
  button: {
    marginTop: 8,
    paddingHorizontal: 18,
    paddingVertical: 11,
    borderRadius: radii.pill,
    backgroundColor: colors.surfaceStrong,
  },
  buttonLabel: {
    color: colors.text,
    fontFamily: fonts.semibold,
    fontSize: 14,
  },
}));
