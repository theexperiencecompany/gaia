import Image from "next/image";
import { GaiaButton } from "@/components/shared/GaiaButton";
import { BOT_PLATFORM_ICONS } from "@/config/botPlatforms";
import { AlsoOn } from "@/features/landing/components/home/chat/AlsoOn";
import {
  APP_NAMES,
  STORIES,
} from "@/features/landing/components/home/chat/stories";
import type { StoryProgress } from "@/features/landing/components/home/chat/useStories";

/** The five chat apps, the picked one on the phone, and the other places GAIA is. */
export function AppPicker({ progress }: Readonly<{ progress: StoryProgress }>) {
  return (
    <div className="ml-auto w-60">
      <ul>
        {STORIES.map(({ id, app }, index) => {
          const isPicked = id === progress.story.id;
          return (
            <li key={id}>
              <GaiaButton
                fullWidth
                variant={isPicked ? "default-soft" : "ghost"}
                tone={isPicked ? "ink" : "muted"}
                aria-pressed={isPicked}
                className="h-14 justify-start gap-4 rounded-2xl px-4 text-lg font-medium"
                onPress={() => progress.pick(index)}
              >
                <Image
                  src={BOT_PLATFORM_ICONS[app]}
                  alt=""
                  width={80}
                  height={80}
                  className="size-10"
                />
                {APP_NAMES[app]}
              </GaiaButton>
            </li>
          );
        })}
      </ul>
      <AlsoOn />
    </div>
  );
}
