import "../../global.css";
import "react-native-gesture-handler";

import {
  AnonymousPro_400Regular,
  AnonymousPro_700Bold,
} from "@expo-google-fonts/anonymous-pro";
import {
  Inter_400Regular,
  Inter_500Medium,
  Inter_600SemiBold,
  Inter_700Bold,
  useFonts,
} from "@expo-google-fonts/inter";
import { QueryClientProvider } from "@tanstack/react-query";
import { DarkTheme, DefaultTheme, Stack, ThemeProvider } from "expo-router";
import { StatusBar } from "expo-status-bar";
import * as SystemUI from "expo-system-ui";
import { HeroUINativeProviderRaw } from "heroui-native/provider-raw";
import { useEffect } from "react";
import { AppState } from "react-native";
import { GestureHandlerRootView } from "react-native-gesture-handler";
import { KeyboardProvider } from "react-native-keyboard-controller";
import { SafeAreaProvider } from "react-native-safe-area-context";
import { Toaster } from "sonner-native";
import { ActionSheetHost } from "@/components/card-kit/show-actions";
import { restoreSession, verifySession } from "@/features/auth/auth-store";
import { settleSignOuts } from "@/features/auth/owed-sign-outs";
import { usePurchaseUpdates } from "@/features/billing/purchases";
import { useSellsPro } from "@/features/billing/usePlanOptions";
import { DevMenuItems } from "@/features/dev-menu/DevMenuItems";
import { markOpened } from "@/features/first-launch/lib/first-open";
import { ROOM_COLOUR } from "@/features/first-launch/lib/layout";
import { NotificationHost } from "@/features/notifications/components/NotificationHost";
import { ServerMark } from "@/features/test-people/ServerMark";
import { SelfUpdate } from "@/features/updates/SelfUpdate";
import { noteTouch } from "@/features/updates/self-updater";
import { queryClient } from "@/lib/query-client";
import { useSessionStore } from "@/lib/session";
import { hideSplash, holdSplash } from "@/lib/splash";
// Applies the saved theme as it loads, before anything draws.
import "@/lib/theme-preference";
import { useColors, useThemeName } from "@/ui/theme";

/** What stands in for any screen that breaks. */
export { CrashScreen as ErrorBoundary } from "@/components/CrashScreen";

holdSplash();

const LOGIN_PATIENCE_MS = 1500;

const HEROUI = { devInfo: { stylingPrinciples: false } };

/** Mounted inside the query client, which decides whether this server sells anything. */
function PurchaseUpdates() {
  usePurchaseUpdates(useSellsPro());
  return null;
}

export default function RootLayout() {
  const theme = useThemeName();
  const colors = useColors();
  const base = theme === "light" ? DefaultTheme : DarkTheme;
  /** Without one, the navigator shows its own background behind screens that fade into each other. */
  const navigatorTheme = {
    ...base,
    colors: { ...base.colors, background: colors.bg },
  };
  const [fontsLoaded] = useFonts({
    Inter_400Regular,
    Inter_500Medium,
    Inter_600SemiBold,
    Inter_700Bold,
    AnonymousPro_400Regular,
    AnonymousPro_700Bold,
  });

  useEffect(() => {
    void restoreSession();
  }, []);

  // A sign-out the server missed is told to it again whenever the app is opened.
  useEffect(() => {
    const settle = () =>
      void settleSignOuts().catch((error: unknown) =>
        console.warn("[auth] could not finish a sign-out:", error),
      );
    settle();
    const subscription = AppState.addEventListener("change", (next) => {
      if (next === "active") settle();
    });
    return () => subscription.remove();
  }, []);

  // The window behind the app, seen while a screen slides or the keyboard moves.
  useEffect(() => {
    SystemUI.setBackgroundColorAsync(colors.bg).catch(() => undefined);
  }, [colors.bg]);

  const status = useSessionStore((state) => state.status);

  // A phone unlinked on the web loses its device token: check on resume and periodically.
  useEffect(() => {
    if (status !== "signedIn") return;
    const subscription = AppState.addEventListener("change", (next) => {
      if (next === "active") void verifySession();
    });
    const timer = setInterval(() => void verifySession(), 15000);
    return () => {
      subscription.remove();
      clearInterval(timer);
    };
  }, [status]);

  useEffect(() => {
    if (!fontsLoaded || status === "loading") return;
    if (status === "signedIn") {
      markOpened();
      hideSplash();
      return;
    }
    // Signed out, the login screen shows itself when it is ready; a link may have opened another.
    const timer = setTimeout(hideSplash, LOGIN_PATIENCE_MS);
    return () => clearTimeout(timer);
  }, [fontsLoaded, status]);

  if (!fontsLoaded) return null;

  return (
    <GestureHandlerRootView
      style={{ flex: 1, backgroundColor: colors.bg }}
      onStartShouldSetResponderCapture={noteTouch}
    >
      {/* Preloading raises a hidden keyboard at launch, which our own listeners would hear. */}
      <KeyboardProvider preload={false}>
        <SafeAreaProvider>
          <QueryClientProvider client={queryClient}>
            <HeroUINativeProviderRaw config={HEROUI}>
              <ThemeProvider value={navigatorTheme}>
                <Stack
                  screenOptions={{
                    headerShown: false,
                    contentStyle: { backgroundColor: colors.bg },
                    animation: "fade",
                    animationDuration: 220,
                  }}
                >
                  <Stack.Screen name="index" />
                  {/* Its room, so nothing pale shows before it is drawn or once it is over. */}
                  <Stack.Screen
                    name="login"
                    options={{ contentStyle: { backgroundColor: ROOM_COLOUR } }}
                  />
                  <Stack.Screen
                    name="onboarding"
                    options={{ gestureEnabled: false }}
                  />
                  <Stack.Screen name="auth/qr" />
                  <Stack.Screen name="auth/scan" />
                  <Stack.Screen name="auth/callback" />
                  <Stack.Screen name="live/[code]" />
                  <Stack.Screen
                    name="settings"
                    options={{ animation: "default" }}
                  />
                  <Stack.Screen
                    name="integrations/index"
                    options={{ animation: "default" }}
                  />
                  <Stack.Screen
                    name="integrations/community"
                    options={{ animation: "default" }}
                  />
                  <Stack.Screen
                    name="wardrobe"
                    options={{ presentation: "fullScreenModal" }}
                  />
                  <Stack.Screen
                    name="image"
                    options={{ presentation: "fullScreenModal" }}
                  />
                  <Stack.Screen
                    name="artifact"
                    options={{ presentation: "modal" }}
                  />
                  <Stack.Screen
                    name="file"
                    options={{ presentation: "modal" }}
                  />
                  <Stack.Screen
                    name="plans"
                    options={{ presentation: "modal" }}
                  />
                </Stack>
              </ThemeProvider>
              <PurchaseUpdates />
              <ServerMark />
              <StatusBar style={theme === "light" ? "dark" : "light"} />
              <NotificationHost />
              <ActionSheetHost />
              <Toaster theme={theme} position="top-center" />
              <SelfUpdate />
              <DevMenuItems />
            </HeroUINativeProviderRaw>
          </QueryClientProvider>
        </SafeAreaProvider>
      </KeyboardProvider>
    </GestureHandlerRootView>
  );
}
