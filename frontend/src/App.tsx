import { useEffect } from "react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { BrowserRouter, Link, Route, Routes } from "react-router-dom";
import { AppShell } from "./components/AppShell";
import { JobPill } from "./components/JobPill";
import { OfflinePill } from "./components/OfflinePill";
import { AdvancedConfigPage } from "./features/config/AdvancedConfigPage";
import { ConfigSettingsPage } from "./features/config/ConfigSettingsPage";
import { KeysPage } from "./features/config/KeysPage";
import { DashboardPage } from "./features/dashboard/DashboardPage";
import { IllustrationsPage } from "./features/illustrations/IllustrationsPage";
import { JobPage } from "./features/jobs/JobPage";
import { JobsPage } from "./features/jobs/JobsPage";
import { NewJobPage } from "./features/jobs/NewJobPage";
import { LibraryPage } from "./features/library/LibraryPage";
import { MusicPage } from "./features/music/MusicPage";
import { MusicPlayer } from "./features/music/MusicPlayer";
import { ReaderPage } from "./features/reader/ReaderPage";
import { SettingsPage } from "./features/settings/SettingsPage";
import { StatisticsPage } from "./features/statistics/StatisticsPage";
import { ThemeProvider } from "./lib/theme";
import { LanguageProvider } from "./lib/language";
import { JobWatchProvider } from "./lib/jobWatch";
import { ToastProvider } from "./lib/toast";

const queryClient = new QueryClient({
  defaultOptions: {
    queries: {
      staleTime: 20_000,
      retry: 1,
    },
  },
});

function NotFound() {
  return (
    <div className="card p-10 text-center">
      <p className="label">404</p>
      <h1 className="mt-2 text-2xl font-bold text-ink">Không tìm thấy trang</h1>
      <Link to="/" className="btn btn-primary mt-5">Về tổng quan</Link>
    </div>
  );
}

export default function App() {
  return (
    <QueryClientProvider client={queryClient}>
      <LanguageProvider>
        <ThemeProvider>
          <ToastProvider>
            <BrowserRouter>
              <JobWatchProvider>
                <OfflinePill />
                <JobPill />
                <Routes>
                  <Route element={<AppShell />}>
                    <Route index element={<DashboardPage />} />
                    <Route path="jobs" element={<JobsPage />} />
                    <Route path="jobs/new" element={<NewJobPage />} />
                    <Route path="jobs/:id" element={<JobPage />} />
                    <Route path="library" element={<LibraryPage />} />
                    <Route path="illustrations" element={<IllustrationsPage />} />
                    <Route path="music" element={<MusicPage />} />
                    <Route path="keys" element={<KeysPage />} />
                    <Route path="config/settings" element={<ConfigSettingsPage />} />
                    <Route path="config" element={<AdvancedConfigPage />} />
                    <Route path="settings" element={<SettingsPage />} />
                    <Route path="statistics" element={<StatisticsPage />} />
                    <Route path="*" element={<NotFound />} />
                  </Route>
                  <Route path="read" element={<ReaderPage />} />
                </Routes>
                <MusicPlayer />
              </JobWatchProvider>
            </BrowserRouter>
          </ToastProvider>
        </ThemeProvider>
      </LanguageProvider>
    </QueryClientProvider>
  );
}
