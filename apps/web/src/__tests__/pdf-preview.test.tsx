// @vitest-environment jsdom
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, render, screen, waitFor } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";

import { FileViewerBody } from "@/features/chat/components/artifacts/FileViewerBody";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

it("shows a PDF in an open frame holding bytes typed as a PDF, whatever the address answers", async () => {
  const made: Blob[] = [];
  vi.stubGlobal(
    "fetch",
    vi.fn(
      async () =>
        new Response("<script>x()</script>", {
          headers: { "content-type": "text/html" },
        }),
    ),
  );
  URL.createObjectURL = (blob) => {
    made.push(blob as Blob);
    return "blob:pdf";
  };
  URL.revokeObjectURL = vi.fn();

  render(
    <QueryClientProvider client={new QueryClient()}>
      <FileViewerBody
        source={{ kind: "url", url: "https://files.example/report.pdf" }}
        fileUrl="https://files.example/report.pdf"
        isImage={false}
        isPdf
        loading={false}
        error={false}
        content={null}
        contentType="application/pdf"
        filename="report.pdf"
        viewMode="preview"
      />
    </QueryClientProvider>,
  );

  const frame = await screen.findByTitle("report.pdf");
  await waitFor(() => expect(frame.getAttribute("src")).toContain("blob:pdf"));
  // Chrome draws nothing in a sandboxed frame.
  expect(frame.getAttribute("sandbox")).toBeNull();
  expect(made.map((blob) => blob.type)).toEqual(["application/pdf"]);
});
