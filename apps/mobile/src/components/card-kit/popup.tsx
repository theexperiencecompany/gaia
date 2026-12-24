import { type ReactNode, useState } from "react";
import { Modal, Pressable } from "react-native";
import { useHold } from "@/lib/holds";
import { Button } from "./button";
import { Box } from "./elements";

interface PopupProps {
  label: ReactNode;
  children: ReactNode;
}

/** Web floats the list over the pill; the phone raises it in a sheet. */
export function Popup({ label, children }: PopupProps) {
  const [isOpen, setIsOpen] = useState(false);
  const close = () => setIsOpen(false);
  useHold(isOpen);
  return (
    <>
      <Button
        shape="pill"
        variant="default-soft"
        size="sm"
        onPress={() => setIsOpen(true)}
      >
        {label}
      </Button>
      <Modal
        visible={isOpen}
        transparent
        animationType="fade"
        onRequestClose={close}
      >
        <Pressable
          accessibilityLabel="Close"
          className="flex-1 justify-end bg-black/60 p-4 pb-10"
          onPress={close}
        >
          <Box>{children}</Box>
        </Pressable>
      </Modal>
    </>
  );
}
