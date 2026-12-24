import { surfaceVariants } from "@shared/cards/surface";
import { PageBreadcrumbs } from "@/components/seo/PageBreadcrumbs";
import type {
  GuideData,
  GuideSection,
} from "@/features/guides/data/guidesData.types";

export function GuideHeader({ guide }: { readonly guide: GuideData }) {
  return (
    <>
      <PageBreadcrumbs
        className="mb-8"
        items={[{ label: "Home", href: "/" }, { label: guide.breadcrumbName }]}
      />
      <header className="mb-16">
        <h1 className="mb-6 font-serif text-5xl font-normal text-ink-strong md:text-6xl">
          {guide.heading}
        </h1>
        <div className={surfaceVariants({ size: "lg" })}>
          <p className="text-xl leading-relaxed text-ink">{guide.answer}</p>
        </div>
      </header>
    </>
  );
}

export function GuideBodySection({
  section,
}: {
  readonly section: GuideSection;
}) {
  return (
    <section className="mb-16">
      <h2 className="mb-4 text-3xl font-semibold text-ink-strong">
        {section.heading}
      </h2>
      <div className="space-y-4 text-lg leading-relaxed text-ink-body">
        {section.paragraphs.map((paragraph) => (
          <p key={paragraph}>{paragraph}</p>
        ))}
      </div>
      {section.bullets && (
        <ul className="mt-6 list-disc space-y-2 pl-6 text-lg leading-relaxed text-ink-body">
          {section.bullets.map((bullet) => (
            <li key={bullet}>{bullet}</li>
          ))}
        </ul>
      )}
    </section>
  );
}
