import {
  DOCUMENT_PATH,
  FILE_TYPE_STYLES,
  getFileTypeExtension,
  getFormattedFileType,
} from "@gaia/shared/cards/file-types";
import { formatFileSize } from "@gaia/shared/utils";
import { type ReactNode, useId } from "react";
import { View } from "react-native";
import Svg, { Defs, LinearGradient, Path, Stop } from "react-native-svg";
import { Box, Text } from "./elements";
import { Press } from "./press";

const ICON_SIZE = 40;

/** The file's type as a coloured page, web's own drawing. */
function FileTypeIcon({ extension }: { extension: string }) {
  const { from, to, Glyph } =
    FILE_TYPE_STYLES[extension] ?? FILE_TYPE_STYLES.file;
  const gradient = useId();
  return (
    <View style={{ width: ICON_SIZE, height: ICON_SIZE }}>
      <Svg
        width={ICON_SIZE}
        height={ICON_SIZE}
        viewBox="153 101 32 32"
        style={{ position: "absolute" }}
      >
        <Defs>
          <LinearGradient id={gradient} x1="0" y1="0" x2="0" y2="1">
            <Stop offset="0" stopColor={from} />
            <Stop offset="1" stopColor={to} />
          </LinearGradient>
        </Defs>
        <Path d={DOCUMENT_PATH} fill={`url(#${gradient})`} fillRule="evenodd" />
      </Svg>
      <Box className="h-full flex-col items-center justify-center gap-0.5 pt-1.5">
        <Glyph size={ICON_SIZE * 0.36} color="#FFFFFF" />
        <Text className="text-[7px] leading-[8px] font-semibold uppercase text-white">
          {extension}
        </Text>
      </Box>
    </View>
  );
}

interface FileCardProps {
  name: string;
  mimeType: string;
  sizeBytes?: number;
  onPress: () => void;
  actions: ReactNode;
}

export function FileCard({
  name,
  mimeType,
  sizeBytes,
  onPress,
  actions,
}: FileCardProps) {
  return (
    <Box className="flex w-full items-center rounded-2xl bg-zinc-800 pr-1.5">
      <Press
        aria-label={`Open ${name}`}
        className="flex min-w-0 flex-1 items-center gap-2.5 p-2.5"
        onPress={onPress}
      >
        <FileTypeIcon extension={getFileTypeExtension(mimeType, name)} />
        <Box className="min-w-0 flex-1">
          <Text className="truncate text-sm font-medium text-zinc-100">
            {name}
          </Text>
          <Text className="text-xs text-zinc-400">
            {sizeBytes === undefined
              ? getFormattedFileType(mimeType, name)
              : formatFileSize(sizeBytes)}
          </Text>
        </Box>
      </Press>
      {actions}
    </Box>
  );
}
