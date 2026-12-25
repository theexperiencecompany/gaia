"use client";

import dynamic from "next/dynamic";

// Next loads this file's code with every page, so the 404 page itself loads only where it shows.
const PageNotFound = dynamic(() =>
  import("@/features/not-found/components/NotFoundDocument").then(
    (module) => module.NotFoundDocument,
  ),
);

export default PageNotFound;
