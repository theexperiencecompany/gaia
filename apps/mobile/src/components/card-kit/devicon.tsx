import { Image } from "expo-image";

/** The web's devicon font, as files: the same release, so the same logos. */
const DEVICON_FILES =
  "https://cdn.jsdelivr.net/gh/devicons/devicon@v2.18.0/icons";
const LOGO = /^devicon-(.+)-(plain|original|line)(-wordmark)?$/;

interface DeviconProps {
  /** The logo's devicon class. */
  icon: string;
  /** A black or white logo, drawn in zinc so it reads on a dark tile. */
  isMonochrome?: boolean;
  label: string;
}

export function Devicon({ icon, isMonochrome = false, label }: DeviconProps) {
  const [, name, version, wordmark = ""] = LOGO.exec(icon) ?? [];
  return (
    <Image
      source={{
        uri: `${DEVICON_FILES}/${name}/${name}-${version}${wordmark}.svg`,
      }}
      style={{ width: 17, height: 17, margin: 2 }}
      contentFit="contain"
      tintColor={isMonochrome ? "#f4f4f5" : undefined}
      accessibilityLabel={label}
    />
  );
}
