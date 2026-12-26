"use client";

import { Skeleton } from "@heroui/react";
import type { AskFile } from "@shared/api/generated";
import { getFileTypeExtension } from "@shared/cards/file-types";
import Image from "next/image";

import { LazyArtifactRenderer } from "@/features/artifacts/LazyArtifactRenderer";
import { FileTypeIcon } from "@/features/chat/components/files/FileTypeIcon";
import { useFileText } from "@/features/chat/hooks/useFileText";
import { FirstWords } from "@/features/tasks/components/asks/files/FirstWords";
import {
  useAskFilePages,
  useAskFileUrl,
} from "@/features/tasks/hooks/useAskFiles";
import { hasPicture } from "@/features/tasks/model/askFiles";

/** A file nobody can look into yet: what kind it is, as large as the look would be. */
function OnlyItsKind({ file }: { file: AskFile }) {
  return (
    <span className="flex h-full items-center justify-center">
      <FileTypeIcon
        extension={getFileTypeExtension(file.type, file.name)}
        size={56}
      />
    </span>
  );
}

function FirstPage({ file }: { file: AskFile }) {
  const { data, isPending } = useAskFilePages(file, 1);
  const picture = data?.pictures.at(0);
  if (picture)
    return (
      <Image
        src={picture}
        alt=""
        width={400}
        height={300}
        unoptimized
        className="size-full object-cover object-top"
      />
    );
  return isPending ? (
    <Skeleton className="size-full" />
  ) : (
    <OnlyItsKind file={file} />
  );
}

/** What GAIA drew, half its size. */
function Drawn({ file }: { file: AskFile }) {
  const { url, hasFailed } = useAskFileUrl(file);
  const { text } = useFileText({ kind: "held", url, hasFailed });
  if (hasFailed) return <OnlyItsKind file={file} />;
  if (text === null) return <Skeleton className="size-full" />;
  return (
    <span inert className="block w-[200%] origin-top-left scale-50">
      <LazyArtifactRenderer program={text} />
    </span>
  );
}

/** What is in a file at a glance: its first page, its first words, or only what kind it is. */
export function AskFileLook({ file }: { file: AskFile }) {
  if (file.artifact) return <Drawn file={file} />;
  if (file.can_open && hasPicture(file)) return <FirstPage file={file} />;
  if (file.glance) return <FirstWords text={file.glance} />;
  return <OnlyItsKind file={file} />;
}
