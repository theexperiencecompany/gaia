import { useState } from "react";
import { Linking, View } from "react-native";
import { WebView, type WebViewMessageEvent } from "react-native-webview";
import { useColors } from "@/ui/theme";

/** The mail's own scripts stay blocked by the policy; only the injected measuring script runs. */
const documentOf = (
  html: string,
  textColor: string,
) => `<!doctype html><html><head>
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; img-src https: data:; style-src 'unsafe-inline'; font-src https: data:">
<style>body{margin:0;color:${textColor};background:transparent;font:14px/1.6 -apple-system,Roboto,sans-serif;overflow-wrap:anywhere}img,table{max-width:100%!important;height:auto}a{color:#00bbff}</style>
</head><body><div id="mail">${html}</div></body></html>`;

const REPORT_HEIGHT = `
  const mail = document.getElementById("mail");
  const report = () => window.ReactNativeWebView.postMessage(String(Math.ceil(mail.getBoundingClientRect().height)));
  new ResizeObserver(report).observe(mail);
  report();
  true;`;

const PAPER_INK = "#000000";

interface EmailBodyProps {
  html: string;
  /** A mail someone sent, on the white page its own colours were chosen for. */
  isPaper?: boolean;
}

/** An email's HTML in its own web view, as tall as the mail; its links open outside the app. */
export function EmailBody({ html, isPaper = false }: EmailBodyProps) {
  const colors = useColors();
  const [height, setHeight] = useState(24);
  const mail = (
    <WebView
      source={{ html: documentOf(html, isPaper ? PAPER_INK : colors.text) }}
      originWhitelist={["about:blank"]}
      injectedJavaScript={REPORT_HEIGHT}
      onMessage={({ nativeEvent }: WebViewMessageEvent) =>
        setHeight(Number(nativeEvent.data))
      }
      onShouldStartLoadWithRequest={({ url }) => {
        if (url.startsWith("about:")) return true;
        if (/^(?:https?|mailto|tel):/.test(url)) void Linking.openURL(url);
        return false;
      }}
      scrollEnabled={false}
      containerStyle={{ flex: 0, height }}
      style={{ backgroundColor: "transparent" }}
    />
  );
  return isPaper ? (
    <View className="w-full rounded-lg bg-sheet p-4">{mail}</View>
  ) : (
    mail
  );
}
