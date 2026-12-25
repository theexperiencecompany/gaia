import { useMutation } from "@tanstack/react-query";
import { NEEDS_KEY, type useIntegrations } from "./useIntegrations";

type Connect = ReturnType<typeof useIntegrations>["addIntegration"];
type Outcome = Awaited<ReturnType<Connect>>;

/** A connect that says how it went where it was started: a sheet covers the app's toasts. */
export function useConnectInPlace<Options>(
  name: string,
  connect: (options: Options) => Promise<Outcome>,
) {
  const { mutate, data, error, isPending } = useMutation({
    mutationFn: connect,
  });
  const needsKey = data?.error === NEEDS_KEY;
  const wasRefused = data?.status === "error" && !needsKey;
  const failure =
    error?.message ??
    (wasRefused
      ? (data.error ?? `Couldn't connect ${name}. Try again.`)
      : null);
  return {
    connect: mutate,
    isConnecting: isPending,
    /** Found out only by trying: the server wants a key for this one. */
    needsKey,
    failure: isPending ? null : failure,
  };
}
