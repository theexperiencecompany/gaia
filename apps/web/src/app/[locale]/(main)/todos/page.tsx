import { Suspense } from "react";

import { TodoListFromUrl } from "@/features/todo/components/TodoListFromUrl";
import { TodoListSkeleton } from "@/features/todo/components/TodoListSkeleton";

/** The browser reads the filters from the URL, so the page itself prerenders. */
export default function TodosPage() {
  return (
    <Suspense fallback={<TodoListSkeleton />}>
      <TodoListFromUrl />
    </Suspense>
  );
}
