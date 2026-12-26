// @vitest-environment jsdom
import type { AskAction, AskFile } from "@shared/api/generated";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import {
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
} from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { askingTask } from "@/__tests__/helpers/askingTask";
import { AskContent } from "@/features/tasks/components/asks/AskContent";
import { useAskAnswer } from "@/features/tasks/hooks/useAskAnswer";
import { useAskEdits } from "@/features/tasks/hooks/useAskEdits";
import { AskTokenContext } from "@/features/tasks/hooks/useAskFiles";
import { useKeptEdits } from "@/features/tasks/hooks/useKeptEdits";
import type { AskingTask } from "@/features/tasks/model/askModel.types";
import { useAskEditsStore } from "@/features/tasks/stores/askEditsStore";

const { api, link, saveBlob } = vi.hoisted(() => ({
  api: { decide: vi.fn(), askFile: vi.fn(), askFilePages: vi.fn() },
  link: { file: vi.fn(), filePages: vi.fn() },
  saveBlob: vi.fn(),
}));
vi.mock("@/features/tasks/api/tasksApi", () => ({ tasksApi: api }));
vi.mock("@/features/tasks/api/askLinkApi", () => ({ askLinkApi: link }));
vi.mock("@/lib/saveBlob", () => ({ saveBlob }));
vi.mock("@/lib/toast", () => ({
  toast: { error: vi.fn(), success: vi.fn() },
}));
vi.mock("@/features/tasks/hooks/useTaskChat", () => ({
  useTaskChat: () => vi.fn(),
}));
vi.mock("@/features/integrations/hooks/useIntegrations", () => ({
  useIntegrations: () => ({ connectIntegration: vi.fn() }),
}));

const file = (id: string, more: Partial<AskFile> = {}): AskFile => ({
  id,
  name: `${id.split(".")[1]}.pdf`,
  type: "application/pdf",
  size_bytes: 2048,
  pages: 2,
  glance: null,
  render: "pdf",
  artifact: null,
  can_open: true,
  can_leave_out: true,
  ...more,
});
const mail = (id: string, files: AskFile[]): AskAction => ({
  id,
  app: "gmail",
  headline: `Email ${id}`,
  name: null,
  to: `${id}@x.example`,
  about: null,
  details: [{ label: "Message", value: "Hi", written: "Hi" }],
  files,
});

/** The ask as its card draws it, with the yes its button gives. */
function Ask({ task }: { task: AskingTask }) {
  const kept = useKeptEdits(task.id);
  const answer = useAskAnswer(task, kept);
  const { fields } = useAskEdits(kept, answer.rewrite);
  return (
    <>
      <AskContent task={task} ticks={answer.ticks} {...fields} />
      <button type="button" onClick={() => void answer.decide("approve")}>
        Yes
      </button>
    </>
  );
}

const show = (actions: AskAction[], token?: string) =>
  render(
    <QueryClientProvider client={new QueryClient()}>
      <AskTokenContext value={token}>
        <Ask task={askingTask({ kind: "approval", actions })} />
      </AskTokenContext>
    </QueryClientProvider>,
  );

const press = (name: string) =>
  fireEvent.click(screen.getByRole("button", { name }));
const decided = () => api.decide.mock.calls.at(-1)?.[1];

afterEach(cleanup);
beforeEach(() => {
  vi.clearAllMocks();
  useAskEditsStore.setState({ byAsk: {} });
  window.matchMedia = vi.fn().mockReturnValue({
    matches: false,
    addEventListener: vi.fn(),
    removeEventListener: vi.fn(),
  });
  api.decide.mockResolvedValue({});
  api.askFilePages.mockResolvedValue({ pictures: [] });
  link.filePages.mockResolvedValue({ pictures: [] });
});

describe("the files of a mail", () => {
  it("sends it without the one you crossed out, until you put it back", async () => {
    show([mail("m1", [file("m1.offer"), file("m1.terms")])]);

    press("Leave offer.pdf out");
    expect(screen.getByText("Left out")).toBeTruthy();
    press("Yes");
    await waitFor(() =>
      expect(decided()).toMatchObject({ without_files: ["m1.offer"] }),
    );

    press("Put offer.pdf back");
    expect(screen.queryByText("Left out")).toBeNull();
    press("Yes");
    await waitFor(() => expect(api.decide).toHaveBeenCalledTimes(2));
    expect(decided()).not.toHaveProperty("without_files");
  });

  it("names them on a closed row, and no more once they stay behind", () => {
    show([mail("m1", []), mail("m2", [file("m2.offer")])]);
    expect(screen.getByText("offer.pdf")).toBeTruthy();
    press("m2@x.example");
    press("Leave offer.pdf out");
    press("m2@x.example");
    // Its card stays folded away under the row; the row itself says nothing of it.
    expect(screen.getAllByText("offer.pdf")).toHaveLength(1);
    fireEvent.click(screen.getByLabelText("Put offer.pdf back"));
    expect(screen.getAllByText("offer.pdf")).toHaveLength(2);
  });

  it("says nothing of a file left out of a mail you do not send", async () => {
    show([mail("m1", []), mail("m2", [file("m2.offer")])]);
    press("m2@x.example");
    press("Leave offer.pdf out");
    fireEvent.click(screen.getByRole("checkbox", { name: "Email m2" }));
    press("Yes");
    await waitFor(() =>
      expect(decided()).toMatchObject({ approval_ids: ["m1"] }),
    );
    expect(decided()).not.toHaveProperty("without_files");
  });

  it("is read with the link's own token on a card opened from a message", async () => {
    show([mail("m1", [file("m1.offer")])], "the-token");
    await waitFor(() =>
      expect(link.filePages).toHaveBeenCalledWith(
        "the-token",
        "t1",
        "m1.offer",
        1,
      ),
    );
    expect(api.askFilePages).not.toHaveBeenCalled();
  });

  it("saves what nothing here can show, and only names what nobody could read", async () => {
    const zip = new Blob(["PK"]);
    api.askFile.mockResolvedValue(zip);
    const plain = { pages: null, render: "download" } as const;
    show([
      mail("m1", [
        file("m1.all", { ...plain, name: "all.zip", type: "application/zip" }),
        file("m1.gone", { ...plain, name: "gone.docx", can_open: false }),
      ]),
    ]);
    press("Open all.zip");
    await waitFor(() => expect(saveBlob).toHaveBeenCalledWith(zip, "all.zip"));
    expect(screen.getByText("gone.docx")).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Open gone.docx" })).toBeNull();
  });
});
