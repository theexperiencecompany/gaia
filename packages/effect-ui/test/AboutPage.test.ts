import { MarkdownParser } from "@effect/ui/html";
import { HtmlLocator, HtmlScene } from "@effect/ui/html/testing";
import { Locator, Story } from "@effect/ui/testing";
import { assert, it } from "@effect/vitest";
import { Effect } from "effect";
import { AboutPageNoDeps } from "../src/pages/marketing/AboutPage";
import {
  ABOUT_AUTHORS,
  ABOUT_CONTENT,
} from "../src/pages/marketing/aboutContent";

/**
 * The page is static: the copy and the founders live in the module, so the
 * tests below pin the Model, the parsed Markdown and the resting DOM the
 * pixel gate compares against the React route.
 */

it("the Markdown copy parses into the blocks the React page renders", () => {
  const { blocks } = MarkdownParser.parseMarkdown(ABOUT_CONTENT);

  assert.strictEqual(
    blocks.filter((block) => block._tag === "Heading").length,
    5,
  );
  assert.strictEqual(
    blocks.filter((block) => block._tag === "Paragraph").length,
    28,
  );
  assert.deepStrictEqual(blocks[0], {
    _tag: "Heading",
    level: 2,
    content: [{ _tag: "Text", value: "Every Human Deserves a Jarvis" }],
  });
});

it.effect("the page starts on its empty Model and asks for nothing", () =>
  Effect.gen(function* () {
    const story = yield* Story.make(AboutPageNoDeps, {});

    assert.deepStrictEqual(story.model, {});
    assert.deepStrictEqual(story.queryInfo, []);
  }),
);

it.effect(
  "resting render: the headings, logos and prose are the about page",
  () =>
    Effect.gen(function* () {
      const scene = yield* HtmlScene.make(AboutPageNoDeps, {});
      scene.given({});

      scene
        .expect(
          Locator.attr(
            "class",
            "flex min-h-screen w-screen justify-center bg-black px-6 py-28",
          ),
        )
        .toExist();
      scene.expect(Locator.text("About GAIA")).toExist();

      // Two logos beside the copy, plus the same logo behind the page at 5%.
      scene
        .expect(Locator.attr("src", "/images/logos/logo.webp"))
        .toHaveCount(2);
      scene
        .expect(Locator.attr("alt", "GAIA Logo"))
        .toHaveAttribute("width", "80");
      scene
        .expect(Locator.attr("alt", "The Experience Company Logo"))
        .toHaveAttribute("src", "/images/logos/experience_logo.svg");

      scene
        .expect(
          Locator.attr("class", "prose prose-zinc dark:prose-invert max-w-2xl"),
        )
        .toExist();
      scene.expect(Locator.tag("h2")).toHaveCount(5);
      scene
        .expect(Locator.text("Every Human Deserves a Jarvis"))
        .toHaveText("Every Human Deserves a Jarvis");
      scene
        .expect(Locator.text("This is not science fiction. This is GAIA."))
        .toExist();
      scene.expect(Locator.tag("strong")).toHaveCount(5);
      scene
        .expect(Locator.text("Deep Integration"))
        .toHaveAttribute("class", "font-semibold text-foreground");
    }),
);

it.effect("resting render: the founders' avatars and the sign-up link", () =>
  Effect.gen(function* () {
    const scene = yield* HtmlScene.make(AboutPageNoDeps, {});
    scene.given({});

    for (const author of ABOUT_AUTHORS) {
      scene
        .expect(Locator.attr("alt", `${author.name}, ${author.role}`))
        .toHaveAttribute("src", author.avatar);
    }
    scene.expect(Locator.text("Founders, The Experience Company")).toExist();

    scene
      .expect(HtmlLocator.role("link", { name: "Sign Up" }))
      .toHaveAttribute("href", "/signup");
    scene.expect(Locator.tag("button")).toHaveText("Sign Up");
  }),
);
