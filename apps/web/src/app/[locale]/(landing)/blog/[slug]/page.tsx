import type { BlogDetailProps } from "@heygaia/effect-ui/pages/marketing/BlogDetailPage";
import type { Metadata } from "next";
import { notFound } from "next/navigation";

import BlogPostClient from "@/app/[locale]/(landing)/blog/client";
import { EffectMarketingBlogDetailBranch } from "@/components/effect/EffectMarketingBranch";
import { EFFECT_UI_ENABLED } from "@/config/effectUi";
import type { BlogPostMeta } from "@/lib/blog";
import {
  blogLastModified,
  getAllBlogPosts,
  getAllBlogSlugs,
  getBlogPost,
} from "@/lib/blog";
import { circularNeighbours } from "@/lib/circularNeighbours";
import { getImageDimensions } from "@/lib/imageDimensions";
import { prerenderedMarketingParams } from "@/lib/selfhost";
import {
  generateArticleSchema,
  generateBreadcrumbSchema,
  siteConfig,
} from "@/lib/seo";
import { generateBlogMetadata } from "@/utils/seoUtils";

interface PageProps {
  params: Promise<{ readonly slug: string }>;
  searchParams?: Promise<{ effect?: string }>;
}

export const revalidate = 3600;

/** The next three posts in listing order, wrapping: every post is suggested by three others, the oldest included. */
const SUGGESTED_POST_OFFSETS = [1, 2, 3] as const;

export const dynamicParams = true;

const API_BASE_URL = process.env.NEXT_PUBLIC_API_BASE_URL ?? "/api/v1/";

/** Matches `![alt](src "title")` in a post's markdown, the only inline image form the renderer emits. */
const MARKDOWN_IMAGE = /!\[[^\]]*\]\(\s*([^)\s]+)/g;

/**
 * The Effect branch's inline-image sizes: `MarkdownWrapper` calls
 * `getImageDimensions` per image while rendering, and that map lives in the web
 * app, so the route resolves the same values for the same sources.
 */
const inlineImageDimensions = (
  content: string,
): BlogDetailProps["imageDimensions"] => {
  const sizes: Record<string, { width: number; height: number }> = {};
  for (const match of content.matchAll(MARKDOWN_IMAGE)) {
    const src = match[1];
    if (src !== undefined && sizes[src] === undefined) {
      sizes[src] = getImageDimensions(src);
    }
  }
  return sizes;
};

async function allStaticParams() {
  const slugs = await getAllBlogSlugs();
  return slugs.map((slug) => ({
    slug,
  }));
}

export function generateStaticParams() {
  return prerenderedMarketingParams(allStaticParams);
}

export async function generateMetadata({
  params,
}: PageProps): Promise<Metadata> {
  const { slug } = await params;

  try {
    const blog = await getBlogPost(slug);
    if (!blog) {
      return {
        title: "Blog Post Not Found",
        description: "The requested blog post could not be found.",
      };
    }

    const metadata = generateBlogMetadata(blog);
    return metadata;
  } catch {
    return {
      title: "Blog Post Not Found",
      description: "The requested blog post could not be found.",
    };
  }
}

export default async function BlogPostPage({
  params,
  searchParams,
}: PageProps) {
  const { slug } = await params;

  // Fetch blog post and all posts in parallel - they are independent
  const [blog, allBlogs, { effect }] = await Promise.all([
    getBlogPost(slug),
    getAllBlogPosts(false),
    searchParams ?? Promise.resolve<{ effect?: string }>({}),
  ]);

  if (!blog) {
    notFound();
  }

  // Content is stripped before the RSC→client boundary: BlogCard only needs metadata.
  const suggestedPosts: BlogPostMeta[] = circularNeighbours(
    allBlogs,
    allBlogs.findIndex((post) => post.slug === slug),
    SUGGESTED_POST_OFFSETS,
  ).map(({ content: _content, ...meta }) => meta);

  // Generate structured data for SEO
  const articleSchema = generateArticleSchema(
    blog.title,
    blog.content.slice(0, 160),
    `${siteConfig.url}/blog/${slug}`,
    blog.image,
    blog.date,
    blogLastModified(blog),
    blog.authors.map((author) => ({
      name: author.name,
      jobTitle: author.role,
      url: author.linkedin,
      sameAs: [author.linkedin, author.twitter, author.github],
    })),
    blog.category,
  );
  const breadcrumbSchema = generateBreadcrumbSchema([
    { name: "Home", url: siteConfig.url },
    { name: "Blog", url: `${siteConfig.url}/blog` },
    { name: blog.category, url: `${siteConfig.url}/blog` },
    { name: blog.title, url: `${siteConfig.url}/blog/${slug}` },
  ]);

  // The Effect branch's props, derived from the same post the React branch
  // renders: the article, its suggested neighbours and the inline image sizes.
  const detailContent: BlogDetailProps = {
    blog: {
      slug: blog.slug,
      title: blog.title,
      date: blog.date,
      updated: blog.updated,
      authors: blog.authors.map((author) => ({
        name: author.name,
        role: author.role,
        avatar: author.avatar,
        linkedin: author.linkedin,
        twitter: author.twitter,
        github: author.github,
      })),
      category: blog.category,
      image: blog.image,
      content: blog.content,
    },
    suggestedPosts: suggestedPosts.map((post) => {
      const image = post.image ? getImageDimensions(post.image) : null;

      return {
        slug: post.slug,
        title: post.title,
        date: post.date,
        category: post.category,
        image: post.image,
        imageWidth: image?.width ?? 0,
        imageHeight: image?.height ?? 0,
        featured: post.featured === true,
        authors: post.authors.map(({ name, role, avatar }) => ({
          name,
          role,
          avatar,
        })),
      };
    }),
    imageDimensions: inlineImageDimensions(blog.content),
    shareUrl: `${siteConfig.url}/blog/${slug}`,
  };

  return effect === "1" && EFFECT_UI_ENABLED ? (
    <EffectMarketingBlogDetailBranch
      apiBaseUrl={API_BASE_URL}
      content={detailContent}
    />
  ) : (
    <BlogPostClient
      blog={blog}
      suggestedPosts={suggestedPosts}
      structuredData={articleSchema}
      breadcrumbSchema={breadcrumbSchema}
    />
  );
}
