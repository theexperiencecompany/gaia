// @vitest-environment jsdom
import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { frozen, LONG_HOST_REQUEST } from "@/app/[locale]/dev/vault/fixtures";

import { SecretLinkView } from "./SecretLinkView";

describe("SecretLinkView", () => {
  it("keeps a hyphenated host's title on one line instead of breaking it", () => {
    render(
      <SecretLinkView
        state={frozen({ kind: "ready", preview: LONG_HOST_REQUEST })}
        returnPath="/secret/demo"
      />,
    );

    const title = screen.getByRole("heading", { level: 1 });
    expect(title.textContent).toBe(LONG_HOST_REQUEST.title);
    expect(screen.getByText(LONG_HOST_REQUEST.title).className).toContain(
      "truncate",
    );
  });
});
