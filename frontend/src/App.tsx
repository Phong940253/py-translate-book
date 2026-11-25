import { lazy, Suspense } from "react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { BrowserRouter, Link, Route, Routes } from "react-router-dom";
import { AppShell } from "./components/AppShell";
import { JobPill } from "./components/JobPill";
import { ServerGate } from "./features/settings/ServerGate";
import { OfflinePill } from "./components/OfflinePill";
import { ThemeProvider } from "./lib/theme";
import { LanguageProvider } from "./lib/language";
import { JobWatchProvider } from "./lib/jobWatch";
import { ToastProvider } from "./lib/toast";
import { MotionProvider } from "./lib/motion";
import { t } from "./lib/i18n";

/**
 * One bundle was 670 kB of JS, so every visit — including opening the reader on
 * a phone — downloaded the job page, the config editor and the music player.
 * Routes are split now; the shell, the providers and the dashboard stay in the
 * entry chunk because they paint first.
 */
const DashboardPage = lazy(() => import("./features/dashboard/DashboardPage").then((mod) => ({ default: mod.DashboardPage })));
const JobsPage = lazy(() => import("./features/jobs/JobsPage").then((mod) => ({ default: mod.JobsPage })));
const JobPage = lazy(() => import("./features/jobs/JobPage").then((mod) => ({ default: mod.JobPage })));
const NewJobPage = lazy(() => import("./features/jobs/NewJobPage").then((mod) => ({ default: mod.NewJobPage })));
const LibraryPage = lazy(() => import("./features/library/LibraryPage").then((mod) => ({ default: mod.LibraryPage })));
const IllustrationsPage = lazy(() => import("./features/illustrations/IllustrationsPage").then((mod) => ({ default: mod.IllustrationsPage })));
const MusicPage = lazy(() => import("./features/music/MusicPage").then((mod) => ({ default: mod.MusicPage })));
const VoicesPage = lazy(() => import("./features/voices/VoicesPage").then((mod) => ({ default: mod.VoicesPage })));
const MusicPlayer = lazy(() => import("./features/music/MusicPlayer").then((mod) => ({ default: mod.MusicPlayer })));
const KeysPage = lazy(() => import("./features/config/KeysPage").then((mod) => ({ default: mod.KeysPage })));
const ConfigSettingsPage = lazy(() => import("./features/config/ConfigSettingsPage").then((mod) => ({ default: mod.ConfigSettingsPage })));
const AdvancedConfigPage = lazy(() => import("./features/config/AdvancedConfigPage").then((mod) => ({ default: mod.AdvancedConfigPage })));
const SettingsPage = lazy(() => import("./features/settings/SettingsPage").then((mod) => ({ default: mod.SettingsPage })));
const StatisticsPage = lazy(() => import("./features/statistics/StatisticsPage").then((mod) => ({ default: mod.StatisticsPage })));
const LoginPage = lazy(() => import("./features/auth/LoginPage").then((mod) => ({ default: mod.LoginPage })));
const ReaderPage = lazy(() => import("./features/reader/ReaderPage").then((mod) => ({ default: mod.ReaderPage })));

const queryClient = new QueryClient({
  defaultOptions: {
    queries: {
      staleTime: 20_000,
      retry: 1,
    },
  },
});

function PageFallback() {
  return (
    <div className="space-y-4" aria-busy="true" aria-label={t("Đang tải")}>
      <div className="h-8 w-48 animate-pulse rounded-lg bg-surface-2" />
      <div className="h-4 w-72 animate-pulse rounded bg-surface-2" />
      <div className="card h-64 animate-pulse bg-surface-2/60" />
    </div>
  );
}

function NotFound() {
  return (
    <div className="card p-10 text-center">
      <p className="label">404</p>
      <h1 className="page-title mt-2">{t("Không tìm thấy trang")}</h1>
      <Link to="/" className="btn btn-primary mt-5">{t("Về tổng quan")}</Link>
    </div>
  );
}

export default function App() {
  return (
    <QueryClientProvider client={queryClient}>
      <MotionProvider>
        <LanguageProvider>
          <ThemeProvider>
            <ToastProvider>
              <BrowserRouter>
                <ServerGate />
                <JobWatchProvider>
                  <OfflinePill />
                  <JobPill />
                  <Suspense fallback={<PageFallback />}>
                    <Routes>
                      <Route element={<AppShell />}>
                        <Route index element={<DashboardPage />} />
                        <Route path="login" element={<LoginPage />} />
                        <Route path="jobs" element={<JobsPage />} />
                        <Route path="jobs/new" element={<NewJobPage />} />
                        <Route path="jobs/:id" element={<JobPage />} />
                        <Route path="library" element={<LibraryPage />} />
                        <Route path="illustrations" element={<IllustrationsPage />} />
                        <Route path="music" element={<MusicPage />} />
                        <Route path="voices" element={<VoicesPage />} />
                        <Route path="keys" element={<KeysPage />} />
                        <Route path="config/settings" element={<ConfigSettingsPage />} />
                        <Route path="config" element={<AdvancedConfigPage />} />
                        <Route path="settings" element={<SettingsPage />} />
                        <Route path="statistics" element={<StatisticsPage />} />
                        <Route path="*" element={<NotFound />} />
                      </Route>
                      <Route path="read" element={<ReaderPage />} />
                    </Routes>
                  </Suspense>
                  <Suspense fallback={null}>
                    <MusicPlayer />
                  </Suspense>
                </JobWatchProvider>
              </BrowserRouter>
            </ToastProvider>
          </ThemeProvider>
        </LanguageProvider>
      </MotionProvider>
    </QueryClientProvider>
  );
}
