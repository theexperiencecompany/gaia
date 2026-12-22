import { useLocalSearchParams } from "expo-router";
import { useState } from "react";
import { WebView } from "react-native-webview";
import { ViewerLoading, ViewerScreen } from "@/components/viewer-screen";
import { fileSource } from "@/lib/api";

/** One file, drawn by the system's own viewer. */
export default function FileScreen() {
  const { url, name } = useLocalSearchParams<{ url: string; name: string }>();
  const [attempt, setAttempt] = useState(0);
  const [hasFailed, setHasFailed] = useState(false);
  const retry = () => {
    setHasFailed(false);
    setAttempt((count) => count + 1);
  };
  return (
    <ViewerScreen title={name} onRetry={hasFailed ? retry : undefined}>
      <WebView
        key={attempt}
        source={fileSource(url)}
        style={{ backgroundColor: "transparent" }}
        startInLoadingState
        renderLoading={() => <ViewerLoading />}
        onError={() => setHasFailed(true)}
        onHttpError={() => setHasFailed(true)}
      />
    </ViewerScreen>
  );
}
