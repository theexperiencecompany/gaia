import { Download01Icon } from "@icons";
import type { SessionFile } from "@shared/chat";
import { sessionFilesApi } from "@/features/chat/api/sessionFilesApi";
import FileViewerPanel from "@/features/chat/components/artifacts/FileViewerPanel";
import { useSidebarPreview } from "@/features/chat/hooks/useSidebarPreview";
import { ShareLinkSettingsModal } from "@/features/short-links/components/ShareLinkSettingsModal";
import { useShareLink } from "@/features/short-links/hooks/useShareLink";
import { shareLinkActions } from "@/features/short-links/utils/shareLinkActions";

/** The conversation's files by path, kept live by its events. */
export { useConversationArtifacts as useSessionFiles } from "@/stores/chatStore";

interface SessionFileView {
  file: SessionFile;
  name: string;
  contentType: string;
}

function download(url: string, name: string) {
  const link = document.createElement("a");
  link.href = url;
  link.download = name;
  link.rel = "noopener";
  document.body.appendChild(link);
  link.click();
  document.body.removeChild(link);
}

/** Opening, downloading and sharing one of a conversation's files. */
export function useSessionFile({ file, name, contentType }: SessionFileView) {
  const { session_id: conversationId, path } = file;
  const viewer = useSidebarPreview(
    <FileViewerPanel
      source={{ kind: "artifact", conversationId, path, inlineBody: file.body }}
      filename={name}
      contentType={contentType}
      sizeBytes={file.size_bytes}
    />,
  );
  const share = useShareLink({
    type: "workspace_file",
    conversation_id: conversationId,
    path,
  });
  return {
    open: viewer.open,
    actions: [
      {
        id: "download",
        label: "Download",
        icon: Download01Icon,
        onPress: () =>
          download(sessionFilesApi.artifactUrl(conversationId, path), name),
      },
      ...shareLinkActions(share),
    ],
    isPending: share.pending !== null,
    onMenuOpenChange: share.onMenuOpenChange,
    panel: (
      <>
        {viewer.panel}
        <ShareLinkSettingsModal share={share} />
      </>
    ),
  };
}
