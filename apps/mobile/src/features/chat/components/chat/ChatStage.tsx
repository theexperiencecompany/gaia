import type { Mascot } from "@gaia/shared/api/generated";
import type { MascotActivity } from "@gaia/shared/mascot/state";
import { View } from "react-native";
import { ChatGaia } from "@/features/chat/gaia/ChatGaia";
import { SlotsProvider, useSlots } from "@/features/chat/gaia/slots";
import { useArrival } from "@/features/chat/gaia/useArrival";
import type { Place } from "@/features/mascot/place";
import { useFooterSpace } from "@/ui/FloatingFooter";
import { themedStyles } from "@/ui/theme";
import { ChatHeader } from "./ChatHeader";
import { ChatThread, type ChatThreadProps } from "./ChatThread";

interface ChatStageProps extends ChatThreadProps {
  mascot: Mascot;
  activity: MascotActivity;
  /** Where GAIA was on the screen before this one; it comes from there. */
  gaiaFrom?: Place;
  /** Not while another screen covers this one. */
  isGaiaAlive: boolean;
  onOpenWardrobe: () => void;
  onOpenSidebar: () => void;
  onNewChat: () => void;
}

/** A chat as it is on screen, whatever its rows come from: the thread, the header, and the one GAIA between them. */
export function ChatStage({
  mascot,
  activity,
  gaiaFrom,
  isGaiaAlive,
  onOpenWardrobe,
  onOpenSidebar,
  onNewChat,
  ...thread
}: ChatStageProps) {
  const styles = useStyles();
  const footerSpace = useFooterSpace();
  const { open, slot } = useSlots();
  const arrival = useArrival(gaiaFrom !== undefined);
  return (
    <SlotsProvider value={open}>
      <View style={styles.root} testID="chat-screen">
        <ChatThread {...thread} footerSpace={footerSpace} />
        <ChatHeader
          name={mascot.name}
          hasGaia={thread.rows.length > 0 || thread.emptyMode === "loading"}
          isAway={slot?.name === "work" || slot?.name === "ask"}
          onOpenWardrobe={onOpenWardrobe}
          onOpenSidebar={onOpenSidebar}
          onNewChat={onNewChat}
        />
        <ChatGaia
          look={mascot}
          activity={arrival ?? activity}
          slot={slot}
          from={gaiaFrom}
          footer={footerSpace}
          isAlive={isGaiaAlive}
        />
      </View>
    </SlotsProvider>
  );
}

const useStyles = themedStyles((colors) => ({
  root: { flex: 1, backgroundColor: colors.bg },
}));
