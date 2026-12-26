import { Redirect } from "expo-router";
import { View } from "react-native";
import { useSafeAreaInsets } from "react-native-safe-area-context";
import { TestPeople } from "@/features/test-people/TestPeople";
import { TEST_ORIGIN } from "@/lib/test-server";
import { useColors } from "@/ui/theme";

/** The test people again, for switching without signing out. */
export default function People() {
  const colors = useColors();
  const { bottom } = useSafeAreaInsets();
  if (!TEST_ORIGIN) return <Redirect href="/" />;
  return (
    <View
      style={{
        flex: 1,
        justifyContent: "center",
        paddingHorizontal: 24,
        paddingBottom: bottom,
        backgroundColor: colors.bg,
      }}
    >
      <TestPeople />
    </View>
  );
}
