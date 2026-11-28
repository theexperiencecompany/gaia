import { EffectLiveBranch } from "@/components/effect/EffectLiveBranch";
import { EFFECT_UI_ENABLED } from "@/config/effectUi";
import { LiveViewPage } from "@/features/chat/components/browser/LiveViewPage";
import { toApiOrigin } from "@/lib/api/origin";

interface LivePageProps {
  params: Promise<{ code: string }>;
  searchParams: Promise<{ t?: string | string[]; effect?: string }>;
}

const API_BASE_URL = process.env.NEXT_PUBLIC_API_BASE_URL ?? "/api/v1/";

/** `liveSocketUrl` and `postLiveDecision` from the link's code and token. */
function liveUrls(code: string, token: string | null) {
  const origin = toApiOrigin(API_BASE_URL);
  const base = `${origin.replace(/^http/, "ws")}/live/${encodeURIComponent(code)}`;
  return {
    socketUrl: token === null ? base : `${base}?t=${encodeURIComponent(token)}`,
    decisionUrl: `${origin}/live/${encodeURIComponent(code)}/decision`,
  };
}

export default async function LivePage({
  params,
  searchParams,
}: LivePageProps) {
  const { code } = await params;
  const { t, effect } = await searchParams;
  const token = typeof t === "string" ? t : null;
  const urls = liveUrls(code, token);

  if (effect === "1" && EFFECT_UI_ENABLED) {
    return (
      <EffectLiveBranch
        apiBaseUrl={API_BASE_URL}
        socketUrl={urls.socketUrl}
        decisionUrl={urls.decisionUrl}
        hasToken={token !== null}
      />
    );
  }

  return <LiveViewPage code={code} token={token} />;
}
