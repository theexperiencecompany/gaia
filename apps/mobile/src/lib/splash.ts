import * as SplashScreen from "expo-splash-screen";

const DISSOLVE_MS = 350;

const ignore = () => undefined;

export const holdSplash = (): void => {
  SplashScreen.preventAutoHideAsync().catch(ignore);
};

/** Show the app: dissolving into it, or at once when what is under the splash is its own blue. */
export function hideSplash(isAtOnce = false): void {
  SplashScreen.setOptions({ fade: !isAtOnce, duration: DISSOLVE_MS });
  SplashScreen.hideAsync().catch(ignore);
}
