import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";
import tailwindcss from "@tailwindcss/vite";

export default defineConfig({
  base: "/",
  plugins: [react(), tailwindcss()],
  build: {
    outDir: "../webui/static/app",
    emptyOutDir: true,
    sourcemap: true,
  },
  server: {
    host: "127.0.0.1",
    port: 5173,
    // Only real backend routes: /books and /read are client routes and must
    // stay inside the dev server, or the shell never renders in dev.
    proxy: {
      "/api": "http://127.0.0.1:5000",
      "/set-lang": "http://127.0.0.1:5000",
      "/download": "http://127.0.0.1:5000",
      "/images": "http://127.0.0.1:5000",
    },
  },
});
