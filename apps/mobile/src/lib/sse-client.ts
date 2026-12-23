import EventSource from "react-native-sse";
import { buildAuthHeaders } from "./api";
import { apiUrl } from "./constants";
import { currentSession, onPersonChange } from "./session";

/** The server sends a keepalive every 15s; three missed means the connection is dead. */
export const EVENT_STREAM_STALL_MS = 45_000;

/** The stream was refused with an HTTP status (react-native-sse reports it as an error event). */
export class EventStreamHttpError extends Error {
  constructor(
    readonly status: number,
    readonly body: string,
  ) {
    super(`Event stream refused with HTTP ${status}`);
    this.name = "EventStreamHttpError";
  }
}

export interface EventStreamOptions {
  origin?: string;
  /** Resume after this log seq / stream id; omitted opens on the whole screen. */
  after?: number | string | null;
}

/**
 * Read one GET event stream until it ends: resolves when the server closes it or
 * the signal aborts or someone else signs in, rejects when it is refused, fails, or goes silent. Each
 * non-empty `data:` payload is handed over raw. Reconnecting is the caller's job.
 */
export async function readEventStream(
  endpoint: string,
  onData: (raw: string) => void,
  signal: AbortSignal,
  options: EventStreamOptions = {},
): Promise<void> {
  const session = currentSession();
  if (!session) {
    throw new Error("Not authenticated");
  }
  if (signal.aborted) return;

  const origin = options.origin ?? session.origin;
  const query =
    options.after === undefined || options.after === null
      ? ""
      : `${endpoint.includes("?") ? "&" : "?"}after=${encodeURIComponent(String(options.after))}`;
  const url = `${apiUrl(endpoint, origin)}${query}`;

  await new Promise<void>((resolve, reject) => {
    const es = new EventSource(url, {
      method: "GET",
      headers: {
        ...buildAuthHeaders(),
        Accept: "text/event-stream",
      },
      pollingInterval: 0,
      timeoutBeforeConnection: 0,
    });
    let stall: ReturnType<typeof setTimeout> | null = null;

    const finish = (error: Error | null) => {
      if (stall) clearTimeout(stall);
      signal.removeEventListener("abort", onAbort);
      stopWatching();
      es.removeAllEventListeners();
      es.close();
      if (error) reject(error);
      else resolve();
    };
    const armStall = () => {
      if (stall) clearTimeout(stall);
      stall = setTimeout(
        () => finish(new Error("Event stream went silent")),
        EVENT_STREAM_STALL_MS,
      );
    };
    const onAbort = () => finish(null);

    signal.addEventListener("abort", onAbort);
    const stopWatching = onPersonChange(onAbort);
    armStall();
    es.addEventListener("message", (event) => {
      armStall();
      if (event.data) onData(event.data);
    });
    es.addEventListener("error", (event) => {
      if ("xhrStatus" in event && event.xhrStatus >= 400) {
        finish(new EventStreamHttpError(event.xhrStatus, event.message));
        return;
      }
      finish(
        new Error(
          "message" in event && event.message
            ? event.message
            : "Event stream failed",
        ),
      );
    });
    es.addEventListener("close", () => finish(null));
  });
}
