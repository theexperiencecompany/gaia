import { Image } from "expo-image";
import { useColors } from "@/ui/theme";

/** The web's devicon font, as files: the same release, so the same logos. */
const DEVICON_FILES =
  "https://cdn.jsdelivr.net/gh/devicons/devicon@v2.18.0/icons";
const LOGO = /^devicon-(.+)-(plain|original|line)(-wordmark)?$/;

interface DeviconProps {
  /** The logo's devicon class. */
  icon: string;
  /** A black or white logo, drawn in ink so it reads on the tile. */
  isMonochrome?: boolean;
  label: string;
}

export function Devicon({ icon, isMonochrome = false, label }: DeviconProps) {
  const colors = useColors();
  const [, name, version, wordmark = ""] = LOGO.exec(icon) ?? [];
  return (
    <Image
      source={{
        uri: `${DEVICON_FILES}/${name}/${name}-${version}${wordmark}.svg`,
      }}
      style={{ width: 17, height: 17, margin: 2 }}
      contentFit="contain"
      tintColor={isMonochrome ? colors.text : undefined}
      accessibilityLabel={label}
    />
  );
}
