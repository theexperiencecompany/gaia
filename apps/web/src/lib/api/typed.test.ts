import { beforeEach, describe, expect, it, vi } from "vitest";

const request = vi.hoisted(() => vi.fn());

vi.mock("./client", () => ({
  apiauth: { request },
  apiOrigin: "http://api.test",
  requestOriginHeaders: () => ({}),
}));

import { api } from "./typed";

describe("typed api client", () => {
  beforeEach(() => request.mockReset());

  it("returns null for a route whose body is JSON null, never undefined", async () => {
    request.mockResolvedValue({ status: 200, data: null, headers: {} });

    const login = await api.get(
      "/api/v1/integrations/{integration_id}/cli-login",
      { path: { integration_id: "kapso" } },
    );

    expect(login).toBeNull();
  });
});
