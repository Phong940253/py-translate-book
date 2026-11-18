# WebUI (React)

React + Vite + TypeScript + Tailwind UI served by the existing Flask app on the
official **port 5000**. Flask serves only JSON and the app shell; every screen
is a client route.

## Build and run

```powershell
cd frontend
npm install
npm run build

cd ..
python -m webui.app
```

Open <http://127.0.0.1:5000/>.

The Vite build output goes to `webui/static/app/` and is git-ignored; run
`npm run build` after frontend changes so Flask serves the latest bundle. If the
bundle is missing, `/` returns a clear 503 with the build command.

## Development

```powershell
cd frontend
npm run dev
```

The dev server listens on <http://127.0.0.1:5173/> and proxies `/api`,
`/set-lang`, `/books`, `/read`, and `/static` to port 5000.

## Scope

- Dashboard, library, music/BGM, settings, and the reader at `/read`.
- BGM import uses `yt-dlp`; `ffmpeg` must be on `PATH` for MP3 conversion.
- Reader TTS/read-aloud runs in React: `/api/tts/stream` audio is preloaded a
  few paragraphs ahead (`useReaderTts`) so playback does not stall between
  paragraphs.
