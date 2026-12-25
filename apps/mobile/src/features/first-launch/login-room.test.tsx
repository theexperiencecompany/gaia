import { render } from "@testing-library/react";
import type { ReactNode } from "react";
import { expect, it, vi } from "vitest";
import RootLayout from "@/app/_layout";
import { ROOM_COLOUR } from "./lib/layout";

interface ScreenProps {
  name: string;
  options?: { contentStyle?: { backgroundColor?: string } };
}

const screens = vi.hoisted(() => new Map<string, ScreenProps["options"]>());
vi.mock("expo-router", () => {
  const Stack = ({ children }: { children: ReactNode }) => children;
  Stack.Screen = ({ name, options }: ScreenProps) => {
    screens.set(name, options);
    return null;
  };
  return {
    Stack,
    ThemeProvider: ({ children }: { children: ReactNode }) => children,
    DefaultTheme: { colors: {} },
    DarkTheme: { colors: {} },
  };
});
vi.mock("@expo-google-fonts/inter", () => ({
  useFonts: () => [true],
  Inter_400Regular: 1,
  Inter_500Medium: 1,
  Inter_600SemiBold: 1,
  Inter_700Bold: 1,
}));
vi.mock("@expo-google-fonts/anonymous-pro", () => ({
  AnonymousPro_400Regular: 1,
  AnonymousPro_700Bold: 1,
}));
vi.mock("heroui-native/provider-raw", () => ({
  HeroUINativeProviderRaw: ({ children }: { children: ReactNode }) => children,
}));
vi.mock("expo-system-ui", () => ({
  setBackgroundColorAsync: async () => undefined,
}));
vi.mock("expo-splash-screen", () => ({
  preventAutoHideAsync: async () => undefined,
  hideAsync: async () => undefined,
  setOptions: () => undefined,
}));
vi.mock("@/features/dev-menu/DevMenuItems", () => ({
  DevMenuItems: () => null,
}));
vi.mock("@/features/updates/SelfUpdate", () => ({ SelfUpdate: () => null }));
vi.mock("@/features/updates/self-updater", () => ({
  noteTouch: () => false,
}));
vi.mock("@/features/notifications/components/NotificationHost", () => ({
  NotificationHost: () => null,
}));

vi.mock("react-native-keyboard-controller", () => ({
  KeyboardProvider: ({ children }: { children: ReactNode }) => children,
}));
vi.mock("react-native-safe-area-context", () => ({
  SafeAreaProvider: ({ children }: { children: ReactNode }) => children,
}));
vi.mock("react-native-gesture-handler", () => ({
  GestureHandlerRootView: ({ children }: { children: ReactNode }) => children,
}));
vi.mock("sonner-native", () => ({ Toaster: () => null }));
vi.mock("@/features/billing/purchases", () => ({
  usePurchaseUpdates: () => undefined,
}));
vi.mock("@/features/test-people/ServerMark", () => ({
  ServerMark: () => null,
}));
vi.mock("@/components/card-kit/show-actions", () => ({
  ActionSheetHost: () => null,
}));
vi.mock("@/features/auth/auth-store", () => ({
  restoreSession: async () => undefined,
}));

it("the login's own dark blue is behind it, so a light app never shows a white frame around signing in", () => {
  render(<RootLayout />);
  expect(screens.get("login")?.contentStyle?.backgroundColor).toBe(ROOM_COLOUR);
});
