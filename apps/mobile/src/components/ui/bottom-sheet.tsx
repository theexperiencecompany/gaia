import type React from "react";
import { createContext, useContext } from "react";
import {
  Modal,
  Pressable,
  ScrollView,
  type ScrollViewProps,
  type StyleProp,
  View,
  type ViewStyle,
} from "react-native";

interface BottomSheetContextValue {
  isOpen: boolean;
  onOpenChange: (open: boolean) => void;
}

const BottomSheetContext = createContext<BottomSheetContextValue | null>(null);

function useBottomSheet(): BottomSheetContextValue {
  const ctx = useContext(BottomSheetContext);
  if (!ctx) {
    throw new Error("BottomSheet parts must be used within <BottomSheet>");
  }
  return ctx;
}

function BottomSheetRoot({
  isOpen,
  onOpenChange,
  children,
}: {
  isOpen: boolean;
  onOpenChange: (open: boolean) => void;
  children: React.ReactNode;
}) {
  return (
    <BottomSheetContext.Provider value={{ isOpen, onOpenChange }}>
      {children}
    </BottomSheetContext.Provider>
  );
}

function Portal({ children }: { children: React.ReactNode }) {
  const { isOpen, onOpenChange } = useBottomSheet();
  return (
    <Modal
      visible={isOpen}
      transparent
      animationType="slide"
      statusBarTranslucent
      onRequestClose={() => onOpenChange(false)}
    >
      <View style={{ flex: 1, justifyContent: "flex-end" }}>{children}</View>
    </Modal>
  );
}

function Overlay() {
  const { onOpenChange } = useBottomSheet();
  return (
    <Pressable
      onPress={() => onOpenChange(false)}
      style={{
        ...({
          position: "absolute",
          top: 0,
          left: 0,
          right: 0,
          bottom: 0,
        } as const),
        backgroundColor: "rgba(0,0,0,0.55)",
      }}
    />
  );
}

interface ContentProps {
  children?: React.ReactNode;
  backgroundStyle?: StyleProp<ViewStyle>;
  handleIndicatorStyle?: StyleProp<ViewStyle>;
  style?: StyleProp<ViewStyle>;
  [key: string]: unknown;
}

function Content({
  children,
  backgroundStyle,
  handleIndicatorStyle,
  style,
}: ContentProps) {
  return (
    <View
      style={[
        {
          maxHeight: "86%",
          backgroundColor: "#0e121b",
          borderTopLeftRadius: 24,
          borderTopRightRadius: 24,
          borderWidth: 1,
          borderColor: "rgba(255,255,255,0.10)",
          paddingBottom: 28,
        },
        backgroundStyle,
        style,
      ]}
    >
      <View
        style={[
          {
            alignSelf: "center",
            width: 40,
            height: 4,
            borderRadius: 2,
            backgroundColor: "#3a3a3c",
            marginTop: 10,
            marginBottom: 8,
          },
          handleIndicatorStyle,
        ]}
      />
      {children}
    </View>
  );
}

function BottomSheetScrollView(props: ScrollViewProps) {
  return (
    <ScrollView
      showsVerticalScrollIndicator={false}
      keyboardShouldPersistTaps="handled"
      {...props}
    />
  );
}

const BottomSheet = Object.assign(BottomSheetRoot, {
  Portal,
  Overlay,
  Content,
});

export { BottomSheet, BottomSheetScrollView };
