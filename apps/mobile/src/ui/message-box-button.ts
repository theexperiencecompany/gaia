import { themedStyles } from "./theme";

const SIZE = 36;

/** Every round button in the message box looks like this. */
export const useMessageBoxButton = themedStyles((colors) => ({
  round: {
    width: SIZE,
    height: SIZE,
    borderRadius: SIZE / 2,
    alignItems: "center",
    justifyContent: "center",
    backgroundColor: colors.surfaceStrong,
  },
  pressed: { opacity: 0.8, transform: [{ scale: 0.95 }] },
}));
