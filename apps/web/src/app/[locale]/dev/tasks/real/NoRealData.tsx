import { NO_DATA_LINE } from "./realData";

/** What both real-data pages say when there is nothing to read. */
export default function NoRealData() {
  return (
    <div className="dark flex h-full w-full bg-primary-bg px-5 pt-16 text-zinc-100">
      <p className="mx-auto w-full max-w-[46rem] px-2 text-[15px] leading-6 text-zinc-400">
        {NO_DATA_LINE}
      </p>
    </div>
  );
}
