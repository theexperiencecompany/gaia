// @vitest-environment jsdom
import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { ConnectorKeyForm } from "./ConnectorKeyForm";

const SERVER_TOKEN = {
  name: "server_token",
  label: "Server API token",
  input: "secret",
} as const;

function renderForm(size: "sm" | "md") {
  render(
    <ConnectorKeyForm
      fields={[SERVER_TOKEN]}
      submitLabel="Connect"
      isPending={false}
      error={null}
      onSubmit={() => undefined}
      size={size}
    />,
  );
}

describe("ConnectorKeyForm placeholders", () => {
  it("names a lone chat-card field by its label alone, short enough for a phone", () => {
    renderForm("sm");

    expect(screen.getByPlaceholderText("Server API token")).toBeDefined();
  });

  it("asks for the value in words when the label already names the field", () => {
    renderForm("md");

    expect(
      screen.getByPlaceholderText("Paste your Server API token"),
    ).toBeDefined();
  });
});
