import { Image01Icon } from "@icons";
import { useMemo, useState } from "react";
import { ConfirmationDialog } from "@/components/shared/ConfirmationDialog";
import { GaiaButton } from "@/components/shared/GaiaButton";
import { useEmailFrame } from "@/features/mail/hooks/useEmailFrame";
import {
  emailDocument,
  hasRemoteImages,
} from "@/features/mail/utils/emailDocument";
import { sanitizeEmailHtml } from "@/features/mail/utils/sanitizeEmailHtml";
import { useLinkConfirmation } from "@/hooks/useLinkConfirmation";
import { openUrl } from "@/lib/open-url";

interface EmailBodyProps {
  html: string;
  /** A mail someone sent, on the white page its own colours were chosen for. */
  isPaper?: boolean;
}

/** An email's HTML in a frame of its own: it runs nothing, and loads and opens other sites only when asked. */
export function EmailBody({ html, isPaper = false }: Readonly<EmailBodyProps>) {
  const content = useMemo(() => sanitizeEmailHtml(html), [html]);
  const [imagesAllowedFor, setImagesAllowedFor] = useState<string | null>(null);
  const showsImages = imagesAllowedFor === html;
  const { confirmLink, confirmationProps } = useLinkConfirmation();
  const frameRef = useEmailFrame(
    emailDocument(content, showsImages),
    async (url) => {
      if (await confirmLink(url)) openUrl(url, { newTab: true });
    },
  );

  return (
    <div className="flex w-full flex-col items-start gap-2">
      {!showsImages && hasRemoteImages(content) && (
        <GaiaButton
          size="sm"
          variant="default-soft"
          onPress={() => setImagesAllowedFor(html)}
        >
          <Image01Icon className="size-4" />
          Show images
        </GaiaButton>
      )}
      <div
        className={
          isPaper
            ? "w-full scheme-light rounded-lg bg-sheet p-4 text-on-bright"
            : "w-full"
        }
      >
        <iframe
          ref={frameRef}
          title="Email"
          sandbox="allow-same-origin"
          referrerPolicy="no-referrer"
          className="block w-full border-0"
        />
      </div>
      <ConfirmationDialog {...confirmationProps} />
    </div>
  );
}
