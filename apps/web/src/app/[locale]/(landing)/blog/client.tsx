"use client";

import Image from "next/image";
import Link from "next/link";
import { useEffect } from "react";
import type { Article, BreadcrumbList, WithContext } from "schema-dts";

import JsonLd from "@/components/seo/JsonLd";
import { PageBreadcrumbs } from "@/components/seo/PageBreadcrumbs";
import { GrainOverlay } from "@/components/ui/GrainOverlay";
import { BlogCard } from "@/features/blog/components/BlogCard";
import BlogMetadata from "@/features/blog/components/BlogMetadata";
import MarkdownWrapper from "@/features/blog/components/MarkdownWrapper";
import TableOfContents from "@/features/blog/components/TableOfContents";
import { parseHeadings } from "@/features/blog/utils/parseHeadings";
import SearchedImageDialog from "@/features/chat/components/bubbles/bot/SearchedImageDialog";
import FinalSection from "@/features/landing/components/sections/FinalSection";
import { track } from "@/lib/analytics";
import type { BlogContentPost, BlogPostMeta } from "@/lib/blog";

// The hero spans the max-w-3xl header column (768px) minus its px-5 padding.
const BLOG_HERO_IMAGE_SIZES = "(max-width: 768px) 100vw, 728px";

interface BlogPostClientProps {
  blog: BlogContentPost;
  suggestedPosts: BlogPostMeta[];
  structuredData: WithContext<Article>;
  breadcrumbSchema: WithContext<BreadcrumbList>;
}

export default function BlogPostClient({
  blog,
  suggestedPosts,
  structuredData,
  breadcrumbSchema,
}: BlogPostClientProps) {
  useEffect(() => {
    if (!blog) return;
    track("blog:article_viewed", {
      slug: blog.slug,
    });
  }, [blog]);

  if (!blog) {
    return (
      <div className="flex h-screen items-center justify-center text-base font-medium text-zinc-400">
        Blog post not found.
      </div>
    );
  }

  const headings = parseHeadings(blog.content);

  return (
    <>
      <JsonLd data={[structuredData, breadcrumbSchema]} />
      <SearchedImageDialog />
      <div className="min-h-screen w-full pt-28">
        {/* Centered header */}
        <div className="mx-auto mb-10 flex max-w-3xl flex-col items-center space-y-10 px-5">
          <PageBreadcrumbs
            className="flex w-full justify-center"
            items={[{ label: "Blog", href: "/blog" }, { label: blog.category }]}
          />

          {blog.image && (
            <div className="relative w-full">
              <Image
                src={blog.image}
                alt={blog.title}
                width={1920}
                height={1080}
                priority
                fetchPriority="high"
                sizes={BLOG_HERO_IMAGE_SIZES}
                className="w-full rounded-2xl bg-zinc-900 object-cover"
              />
              <GrainOverlay className="rounded-2xl" />
            </div>
          )}

          <h1 className="text-center text-4xl font-medium tracking-tight sm:text-5xl">
            {blog.title}
          </h1>

          <BlogMetadata
            authors={blog.authors}
            date={blog.date}
            updated={blog.updated}
          />
        </div>

        {/* Three columns so the article sits on the page's centre line and the TOC beside it */}
        <div className="mx-auto grid w-full max-w-7xl grid-cols-1 gap-16 px-5 xl:grid-cols-[minmax(0,1fr)_minmax(0,48rem)_minmax(0,1fr)]">
          <article className="mx-auto w-full max-w-3xl xl:col-start-2">
            <MarkdownWrapper content={blog.content} />
            <BlogMetadata
              authors={blog.authors}
              date={blog.date}
              updated={blog.updated}
              className="my-10 border-t border-zinc-800 pt-10"
            />
          </article>

          {headings.length > 0 && (
            <aside className="hidden xl:col-start-3 xl:block">
              <TableOfContents headings={headings} />
            </aside>
          )}
        </div>

        {/* Suggested Posts Section */}
        {suggestedPosts.length > 0 && (
          <div className="mx-auto max-w-5xl px-5 my-16">
            <div className="mb-8 flex flex-wrap items-baseline justify-between gap-x-6 gap-y-2">
              <h2 className="text-2xl font-medium">Suggested Posts</h2>
              <Link
                href="/blog"
                className="text-sm text-zinc-400 underline underline-offset-2 hover:text-zinc-200"
              >
                All posts
              </Link>
            </div>
            <div className="grid grid-cols-1 gap-6 md:grid-cols-3">
              {suggestedPosts.map((post) => (
                <BlogCard
                  key={post.slug}
                  blog={post}
                  variant="small"
                  titleAs="h3"
                />
              ))}
            </div>
          </div>
        )}
      </div>

      {/* Final Section */}
      <FinalSection />
    </>
  );
}
