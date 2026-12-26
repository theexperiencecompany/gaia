import type { ReactNode } from "react";
import { Modal, Platform, View } from "react-native";
import { useSafeAreaInsets } from "react-native-safe-area-context";
import { useHold } from "@/lib/holds";
import { InSheet } from "./in-sheet";
import { themedStyles } from "./theme";

interface PageSheetProps {
  isOpen: boolean;
  onClose: () => void;
  testID?: string;
  children: ReactNode;
}

/** The system's page sheet, dragged down to close; Android gives it the whole screen, so it keeps clear of the status bar. */
export function PageSheet({
  isOpen,
  onClose,
  testID,
  children,
}: PageSheetProps) {
  const insets = useSafeAreaInsets();
  const styles = useStyles();
  useHold(isOpen);
  return (
    <Modal
      visible={isOpen}
      animationType="slide"
      presentationStyle="pageSheet"
      onRequestClose={onClose}
    >
      <View
        testID={testID}
        style={[
          styles.sheet,
          Platform.OS === "android" && { paddingTop: insets.top },
        ]}
      >
        <InSheet value={true}>{children}</InSheet>
      </View>
    </Modal>
  );
}

const useStyles = themedStyles((colors) => ({
  sheet: { flex: 1, backgroundColor: colors.bgElevated },
}));
