// ImageBubble.tsx
import { Skeleton } from "@heroui/react";
import Image from "next/image";
import { isPrivateBlobUrl } from "@/lib/privateBlob";
import type { ChatBubbleBotProps } from "@/types/features/chatBubbleTypes";
import type { ImageData } from "@/types/features/toolDataTypes";

interface ImageBubbleProps
  extends Pick<
    ChatBubbleBotProps,
    "text" | "loading" | "setOpenImage" | "setImageData"
  > {
  image_data?: ImageData;
}

export default function ImageBubble({
  text,
  loading,
  image_data,
  setOpenImage,
  setImageData,
}: Readonly<ImageBubbleProps>) {
  // Only use image_data for image information
  if (!image_data?.url && !loading) return null;

  return (
    <>
      {!loading && image_data?.url ? (
        <div className="mb-4 aspect-square max-h-87.5 min-h-87.5 max-w-87.5 min-w-87.5 overflow-hidden rounded-3xl">
          <Image
            alt="Generated Image"
            className="my-2 cursor-pointer! rounded-3xl"
            height={500}
            width={500}
            sizes="350px"
            src={image_data.url}
            unoptimized={isPrivateBlobUrl(image_data.url)}
            onClick={() => {
              setOpenImage(true);
              setImageData({
                src: image_data.url,
                prompt: image_data.prompt || "",
                improvedPrompt: image_data.improved_prompt || "",
              });
            }}
          />
        </div>
      ) : (
        <Skeleton className="mb-4 aspect-square max-h-87.5 min-h-87.5 max-w-87.5 min-w-87.5 overflow-hidden rounded-3xl" />
      )}
      {text.trim() && (
        <div className="chat_bubble bg-card">
          <span>{text}</span>
        </div>
      )}
    </>
  );
}
