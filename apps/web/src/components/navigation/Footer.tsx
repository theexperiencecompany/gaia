import type { SiteNavigationElement, WebPage, WithContext } from "schema-dts";
import { FooterWordmark } from "@/components/navigation/FooterWordmark";
import { FooterBar } from "@/components/navigation/footer/FooterBar";
import { FooterLinks } from "@/components/navigation/footer/FooterLinks";
import { Valley, ValleySky } from "@/components/navigation/footer/Valley";
import JsonLd from "@/components/seo/JsonLd";
import { footerSections } from "@/config/appConfig";
import { siteConfig } from "@/lib/seo";

/** The page turns into the valley's sky; GAIA's name stands behind the pines, and the links lie on glass. */
export default function Footer() {
  const navigationSchema: WithContext<SiteNavigationElement> = {
    "@context": "https://schema.org",
    "@type": "SiteNavigationElement",
    name: "Footer Navigation",
    url: siteConfig.url,
    // Single pass: skip external links while building the WebPage entries.
    hasPart: footerSections.flatMap((section) => {
      const pages: WebPage[] = [];
      for (const link of section.links) {
        if (link.external) continue;
        pages.push({
          "@type": "WebPage",
          name: link.label,
          url: `${siteConfig.url}${link.href}`,
        });
      }
      return pages;
    }),
  };

  return (
    <>
      <JsonLd data={navigationSchema} />
      <div className="relative">
        <ValleySky />
        {/* Above the blur at the bottom of the screen (z-10) and below the navbar (z-nav). */}
        {/* The room under the card is padding: a margin there falls out of the footer and leaves a strip of bare page under the valley. */}
        <footer className="relative isolate z-20 overflow-x-clip pb-3 sm:pb-6 [--above:6.75rem] [--ground:0] [--melt:15rem] sm:[--above:4.625rem] sm:[--ground:1] sm:[--melt:23rem]">
          <Valley>
            <div className="mx-auto w-[88%] max-w-[92rem] pt-36 sm:w-[89%] sm:pt-43">
              <FooterWordmark />
            </div>
          </Valley>
          <div className="on-media relative mx-3 mt-24 rounded-4xl bg-footer-glass px-6 pt-12 pb-8 backdrop-blur-2xl backdrop-saturate-150 sm:mx-6 sm:rounded-5xl sm:px-12 sm:pt-16">
            <FooterLinks />
            <FooterBar />
          </div>
        </footer>
      </div>
    </>
  );
}
