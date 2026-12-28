import {
  AxiosError,
  type AxiosResponse,
  type InternalAxiosRequestConfig,
} from "axios";

import { apiauth } from "@/lib/api/client";

export interface FixtureRequest {
  method: string;
  path: string;
  body: unknown;
}

/** What the fixture transport does with one request. */
export type FixtureReply =
  | { kind: "respond"; data: unknown }
  /** Never answer, so the caller stays in its in-flight state. */
  | { kind: "hang" }
  /** Fail the request with this message instead of reaching the API. */
  | { kind: "reject"; message: string }
  | { kind: "passthrough" };

function readBody(data: unknown): unknown {
  return typeof data === "string" && data.length > 0 ? JSON.parse(data) : data;
}

function fixtureAdapter(reply: Exclude<FixtureReply, { kind: "passthrough" }>) {
  return (config: InternalAxiosRequestConfig): Promise<AxiosResponse> => {
    switch (reply.kind) {
      case "hang":
        return new Promise<never>(() => undefined);
      case "reject":
        return Promise.reject(new AxiosError(reply.message, undefined, config));
      case "respond":
        return Promise.resolve({
          data: reply.data,
          status: 200,
          statusText: "OK",
          headers: { "content-type": "application/json" },
          config,
        });
    }
  };
}

/**
 * Answer app API calls from fixtures until the returned restore runs; for dev galleries.
 *
 * Every call still runs through the app's own client, so hooks, query keys and
 * error handling behave as in the app; only the network hop is replaced.
 */
export function installFixtureTransport(
  answer: (request: FixtureRequest) => FixtureReply,
): () => void {
  if (process.env.NODE_ENV !== "development")
    throw new Error("The fixture transport runs only in development");
  const interceptor = apiauth.interceptors.request.use((config) => {
    const reply = answer({
      method: (config.method ?? "get").toUpperCase(),
      path: new URL(config.url ?? "", config.baseURL).pathname,
      body: readBody(config.data),
    });
    if (reply.kind !== "passthrough") config.adapter = fixtureAdapter(reply);
    return config;
  });
  return () => apiauth.interceptors.request.eject(interceptor);
}
