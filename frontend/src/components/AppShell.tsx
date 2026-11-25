import { useState } from "react";
import type { LucideIcon } from "lucide-react";
import { Link, NavLink, Outlet } from "react-router-dom";
import * as Dialog from "@radix-ui/react-dialog";
import {
  BookMarked,
  BookOpen,
  Ellipsis,
  FileCode2,
  Image as ImageIcon,
  KeyRound,
  LayoutDashboard,
  LibraryBig,
  ListChecks,
  Mic,
  Music2,
  PlusCircle,
  Settings2,
  SunMoon,
  ChartNoAxesCombined,
  X,
} from "lucide-react";
import { cn } from "../lib/cn";
import { copy } from "../lib/copy";
import { readerHref } from "../lib/lastBook";
import { useTheme } from "../lib/theme";
import { useSession } from "../features/auth/useSession";
import { apiBase } from "../lib/apiBase.mjs";
import { t } from "../lib/i18n";

type NavItemDef = {
  to: string;
  label: string;
  icon: LucideIcon;
  end?: boolean;
};

const primaryNav: NavItemDef[] = [
  { to: "/", label: copy.nav.dashboard, icon: LayoutDashboard, end: true },
  { to: "/jobs/new", label: copy.nav.newJob, icon: PlusCircle },
  { to: "/library", label: copy.nav.library, icon: LibraryBig },
  { to: "/illustrations", label: copy.nav.illustrations, icon: ImageIcon },
  { to: "/music", label: copy.nav.music, icon: Music2 },
  { to: "/voices", label: copy.nav.voices, icon: Mic },
  { to: "/statistics", label: copy.nav.statistics, icon: ChartNoAxesCombined },
];

const configNav: NavItemDef[] = [
  { to: "/keys", label: copy.nav.keys, icon: KeyRound },
  { to: "/config/settings", label: copy.nav.translationSettings, icon: Settings2 },
  { to: "/config", label: copy.nav.advancedYaml, icon: FileCode2 },
  { to: "/settings", label: copy.nav.appearance, icon: Settings2 },
];

const mobileNav: NavItemDef[] = [
  { to: "/", label: copy.nav.dashboard, icon: LayoutDashboard, end: true },
  { to: "/library", label: copy.nav.library, icon: LibraryBig },
  { to: "/jobs/new", label: copy.nav.newJobShort, icon: PlusCircle },
  { to: "/music", label: copy.nav.music, icon: Music2 },
];

/**
 * Every destination the desktop sidebar has, for the phone's "Khác" sheet.
 *
 * The mobile bar only has room for four shortcuts, and before this sheet the
 * pages outside those four (illustrations had no other inbound link at all)
 * simply could not be opened on a phone.
 */
const moreNav: NavItemDef[] = [
  { to: "/jobs", label: "Tất cả job", icon: ListChecks },
  { to: "/voices", label: copy.nav.voices, icon: Mic },
  { to: "/illustrations", label: copy.nav.illustrations, icon: ImageIcon },
  { to: "/statistics", label: copy.nav.statistics, icon: ChartNoAxesCombined },
  { to: "/keys", label: copy.nav.keys, icon: KeyRound },
  { to: "/config/settings", label: copy.nav.translationSettings, icon: Settings2 },
  { to: "/config", label: copy.nav.advancedYaml, icon: FileCode2 },
  { to: "/settings", label: copy.nav.appearance, icon: Settings2 },
];

/** Destinations that belong to the owner: job queue, keys, config editors. */
const OWNER_ONLY = new Set(["/jobs", "/jobs/new", "/jobs/:id", "/illustrations", "/voices", "/keys", "/config", "/config/settings"]);

/** A reader gets the content pages; the controls belong to the owner. */
function forRole(items: NavItemDef[], isOwner: boolean): NavItemDef[] {
  return isOwner ? items : items.filter((item) => !OWNER_ONLY.has(item.to));
}

function NavItem({ item, compact = false }: { item: NavItemDef; compact?: boolean }) {
  const Icon = item.icon;
  return (
    <NavLink
      to={item.to}
      end={item.end}
      className={({ isActive }) =>
        cn(
          "focus-ring flex items-center gap-3 rounded-xl px-3 py-2.5 text-sm font-medium transition-colors",
          // Phone bar: an even column per destination, tall enough to be a
          // thumb target (48 px is the documented minimum and these used to be
          // ~34), and a label that never truncates.
          compact
            ? "min-h-12 flex-1 flex-col justify-center gap-1 rounded-lg px-1 py-1.5 text-[11px] leading-tight whitespace-nowrap"
            : "",
          isActive
            ? "bg-accent-soft text-accent"
            : "text-muted hover:bg-surface-2 hover:text-ink",
        )
      }
    >
      {({ isActive }) => (
        <>
          <Icon className={compact ? "h-5 w-5" : "h-[18px] w-[18px]"} aria-hidden="true" />
          <span className={cn(compact ? "max-w-full" : "", isActive && compact ? "font-semibold" : "")}>{item.label}</span>
        </>
      )}
    </NavLink>
  );
}

function MoreSheet({ open, onOpenChange, isOwner }: { open: boolean; onOpenChange: (open: boolean) => void; isOwner: boolean }) {
  const { theme, cycleTheme } = useTheme();
  return (
    <Dialog.Root open={open} onOpenChange={onOpenChange}>
      <Dialog.Portal>
        <Dialog.Overlay className="fixed inset-0 z-40 bg-black/60 backdrop-blur-sm md:hidden" />
        <Dialog.Content
          data-testid="more-sheet"
          className="fixed inset-x-0 bottom-0 z-50 max-h-[85dvh] overflow-y-auto rounded-t-2xl border-t border-line bg-surface p-4 pb-[calc(1rem+var(--safe-bottom))] shadow-dialog md:hidden"
        >
          <div className="mb-3 flex items-center justify-between">
            <Dialog.Title className="text-sm font-bold text-ink">{t("Đi tới")}</Dialog.Title>
            <Dialog.Close asChild>
              <button type="button" className="focus-ring flex h-10 w-10 items-center justify-center rounded-xl text-muted hover:bg-surface-2" aria-label={t("Đóng")}>
                <X className="h-5 w-5" />
              </button>
            </Dialog.Close>
          </div>
          <nav className="grid grid-cols-2 gap-2" aria-label={t("Điều hướng khác")}>
            {forRole(moreNav, isOwner).map((item) => (
              <Dialog.Close asChild key={item.to}>
                <NavLink
                  to={item.to}
                  className={({ isActive }) =>
                    cn(
                      "focus-ring flex min-h-11 items-center gap-3 rounded-xl border border-line px-3 py-2 text-sm font-medium",
                      isActive ? "border-accent/40 bg-accent-soft text-accent" : "text-muted hover:bg-surface-2 hover:text-ink",
                    )
                  }
                >
                  <item.icon className="h-4 w-4 shrink-0" />
                  <span className="truncate">{t(item.label)}</span>
                </NavLink>
              </Dialog.Close>
            ))}
          </nav>
          <div className="mt-3 grid grid-cols-2 gap-2">
            <Dialog.Close asChild>
              <Link to={readerHref()} className="focus-ring flex min-h-11 items-center gap-3 rounded-xl border border-line px-3 py-2 text-sm font-medium text-muted">
                <BookMarked className="h-4 w-4 shrink-0 text-accent" /> <span className="truncate">{copy.sidebar.reader}</span>
              </Link>
            </Dialog.Close>
            <button
              type="button"
              onClick={cycleTheme}
              className="focus-ring flex min-h-11 items-center gap-3 rounded-xl border border-line px-3 py-2 text-sm font-medium text-muted"
            >
              <SunMoon className="h-4 w-4 shrink-0" /> <span className="truncate">{copy.sidebar.theme}</span>
              <span className="ml-auto rounded-md bg-surface-2 px-1.5 py-0.5 text-xs uppercase text-faint">{theme}</span>
            </button>
          </div>
        </Dialog.Content>
      </Dialog.Portal>
    </Dialog.Root>
  );
}

/** Where this build talks to: the same origin, or the address typed in
 * Settings (the Android app ships its own assets, so there is no server of its
 * own to name). */
function serverLabel(): string {
  const base = apiBase();
  if (base) return base.replace(/^https?:\/\//, "");
  return window.location.host || `port ${window.location.port}`;
}

export function AppShell() {
  const { theme, cycleTheme } = useTheme();
  const [moreOpen, setMoreOpen] = useState(false);
  // Readers get the library, the reader and their statistics; the controls are
  // the owner's. The server refuses the writes either way — this only keeps a
  // reader from walking into dead ends.
  const { isOwner } = useSession();

  return (
    <div className="min-h-dvh bg-bg text-ink">
      <a
        href="#main"
        className="sr-only focus:not-sr-only focus:fixed focus:left-4 focus:top-4 focus:z-50 focus:rounded-lg focus:bg-accent focus:px-4 focus:py-2 focus:text-sm focus:font-semibold focus:text-accent-ink"
      >
        {t("Tới nội dung")}
      </a>
      <aside className="fixed inset-y-0 left-0 z-30 hidden w-64 flex-col overflow-y-auto border-r border-line bg-surface/80 px-4 py-5 backdrop-blur md:flex">
        <div className="flex items-center gap-3 px-2">
          <span className="flex h-10 w-10 items-center justify-center rounded-xl bg-accent text-accent-ink shadow-lg shadow-accent/20">
            <BookOpen className="h-5 w-5" />
          </span>
          <div className="min-w-0">
            <div className="truncate text-sm font-bold tracking-tight text-ink">{copy.appName}</div>
            <div className="text-xs font-medium uppercase tracking-[0.16em] text-faint">{copy.appSub}</div>
          </div>
        </div>

        <nav className="mt-7 space-y-1" aria-label={t("Điều hướng chính")}>
          {forRole(primaryNav, isOwner).map((item) => <NavItem key={item.to} item={item} />)}
        </nav>

        <div className="mt-7">
          <p className="px-3 text-xs font-semibold uppercase tracking-[0.16em] text-faint">Cấu hình</p>
          <nav className="mt-2 space-y-1" aria-label="Cấu hình">
            {forRole(configNav, isOwner).map((item) => <NavItem key={item.to} item={item} />)}
          </nav>
        </div>

        <div className="mt-auto space-y-3 pt-8">
          <Link
            to={readerHref()}
            className="focus-ring flex items-center gap-3 rounded-xl border border-line bg-surface-2 px-3 py-2.5 text-sm text-muted transition hover:border-line-strong hover:text-ink"
          >
            <BookMarked className="h-[18px] w-[18px] text-accent" />
            <span className="min-w-0">
              <span className="block font-medium">{copy.sidebar.reader}</span>
              <span className="block truncate text-xs text-faint">TTS, tìm kiếm &amp; ghi chú</span>
            </span>
          </Link>
          <button
            type="button"
            onClick={cycleTheme}
            className="focus-ring flex w-full items-center justify-between rounded-xl px-3 py-2 text-sm text-muted hover:bg-surface-2 hover:text-ink"
          >
            <span className="flex items-center gap-3"><SunMoon className="h-[18px] w-[18px]" /> {copy.sidebar.theme}</span>
            <span className="rounded-md bg-surface-2 px-2 py-0.5 text-xs uppercase text-faint">{theme}</span>
          </button>
          <p className="px-3 text-xs leading-5 text-faint">Translate Book Manager · {serverLabel()}</p>
        </div>
      </aside>

      <header className="sticky top-0 z-20 flex h-14 items-center gap-3 border-b border-line bg-bg/90 px-4 backdrop-blur md:hidden">
        <span className="flex h-9 w-9 items-center justify-center rounded-xl bg-accent text-accent-ink">
          <BookOpen className="h-[18px] w-[18px]" />
        </span>
        <div className="min-w-0 flex-1">
          <div className="truncate text-sm font-bold text-ink">{copy.appName}</div>
          <div className="text-xs uppercase tracking-[0.16em] text-faint">{copy.appSub}</div>
        </div>
        <button
          type="button"
          onClick={cycleTheme}
          className="focus-ring flex h-10 w-10 items-center justify-center rounded-xl text-muted hover:bg-surface-2 hover:text-ink"
          aria-label={copy.sidebar.theme}
        >
          <SunMoon className="h-5 w-5" />
        </button>
      </header>

      <main id="main" className="min-h-dvh w-full md:pl-64">
        <div className="mx-auto w-full max-w-[1240px] px-4 pb-40 pt-6 sm:px-6 md:px-8 md:pb-28 md:pt-8">
          <Outlet />
        </div>
      </main>

      <nav
        data-testid="mobile-nav"
        className="fixed inset-x-0 bottom-0 z-30 border-t border-line bg-surface/95 pb-[var(--safe-bottom)] backdrop-blur md:hidden"
        aria-label={t("Điều hướng di động")}
      >
        {/* Even columns for however many destinations this role has: the grid
            was hard-coded to five, so a reader (who loses three owner-only
            pages) got a bar with the last two slots empty. */}
        <div className="flex items-stretch gap-0.5 px-1.5 py-1.5">
          {forRole(mobileNav, isOwner).map((item) => <NavItem key={item.to} item={item} compact />)}
          <button
            type="button"
            onClick={() => setMoreOpen(true)}
            data-testid="mobile-more"
            className="focus-ring flex min-h-12 flex-1 flex-col items-center justify-center gap-1 rounded-lg px-1 py-1.5 text-[11px] font-medium leading-tight whitespace-nowrap text-muted hover:bg-surface-2 hover:text-ink"
          >
            <Ellipsis className="h-5 w-5" aria-hidden="true" />
            <span>{t("Khác")}</span>
          </button>
        </div>
      </nav>
      <MoreSheet open={moreOpen} onOpenChange={setMoreOpen} isOwner={isOwner} />
    </div>
  );
}
