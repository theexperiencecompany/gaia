// @vitest-environment jsdom

import type { IntegrationConnectionState } from "@shared/utils";
import { render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import { NotConnectedActions } from "@/components/layout/sidebar/right-variants/integration-sidebar/NotConnectedActions";

const remove = {
  kind: "delete" as const,
  deleteText: "Delete",
  labelText: "Disconnect",
  isDeletePending: false,
  isDisconnectPending: false,
  onDelete: vi.fn(),
  onDisconnect: vi.fn(),
};

const connect = (state: IntegrationConnectionState) => ({
  state,
  isPending: false,
  onConnect: vi.fn(),
});

describe("NotConnectedActions", () => {
  it("offers Connect and Delete for a disconnected connector", () => {
    render(
      <NotConnectedActions connect={connect("disconnected")} remove={remove} />,
    );

    expect(screen.getByRole("button", { name: /^Connect$/ })).toBeTruthy();
    expect(screen.getByRole("button", { name: /Delete/ })).toBeTruthy();
    expect(screen.queryByRole("button", { name: /Retry/ })).toBeNull();
  });

  it("offers Retry and Delete for a stalled connect", () => {
    render(
      <NotConnectedActions connect={connect("pending")} remove={remove} />,
    );

    expect(screen.getByRole("button", { name: /Retry/ })).toBeTruthy();
    expect(screen.getByRole("button", { name: /Delete/ })).toBeTruthy();
  });

  it("offers Reconnect, not Connect, for a connector whose key stopped working", () => {
    render(<NotConnectedActions connect={connect("expired")} />);

    expect(screen.getByRole("button", { name: /Reconnect/ })).toBeTruthy();
    expect(screen.queryByRole("button", { name: /^Connect$/ })).toBeNull();
  });

  it("is a single Connect button when nothing can be removed", () => {
    render(<NotConnectedActions connect={connect("disconnected")} />);

    expect(screen.getAllByRole("button")).toHaveLength(1);
    expect(screen.getByRole("button", { name: /Connect/ })).toBeTruthy();
  });
});
