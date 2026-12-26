import { GaiaPicture } from "@/features/chat/gaia/GaiaPicture";

const FIGURE_PX = 72;

/** Over a conversation GAIA started by itself: who did, and why it is here. */
export default function CreatedByGAIABanner({
  show,
}: Readonly<{ show: boolean }>) {
  if (!show) return null;
  return (
    <div className="mx-auto mb-8 flex max-w-md flex-col items-center pt-10 text-center">
      <GaiaPicture size={FIGURE_PX} />
      <h2 className="pt-4 text-xl font-medium text-ink-strong">
        New chat unlocked!
      </h2>
      <p className="pt-1 text-sm text-ink-muted">
        This conversation appeared automagically, courtesy of GAIA running
        things behind the scenes.
      </p>
    </div>
  );
}
