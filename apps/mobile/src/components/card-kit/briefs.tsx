import { type BriefCard, briefPath } from "@gaia/shared/cards/brief";
import type { SurfaceTone } from "@gaia/shared/cards/surface";
import { Image } from "expo-image";
import { useRouter } from "expo-router";
import { useState } from "react";
import { Linking, View } from "react-native";
import { webUrl } from "@/lib/constants";
import { Button } from "./button";
import { Text } from "./elements";
import { Press } from "./press";

/** An edition's width over height until the picture says its own. */
const EDITION_ASPECT = 0.36;
/** A letter folds in thirds unless its edition says where. */
const DEFAULT_FOLD = 1 / 3;
const WHOLE_PICTURE = [0, 0, 1, 1];

interface LetterProps {
  imageUrl: string;
  /** Share of the paper's height where it folds; the face ends there. */
  fold: number | null;
  /** The paper's box in the picture, [left, top, right, bottom] shares. */
  paper: number[] | null;
}

/** The face of the folded edition: its picture, cut to the paper and down to the fold. */
function LetterFace({ imageUrl, fold, paper }: LetterProps) {
  const [aspect, setAspect] = useState(EDITION_ASPECT);
  const [left, top, right, bottom] = paper ?? WHOLE_PICTURE;
  const width = right - left;
  const face = (bottom - top) * (fold ?? DEFAULT_FOLD);
  return (
    <View
      className="w-full overflow-hidden rounded-md bg-zinc-800"
      style={{ aspectRatio: (width * aspect) / face }}
    >
      <Image
        source={imageUrl}
        contentFit="fill"
        onLoad={({ source }) => setAspect(source.width / source.height)}
        style={{
          position: "absolute",
          width: `${100 / width}%`,
          height: `${100 / face}%`,
          left: `${(-100 * left) / width}%`,
          top: `${(-100 * top) / face}%`,
        }}
      />
    </View>
  );
}

/** GAIA's brief message: the folded edition, opened whole when pressed. */
export function BriefMessage({ card }: { card: BriefCard }) {
  const router = useRouter();
  const label = `Open brief: ${card.headline}`;
  if (!card.edition?.image_url) {
    return (
      <Button
        variant="default-soft"
        aria-label={label}
        className="h-auto min-h-11 justify-start py-2"
        onPress={() =>
          void Linking.openURL(webUrl(briefPath(card.briefing_id)))
        }
      >
        {card.headline}
      </Button>
    );
  }
  const { image_url: url, fold, paper } = card.edition;
  return (
    <Press
      aria-label={label}
      className="w-full"
      onPress={() => router.push({ pathname: "/image", params: { url } })}
    >
      <LetterFace imageUrl={url} fold={fold ?? null} paper={paper ?? null} />
    </Press>
  );
}

export function FoldedBrief({ card }: { card: BriefCard; tone: SurfaceTone }) {
  return (
    <View className="gap-2">
      <BriefMessage card={card} />
      {card.edition?.image_url ? (
        <Text className="line-clamp-2 text-sm font-medium text-zinc-100">
          {card.headline}
        </Text>
      ) : null}
    </View>
  );
}
