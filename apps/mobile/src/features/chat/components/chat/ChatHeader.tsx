import { Text } from "react-native";
import { PencilEdit02Icon, SidebarLeft01Icon } from "@/components/icons";
import { FloatingHeader } from "@/ui/FloatingHeader";
import { GlassIconButton } from "@/ui/GlassIconButton";
import { fonts, themedStyles } from "@/ui/theme";

interface ChatHeaderProps {
  title: string | null;
  onOpenSidebar: () => void;
  onNewChat: () => void;
}

/** The two round buttons over the thread, and the chat's name between them. */
export function ChatHeader({
  title,
  onOpenSidebar,
  onNewChat,
}: ChatHeaderProps) {
  const styles = useStyles();
  return (
    <FloatingHeader>
      <GlassIconButton
        icon={SidebarLeft01Icon}
        accessibilityLabel="Open chats"
        testID="chat-menu-button"
        onPress={onOpenSidebar}
      />
      <Text testID="chat-title" style={styles.title} numberOfLines={1}>
        {title}
      </Text>
      <GlassIconButton
        icon={PencilEdit02Icon}
        accessibilityLabel="New chat"
        testID="chat-new-button"
        onPress={onNewChat}
      />
    </FloatingHeader>
  );
}

const useStyles = themedStyles((colors) => ({
  title: {
    flex: 1,
    textAlign: "center",
    color: colors.text,
    fontFamily: fonts.semibold,
    fontSize: 16,
  },
}));
