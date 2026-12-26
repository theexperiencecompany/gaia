import { useMutation } from "@tanstack/react-query";
import { useRouter } from "expo-router";
import { ActivityIndicator, Pressable, Text, View } from "react-native";
import { toast } from "sonner-native";
import { haptics } from "@/ui/haptics";
import { fonts, themedStyles, useColors } from "@/ui/theme";
import { signInAsTestPerson, TEST_PEOPLE, type TestPersonId } from "./people";

interface Choice {
  id: TestPersonId;
  startOver: boolean;
}

/** GAIA Dev's list of made-up people: a tap signs in as one, "Start over" makes them new first. */
export function TestPeople() {
  const colors = useColors();
  const styles = useStyles();
  const router = useRouter();
  const signIn = useMutation({
    mutationFn: ({ id, startOver }: Choice) =>
      signInAsTestPerson(id, { startOver }),
    onSuccess: () => {
      haptics.success();
      router.dismissTo("/");
    },
    onError: (error) => {
      haptics.error();
      toast.error(error.message);
    },
  });
  const choose = (choice: Choice) => () => {
    haptics.tap();
    signIn.mutate(choice);
  };

  return (
    <View testID="test-people" style={styles.list}>
      <Text style={styles.heading}>Test people</Text>
      <Text style={styles.about}>
        On the test server. No password, no real money.
      </Text>
      {TEST_PEOPLE.map(({ id, label, detail }) => (
        <View key={id} style={styles.row}>
          <Pressable
            testID={`test-person-${id}`}
            accessibilityRole="button"
            disabled={signIn.isPending}
            onPress={choose({ id, startOver: false })}
            style={({ pressed }) => [styles.person, pressed && styles.pressed]}
          >
            <Text style={styles.label}>{label}</Text>
            <Text style={styles.detail}>{detail}</Text>
          </Pressable>
          {signIn.isPending && signIn.variables.id === id ? (
            <ActivityIndicator color={colors.text} style={styles.again} />
          ) : (
            <Pressable
              testID={`start-over-${id}`}
              accessibilityRole="button"
              accessibilityLabel={`Start over as ${label}`}
              disabled={signIn.isPending}
              onPress={choose({ id, startOver: true })}
              style={({ pressed }) => [styles.again, pressed && styles.pressed]}
            >
              <Text style={styles.againLabel}>Start over</Text>
            </Pressable>
          )}
        </View>
      ))}
    </View>
  );
}

const useStyles = themedStyles((colors) => ({
  list: {
    borderRadius: 16,
    borderCurve: "continuous",
    paddingVertical: 10,
    backgroundColor: colors.card,
  },
  heading: {
    paddingHorizontal: 16,
    color: colors.text,
    fontFamily: fonts.semibold,
    fontSize: 15,
  },
  about: {
    paddingHorizontal: 16,
    paddingBottom: 6,
    color: colors.textSecondary,
    fontFamily: fonts.regular,
    fontSize: 13,
  },
  row: { flexDirection: "row", alignItems: "center" },
  person: { flex: 1, paddingLeft: 16, paddingVertical: 7 },
  label: { color: colors.text, fontFamily: fonts.medium, fontSize: 16 },
  detail: {
    color: colors.textSecondary,
    fontFamily: fonts.regular,
    fontSize: 13,
  },
  again: { minHeight: 44, justifyContent: "center", paddingHorizontal: 16 },
  againLabel: {
    color: colors.accentText,
    fontFamily: fonts.medium,
    fontSize: 14,
  },
  pressed: { opacity: 0.6 },
}));
