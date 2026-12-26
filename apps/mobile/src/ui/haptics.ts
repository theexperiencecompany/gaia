import * as Haptics from "expo-haptics";

function ignore(): void {
  // Haptics are best-effort; a simulator or muted device must never surface an error.
}

export const haptics = {
  tap: () => {
    Haptics.impactAsync(Haptics.ImpactFeedbackStyle.Light).catch(ignore);
  },
  medium: () => {
    Haptics.impactAsync(Haptics.ImpactFeedbackStyle.Medium).catch(ignore);
  },
  /** Something heavy lands. */
  knock: () => {
    Haptics.impactAsync(Haptics.ImpactFeedbackStyle.Heavy).catch(ignore);
  },
  success: () => {
    Haptics.notificationAsync(Haptics.NotificationFeedbackType.Success).catch(
      ignore,
    );
  },
  error: () => {
    Haptics.notificationAsync(Haptics.NotificationFeedbackType.Error).catch(
      ignore,
    );
  },
  selection: () => {
    Haptics.selectionAsync().catch(ignore);
  },
};
