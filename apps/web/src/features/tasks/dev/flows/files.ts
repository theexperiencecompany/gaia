import type { AskFile } from "@shared/api/generated";

import { ARTIFACT_SAMPLES } from "@/features/artifacts/dev/samples";
import { asks, email, file, youAsked } from "@/features/tasks/dev/flows/make";

/** A sheet of paper with these lines on it, drawn the way the server draws a page. */
function page(title: string, lines: string[]): string {
  const text = lines
    .map(
      (line, at) =>
        `<text x="90" y="${330 + at * 52}" font-size="26" fill="dimgray">${line}</text>`,
    )
    .join("");
  const svg = `<svg xmlns="http://www.w3.org/2000/svg" width="1100" height="1556" font-family="Helvetica, Arial, sans-serif"><rect width="1100" height="1556" fill="white"/><rect x="90" y="96" width="64" height="64" rx="14" fill="deepskyblue"/><text x="90" y="240" font-size="54" font-weight="600" fill="black">${title}</text>${text}</svg>`;
  return `data:image/svg+xml,${encodeURIComponent(svg)}`;
}

const INVOICE = file("invoice-214-bright-films.pdf", "application/pdf", {
  pages: 2,
  render: "pdf",
});
const HOURS = file("hours-november.csv", "text/csv", {
  render: "text",
  size_bytes: 1_840,
  glance:
    "Day\tHours\tWhat\nNovember 3\t6\tEdit of the teaser\nNovember 4\t8\tEdit of the teaser\nNovember 5\t4\tSound\nNovember 9\t7\tColour",
});
const FOOTAGE = file("everything.zip", "application/zip", {
  size_bytes: 18_400_000,
});
const CONTRACT = file("contract signed.docx", "application/msword", {
  size_bytes: 88_213,
  glance:
    "Agreement between Bright Films and Mira Keller. 1. The editor delivers the teaser by November 30. 2. Bright Films pays within 30 days.",
});

const INVOICE_PAGES = [
  page("Invoice 214", [
    "Bright Films, Hamburg",
    "Due December 1, 2026",
    "",
    "Edit of the teaser, 25 hours     $2,500",
    "Sound and colour, 11 hours     $1,100",
    "",
    "Total     $3,600",
  ]),
  page("Hours", ["November 3     6 hours", "November 4     8 hours"]),
];

/** A mail with files to check before it goes. */
export const WITH_FILES = asks("Get invoice 214 paid", {
  kind: "approval",
  group: "follow_up",
  happened: "Bright Films hasn't paid invoice 214.",
  prompt: "Remind them?",
  app: "gmail",
  actions: [
    email(
      "tom@brightfilms.example",
      "Invoice 214",
      "Hi Tom,\n\ninvoice 214 was due on December 1. It is attached once more, with the hours behind it.\n\nThanks, Mira",
      [INVOICE, HOURS, CONTRACT, FOOTAGE],
    ),
  ],
  story: [youAsked("Chase Bright Films for invoice 214 until they pay.")],
});

const ANSWERS = file("survey-answers.csv", "text/csv", {
  can_leave_out: false,
  render: "text",
  glance:
    "Statement\tWeek 0\tWeek 12\nTime for life outside work\t41%\t83%\nEnergy left on Friday\t38%\t71%\nWould go back to five days\t\t6%",
});
const REPORT = file("The four-day week, weighed", "text/plain", {
  can_leave_out: false,
  render: "text",
  artifact: "report",
});
const CHART = file("Image.png", "image/png", {
  can_leave_out: false,
  render: "image",
  size_bytes: 412_000,
});

/** The one the user crossed out. */
export const LEFT_OUT = FOOTAGE.id;

/** The same deck on every letter of a round, each to be left out by itself. */
export const DECK = () =>
  file("deck-seed-round.pdf", "application/pdf", { pages: 12, render: "pdf" });

/** What GAIA made, to be looked at. */
export const MADE_FILES = asks("Should we keep the four-day week?", {
  kind: "read",
  happened: "I read the pilot's numbers and all 44 answers.",
  prompt: "Take a look?",
  result:
    "Keep it, with a rota so that support is there on Fridays. Everything behind that is in the report.",
  files: [REPORT, ANSWERS, CHART],
  story: [youAsked("Weigh whether we should keep the four-day week.")],
});

export const PICTURES: Readonly<Record<string, string[]>> = {
  [INVOICE.id]: INVOICE_PAGES,
  [CHART.id]: ["/images/whats-new-fallback.png"],
};

const asCsv = ({ glance }: AskFile) => (glance ?? "").replaceAll("\t", ",");

/** What is in a file, for those that are read whole. */
export const WHOLE: Readonly<Record<string, string>> = {
  [REPORT.id]: ARTIFACT_SAMPLES.report,
  [HOURS.id]: asCsv(HOURS),
  [ANSWERS.id]: asCsv(ANSWERS),
  [INVOICE.id]: "",
};

/** Every kind of file on one ask, to be pressed. */
export const EVERY_KIND: AskFile[] = [
  INVOICE,
  HOURS,
  CONTRACT,
  FOOTAGE,
  REPORT,
  CHART,
];
