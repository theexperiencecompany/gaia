import type { ReactNode } from "react";
import { Modal, ScrollView, View } from "react-native";
import { SafeAreaView } from "@/components/safe-area-view";
import { Button } from "./button";
import { Box, Text } from "./elements";

interface SheetProps {
  title: ReactNode;
  isOpen: boolean;
  onClose: () => void;
  /** The system sheet's leading and trailing controls. */
  leading?: ReactNode;
  trailing?: ReactNode;
  /** Actions held below the scrolling content. */
  footer?: ReactNode;
  children: ReactNode;
}

/** The system's own page sheet, dragged down to close. */
export function Sheet({
  title,
  isOpen,
  onClose,
  leading,
  trailing,
  footer,
  children,
}: SheetProps) {
  return (
    <Modal
      visible={isOpen}
      animationType="slide"
      presentationStyle="pageSheet"
      onRequestClose={onClose}
    >
      <SafeAreaView edges={["bottom"]} className="flex-1 bg-zinc-900">
        <View className="flex-row items-center justify-between gap-2 px-4 py-3">
          <View className="flex-1 items-start">{leading}</View>
          <Box className="flex shrink items-center gap-2 text-base font-semibold text-zinc-100">
            {title}
          </Box>
          <View className="flex-1 items-end">
            {trailing ?? (
              <Button variant="ghost" inset="none" onPress={onClose}>
                <Text>Done</Text>
              </Button>
            )}
          </View>
        </View>
        <ScrollView
          automaticallyAdjustKeyboardInsets
          keyboardShouldPersistTaps="handled"
          contentContainerStyle={{ padding: 16, gap: 12 }}
        >
          {children}
        </ScrollView>
        {footer && <Box className="flex flex-col gap-3 p-4">{footer}</Box>}
      </SafeAreaView>
    </Modal>
  );
}

interface FormSheetProps {
  title: string;
  isOpen: boolean;
  onClose: () => void;
  onSave: () => void;
  saveLabel: string;
  children: ReactNode;
}

export function FormSheet({
  onSave,
  saveLabel,
  children,
  ...sheet
}: FormSheetProps) {
  return (
    <Sheet
      {...sheet}
      leading={
        <Button variant="ghost" inset="none" onPress={sheet.onClose}>
          <Text>Cancel</Text>
        </Button>
      }
      trailing={
        <Button variant="ghost" inset="none" tone="accent" onPress={onSave}>
          {saveLabel}
        </Button>
      }
    >
      {children}
    </Sheet>
  );
}
