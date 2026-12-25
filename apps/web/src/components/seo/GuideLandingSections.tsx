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
        <h1 className="title-page mb-6">{guide.heading}</h1>
        <div
          className={surfaceVariants({
            size: "lg",
            className: "rounded-[2rem]",
          })}
        >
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
      <h2 className="title-section mb-4">{section.heading}</h2>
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
