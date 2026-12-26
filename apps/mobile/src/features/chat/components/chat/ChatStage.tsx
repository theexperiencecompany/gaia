import type { Mascot } from "@gaia/shared/api/generated";
import type { MascotActivity } from "@gaia/shared/mascot/state";
import { View } from "react-native";
import { showActions } from "@/components/card-kit/show-actions";
import { ChatGaia } from "@/features/chat/gaia/ChatGaia";
import { SlotsProvider, useSlots } from "@/features/chat/gaia/slots";
import { useArrival } from "@/features/chat/gaia/useArrival";
import {
  type NewChatContent,
  useNewChat,
} from "@/features/chat/new-chat/useNewChat";
import type { LeftPlace } from "@/features/mascot/left-place";
import { useFooterSpace } from "@/ui/FloatingFooter";
import { themedStyles } from "@/ui/theme";
import { ChatHeader } from "./ChatHeader";
import { ChatThread, type ChatThreadProps } from "./ChatThread";

interface ChatStageProps extends ChatThreadProps {
  mascot: Mascot;
  /** What GAIA does while there are messages. */
  activity: MascotActivity;
  /** What a chat with none shows. */
  newChat: NewChatContent;
  /** Where GAIA was on the screen before this one; it comes from there. */
  gaiaFrom?: LeftPlace;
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
  newChat: content,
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
  const arrival = useArrival(gaiaFrom?.isCelebrating === true);
  const newChat = useNewChat(content, thread.draft, isGaiaAlive);
  const isNew = thread.rows.length === 0 && thread.emptyMode === "new";
  const act = isNew ? newChat.act : { activity, gaze: undefined };
  return (
    <SlotsProvider value={open}>
      <View style={styles.root} testID="chat-screen">
        <ChatThread {...thread} footerSpace={footerSpace} newChat={newChat} />
        <ChatHeader
          name={mascot.name}
          hasGaia={!isNew}
          isAway={slot?.name === "work" || slot?.name === "ask"}
          onOpenWardrobe={onOpenWardrobe}
          onOpenSidebar={onOpenSidebar}
          onNewChat={onNewChat}
        />
        <ChatGaia
          look={mascot}
          activity={arrival ?? act.activity}
          gaze={act.gaze}
          slot={slot}
          from={gaiaFrom?.place}
          footer={footerSpace}
          isAlive={isGaiaAlive}
          onHold={() =>
            showActions(
              [
                {
                  id: "customise",
                  label: `Customise ${mascot.name}`,
                  onPress: onOpenWardrobe,
                },
              ],
              () => undefined,
            )
          }
        />
      </View>
    </SlotsProvider>
  );
}

const useStyles = themedStyles((colors) => ({
  root: { flex: 1, backgroundColor: colors.bg },
}));
