import { cn } from "../lib/cn";

/**
 * Space reserved while data loads.
 *
 * Every skeleton must sit in the same box the real content will occupy: a
 * spinner that is replaced by a 300 px list moves everything below it, which is
 * exactly the layout shift (CLS) this exists to remove.
 */
export function Skeleton({ className }: { className?: string }) {
  return <div aria-hidden className={cn("animate-pulse rounded-md bg-surface-2/80", className)} />;
}

/** A library card's geometry: 96×144 cover, title, two meta rows, footer. */
export function LibraryCardSkeleton() {
  return (
    <div className="flex h-full min-w-0 flex-col overflow-hidden rounded-2xl border border-line bg-surface" data-testid="library-card-skeleton">
      <div className="flex min-w-0 gap-4 p-4 pb-3">
        <Skeleton className="h-36 w-24 shrink-0 rounded-xl" />
        <div className="min-w-0 flex-1">
          <Skeleton className="h-10 w-11/12" />
          <Skeleton className="mt-2 h-5 w-3/4 rounded-full" />
          <Skeleton className="mt-2 h-4 w-24" />
          <Skeleton className="mt-1 h-4 w-32" />
        </div>
      </div>
      <div className="mt-auto flex items-center gap-2 border-t border-line p-3">
        <Skeleton className="h-9 flex-1 rounded-lg" />
        <Skeleton className="h-9 w-9 rounded-lg" />
      </div>
    </div>
  );
}

/**
 * The music list while it loads: rows of exactly 65 px (a real row is a 40 px
 * control plus `py-3` and its share of the `divide-y` border), because the
 * library request lands ~200 ms after paint and a short "Đang tải…" line there
 * used to drag the player card up from y=720 to y=0 — a 0.135 layout shift on
 * a phone. Six rows also leave the player card below the fold until the list
 * has its final height, so the jump is never on screen at all.
 */
export function MusicTrackListSkeleton({ rows = 6 }: { rows?: number }) {
  return (
    <ul className="divide-y divide-line" aria-busy="true" data-testid="music-track-skeleton">
      {Array.from({ length: rows }, (_, index) => (
        <li key={index} className="flex min-w-0 items-center gap-3 px-4 py-3 sm:px-5">
          <Skeleton className="h-10 w-10 shrink-0 rounded-lg" />
          <div className="min-w-0 flex-1">
            <Skeleton className="h-4 w-1/2" />
            <Skeleton className="mt-2 h-3 w-1/3" />
          </div>
          <Skeleton className="h-9 w-9 shrink-0 rounded-lg" />
        </li>
      ))}
    </ul>
  );
}

/** One provider form row: heading, two inputs, note. */
export function ProviderCardSkeleton() {
  return (
    <div className="card space-y-4 p-5" data-testid="provider-skeleton">
      <div className="flex items-center gap-2">
        <Skeleton className="h-5 w-5 rounded-full" />
        <Skeleton className="h-5 w-32" />
        <Skeleton className="h-5 w-14 rounded-full" />
      </div>
      <div className="grid gap-4 sm:grid-cols-2">
        <Skeleton className="h-16 rounded-lg" />
        <Skeleton className="h-16 rounded-lg" />
      </div>
    </div>
  );
}
