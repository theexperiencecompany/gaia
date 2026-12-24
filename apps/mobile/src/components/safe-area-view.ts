import { SafeAreaView as NativeSafeAreaView } from "react-native-safe-area-context";
import { withUniwind } from "uniwind";

/** The safe-area view, taking classes: on its own it ignores className. */
export const SafeAreaView = withUniwind(NativeSafeAreaView);
