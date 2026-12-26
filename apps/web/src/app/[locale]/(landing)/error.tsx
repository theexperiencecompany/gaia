"use client";

import dynamic from "next/dynamic";

/** Next loads this file with every page it guards, so the screen itself loads only when a page fails. */
export default dynamic(() => import("@/components/shared/RouteError"));
