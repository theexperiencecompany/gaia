import type {
  ArtifactInfo,
  ShortLinkResponse,
} from "@gaia/shared/api/generated";
import type { MenuAction } from "@gaia/shared/cards/menu";
import type { SessionFile } from "@gaia/shared/chat";
import { useMutation, useQuery } from "@tanstack/react-query";
import * as Clipboard from "expo-clipboard";
import { File, Paths } from "expo-file-system";
import { useRouter } from "expo-router";
import * as Sharing from "expo-sharing";
import { toast } from "sonner-native";
import { Link01Icon, Share08Icon } from "@/components/icons";
import { api, buildAuthHeaders, getApiOrigin } from "@/lib/api";
import { apiUrl } from "@/lib/constants";

const NO_FILES: Record<string, SessionFile> = {};

/** The conversation's files by path. */
export function useSessionFiles(
  conversationId: string,
): Record<string, SessionFile> {
  const { data = NO_FILES } = useQuery({
    queryKey: ["session-files", conversationId],
    queryFn: async () => {
      const files = await api.get<ArtifactInfo[]>(
        `/sessions/${encodeURIComponent(conversationId)}/artifacts`,
      );
      return Object.fromEntries(
        files.map((file) => [
          file.path,
          { ...file, session_id: conversationId },
        ]),
      );
    },
    enabled: conversationId !== "",
  });
  return data;
}

const filePath = ({ session_id, path }: SessionFile) =>
  `/sessions/${encodeURIComponent(session_id)}/artifacts/${path.split("/").map(encodeURIComponent).join("/")}`;

/** Fetches the file and hands it to the system's share sheet, which saves it too. */
async function shareFile(file: SessionFile, name: string, contentType: string) {
  const copy = await File.downloadFileAsync(
    apiUrl(filePath(file), getApiOrigin()),
    new File(Paths.cache, name),
    { headers: buildAuthHeaders(), idempotent: true },
  );
  await Sharing.shareAsync(copy.uri, { mimeType: contentType });
}

async function copyLink({ session_id, path }: SessionFile) {
  const { url } = await api.post<ShortLinkResponse>("/l", {
    target: { type: "workspace_file", conversation_id: session_id, path },
  });
  await Clipboard.setStringAsync(url);
  toast.success("Link copied");
}

interface SessionFileView {
  file: SessionFile;
  name: string;
  contentType: string;
}

export function useSessionFile({ file, name, contentType }: SessionFileView) {
  const router = useRouter();
  const share = useMutation({
    mutationFn: () => shareFile(file, name, contentType),
    onError: () => toast.error("Couldn't get this file"),
  });
  const link = useMutation({
    mutationFn: () => copyLink(file),
    onError: () => toast.error("Couldn't create a link"),
  });
  const actions: MenuAction[] = [
    {
      id: "share",
      label: "Save or share",
      icon: Share08Icon,
      onPress: share.mutate,
    },
    {
      id: "copy-link",
      label: "Copy link",
      icon: Link01Icon,
      onPress: link.mutate,
    },
  ];
  return {
    open: () =>
      router.push({
        pathname: "/file",
        params: { path: filePath(file), name },
      }),
    actions,
    isPending: share.isPending || link.isPending,
    onMenuOpenChange: undefined,
    panel: null,
  };
}
