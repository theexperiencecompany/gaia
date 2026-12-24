import { Box, Paragraph, Picture, Press, Text } from "@card-kit";
import { useOpenImage } from "@card-kit/app";
import type { BrowserStepSnapshot } from "../conversation/browser-cards.types";

/** "820ms" under a second, "6.8s" above: the same rounding a person does. */
function formatStepDuration(ms: number): string {
  return ms < 1000 ? `${ms}ms` : `${(ms / 1000).toFixed(1)}s`;
}

export function BrowserStepRow({
  step,
}: Readonly<{ step: BrowserStepSnapshot }>) {
  const openImage = useOpenImage();
  const { screenshot } = step;
  return (
    <Box className="rounded-2xl bg-zinc-900 p-3">
      <Box className="flex items-start gap-2.5">
        <Box className="mt-px flex size-5 shrink-0 items-center justify-center rounded-full bg-zinc-800 text-xs font-medium text-zinc-400">
          {step.index}
        </Box>
        <Box className="min-w-0 flex-1">
          <Paragraph className="text-sm font-medium leading-snug text-zinc-100">
            {step.goal}
          </Paragraph>
          {step.url && (
            <Paragraph className="mt-0.5 truncate text-xs text-zinc-500">
              {step.url}
            </Paragraph>
          )}
        </Box>
        {step.elapsed_ms != null && step.elapsed_ms > 0 && (
          <Text className="shrink-0 text-xs tabular-nums text-zinc-500">
            {formatStepDuration(step.elapsed_ms)}
          </Text>
        )}
      </Box>
      {screenshot && (
        <Press
          onPress={() => openImage(screenshot)}
          className="group mt-2.5 block w-full overflow-hidden rounded-xl transition hover:opacity-90"
          aria-label={`Enlarge step ${step.index} screenshot`}
        >
          <Picture
            src={screenshot}
            alt={`Step ${step.index} screenshot`}
            width={1280}
            height={720}
            className="h-auto w-full transition group-hover:opacity-90"
          />
        </Press>
      )}
    </Box>
  );
}
