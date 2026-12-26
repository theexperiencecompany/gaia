import { useMemo } from "react";
import {
  APP_NAMES,
  type Story,
} from "@/features/landing/components/home/chat/stories";
import { useActing } from "@/features/landing/components/home/chat/useActing";
import type { StoryProgress } from "@/features/landing/components/home/chat/useStories";
import type { PhoneMessage } from "@/features/landing/components/phone/messages.types";
import { PhoneChat } from "@/features/landing/components/phone/PhoneChat";

interface Said {
  isOffered: boolean;
  isAgreed: boolean;
  isDoing: boolean;
  isDone: boolean;
}

/** What has been texted so far. */
function toMessages(
  { ask, offer, yes, after }: Story,
  { isOffered, isAgreed, isDoing, isDone }: Said,
): Omit<PhoneMessage, "id">[] {
  const said: Omit<PhoneMessage, "id">[] = [];
  if (ask !== null) said.push({ from: "me", text: ask });
  said.push({ from: "them", text: offer, isTyping: !isOffered });
  if (isAgreed) said.push({ from: "me", text: yes });
  if (isDoing) said.push({ from: "them", text: after, isTyping: !isDone });
  return said;
}

/** Your side of a job: a few texts, in a chat app you already have. */
export function StoryPhone({
  progress,
}: Readonly<{ progress: StoryProgress }>) {
  const { story, has, isPlaying, run } = progress;
  const activity = useActing(progress);
  const isOffered = has("offered");
  const isAgreed = has("agreed");
  const isDoing = has("doing");
  const isDone = has("done");
  const messages = useMemo(
    () =>
      toMessages(story, { isOffered, isAgreed, isDoing, isDone }).map(
        (message, index) => ({ ...message, id: `${run}-${index}` }),
      ),
    [story, isOffered, isAgreed, isDoing, isDone, run],
  );
  return (
    <PhoneChat
      app={story.app}
      label={`A chat with GAIA in ${APP_NAMES[story.app]}`}
      messages={messages}
      activity={activity}
      isPlaying={isPlaying}
    />
  );
}
