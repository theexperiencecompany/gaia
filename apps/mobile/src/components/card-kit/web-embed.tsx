import {
  EMBED_DATA_EVENT,
  EMBED_DATA_KEY,
  EMBED_REPLY_EVENT,
} from "@gaia/shared/embed/protocol";
import type {
  EmbedCall,
  EmbedMessage,
  EmbedReply,
  EmbedView,
  EmbedViews,
} from "@gaia/shared/embed/protocol.types";
import { useEffect, useRef, useState } from "react";
import { Linking, StyleSheet, View } from "react-native";
import { WebView, type WebViewMessageEvent } from "react-native-webview";
import { ViewerLoading } from "@/components/viewer-screen";
import { webUrl } from "@/lib/constants";
import { Button } from "./button";
import { Box, Text } from "./elements";
import { Skeleton } from "./loading";

const INITIAL_HEIGHT = 160;

interface WebEmbedProps<V extends EmbedView> {
  view: V;
  data: EmbedViews[V];
  /** Answers what the page asks for. */
  onCall?: (call: EmbedCall) => Promise<unknown>;
  /** Fills its parent and scrolls, instead of standing as tall as its content. */
  isFullScreen?: boolean;
}

const setData = (data: unknown) =>
  `window.${EMBED_DATA_KEY} = ${JSON.stringify(data)};`;

/** One of the web's own views inside the app, handed its data without a session. */
export function WebEmbed<V extends EmbedView>({
  view,
  data,
  onCall,
  isFullScreen = false,
}: WebEmbedProps<V>) {
  const page = useRef<WebView>(null);
  const [height, setHeight] = useState(INITIAL_HEIGHT);
  const [status, setStatus] = useState<"loading" | "shown" | "failed">(
    "loading",
  );
  const [firstData] = useState(data);
  const url = webUrl(`/embed/${view}`);

  useEffect(() => {
    if (data === firstData) return;
    page.current?.injectJavaScript(
      `${setData(data)} window.dispatchEvent(new Event("${EMBED_DATA_EVENT}")); true;`,
    );
  }, [data, firstData]);

  const answer = (reply: EmbedReply) =>
    page.current?.injectJavaScript(
      `window.dispatchEvent(new CustomEvent("${EMBED_REPLY_EVENT}", { detail: ${JSON.stringify(reply)} })); true;`,
    );

  const onMessage = async ({ nativeEvent }: WebViewMessageEvent) => {
    const message = JSON.parse(nativeEvent.data) as EmbedMessage;
    if (message.type === "height") {
      setHeight(message.height);
      setStatus("shown");
      return;
    }
    const { id } = message;
    if (!onCall) {
      answer({ id, error: `${message.method} is not available here` });
      return;
    }
    try {
      answer({ id, result: (await onCall(message)) ?? null });
    } catch (error) {
      answer({ id, error: error instanceof Error ? error.message : "Failed" });
    }
  };

  if (status === "failed")
    return (
      <Box className="flex items-center justify-between gap-3 rounded-2xl bg-zinc-800 p-4">
        <Text className="text-sm text-zinc-400">Couldn't load this view.</Text>
        <Button
          size="sm"
          variant="tertiary"
          onPress={() => setStatus("loading")}
        >
          <Text>Try again</Text>
        </Button>
      </Box>
    );

  const fail = () => setStatus("failed");
  return (
    <View style={isFullScreen ? StyleSheet.absoluteFill : { height }}>
      <WebView
        ref={page}
        source={{ uri: url }}
        // An MCP app runs in an about:srcdoc frame, which the default list refuses.
        originWhitelist={["https://*", new URL(url).origin, "about:*"]}
        injectedJavaScriptBeforeContentLoaded={`${setData(firstData)} true;`}
        onMessage={(event) => void onMessage(event)}
        onShouldStartLoadWithRequest={({ url: next, isTopFrame }) => {
          if (next.startsWith(url) || !isTopFrame) return true;
          if (/^(?:https?|mailto):/.test(next)) void Linking.openURL(next);
          return false;
        }}
        scrollEnabled={isFullScreen}
        onError={fail}
        onHttpError={({ nativeEvent }) =>
          nativeEvent.url.startsWith(url) && fail()
        }
        onContentProcessDidTerminate={() => page.current?.reload()}
        style={{ backgroundColor: "transparent" }}
      />
      {status === "loading" &&
        (isFullScreen ? (
          <ViewerLoading />
        ) : (
          <View style={StyleSheet.absoluteFill} pointerEvents="none">
            <Skeleton className="h-full w-full rounded-2xl" />
          </View>
        ))}
    </View>
  );
}
