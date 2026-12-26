import { Tooltip } from "@heroui/react";
import Image from "next/image";
import { GaiaButton } from "@/components/shared/GaiaButton";
import { BOT_PLATFORM_ICONS } from "@/config/botPlatforms";
import {
  APP_NAMES,
  STORIES,
} from "@/features/landing/components/home/chat/stories";
import type { StoryProgress } from "@/features/landing/components/home/chat/useStories";

/** The five chat apps; each one plays its own story. */
export function AppSwitcher({
  progress,
}: Readonly<{ progress: StoryProgress }>) {
  return (
    <ul className="flex justify-center">
      {STORIES.map(({ id, app }, index) => (
        <li key={id}>
          <Tooltip delay={200}>
            <Tooltip.Trigger>
              <GaiaButton
                isIconOnly
                variant={app === progress.story.app ? "default-soft" : "ghost"}
                aria-label={`Show it in ${APP_NAMES[app]}`}
                aria-pressed={app === progress.story.app}
                onPress={() => progress.pick(index)}
              >
                <Image
                  src={BOT_PLATFORM_ICONS[app]}
                  alt=""
                  width={26}
                  height={26}
                />
              </GaiaButton>
            </Tooltip.Trigger>
            <Tooltip.Content>{APP_NAMES[app]}</Tooltip.Content>
          </Tooltip>
        </li>
      ))}
    </ul>
  );
}
