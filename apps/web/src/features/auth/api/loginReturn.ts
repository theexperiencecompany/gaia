import { NextRequest } from "next/server";
import { LOGIN_PATH, LOGIN_RETURN_PATH } from "../constants";

/** What a visit to /login can bring along, and only a page rendered for it can read. */
const RETURN_PARAMS = ["return_url", "error"];

/** The same request, for the page that reads its query when it is a /login visit that has one. */
export function withLoginReturn(request: NextRequest): NextRequest {
  const { pathname, searchParams } = request.nextUrl;
  if (pathname !== LOGIN_PATH) return request;
  if (!RETURN_PARAMS.some((name) => searchParams.has(name))) return request;
  const url = request.nextUrl.clone();
  url.pathname = LOGIN_RETURN_PATH;
  return new NextRequest(url, request);
}
