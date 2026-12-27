import test from "node:test";
import assert from "node:assert/strict";
import { chromium } from "playwright";

const baseUrl = process.env.E2E_BASE_URL || "http://127.0.0.1:5000";

async function runAudioLinesScenario(t, viewport, label) {
  const browser = await chromium.launch({ headless: true });
  t.after(() => browser.close());
  const page = await browser.newPage({ viewport });

  await page.addInitScript(() => {
    window.__bgmAudioTest = { contexts: [] };
    const NativeAudioContext = window.AudioContext;
    if (!NativeAudioContext) return;
    window.AudioContext = class extends NativeAudioContext {
      constructor(...args) {
        super(...args);
        const record = { context: this, sources: [], gains: [] };
        window.__bgmAudioTest.contexts.push(record);
        const wrap = (node) => {
          const connect = node.connect.bind(node);
          node.__testConnections = [];
          node.connect = (destination) => {
            node.__testConnections.push(destination);
            return connect(destination);
          };
          return node;
        };
        const sourceFactory = this.createMediaElementSource.bind(this);
        const gainFactory = this.createGain.bind(this);
        this.createMediaElementSource = (audio) => {
          const node = wrap(sourceFactory(audio));
          record.sources.push(node);
          return node;
        };
        this.createGain = () => {
          const node = wrap(gainFactory());
          const analyser = this.createAnalyser();
          analyser.fftSize = 2048;
          node.__testAnalyser = analyser;
          const nativeConnect = node.connect.bind(node);
          node.connect = (destination) => {
            node.__testConnections.push(destination);
            nativeConnect(analyser);
            analyser.connect(destination);
            return analyser;
          };
          record.gains.push(node);
          return node;
        };
      }
    };
  });

  await page.goto(`${baseUrl}/music`);
  const modeButton = page.getByRole("button", { name: "Phát nền tương thích" });
  await modeButton.waitFor();
  const modeButtonBox = await modeButton.boundingBox();
  const layout = await page.evaluate(() => ({
    viewport: window.innerWidth,
    scrollWidth: document.documentElement.scrollWidth,
  }));
  assert.ok(layout.scrollWidth <= layout.viewport, `${label}: horizontal overflow`);
  assert.ok(modeButtonBox && modeButtonBox.x + modeButtonBox.width <= layout.viewport, `${label}: mode button overflows viewport`);
  const playButton = page.locator('button[aria-label="Phát"]:visible').last();
  await playButton.click();
  await page.waitForFunction(() => {
    const audio = document.querySelector("audio");
    return audio && !audio.paused && audio.readyState >= 3;
  });

  const before = await page.locator("audio").evaluate((audio) => audio.currentTime);
  await modeButton.click();
  await page.waitForTimeout(300);

  const state = await page.evaluate(async () => {
    const audio = document.querySelector("audio");
    const record = window.__bgmAudioTest.contexts.at(-1);
    const analyser = record?.gains[0]?.__testAnalyser;
    const readings = [];
    for (let i = 0; i < 10; i += 1) {
      const samples = new Float32Array(analyser?.fftSize || 2048);
      analyser?.getFloatTimeDomainData(samples);
      readings.push({
        rms: Math.sqrt(samples.reduce((sum, sample) => sum + sample * sample, 0) / samples.length),
        peak: samples.reduce((max, sample) => Math.max(max, Math.abs(sample)), 0),
      });
      await new Promise((resolve) => setTimeout(resolve, 50));
    }
    return {
      paused: audio.paused,
      muted: audio.muted,
      nativeVolume: audio.volume,
      currentTime: audio.currentTime,
      mode: JSON.parse(localStorage.getItem("v2.bgm")).state.backgroundMode,
      contextState: record?.context.state,
      sourceToGain: record?.sources[0]?.__testConnections.includes(record.gains[0]),
      gainToDestination: record?.gains[0]?.__testAnalyser?.numberOfOutputs > 0,
      maxRms: Math.max(...readings.map((reading) => reading.rms)),
      maxPeak: Math.max(...readings.map((reading) => reading.peak)),
    };
  });

  assert.equal(state.mode, true);
  assert.equal(state.paused, false);
  assert.equal(state.muted, false);
  assert.equal(state.nativeVolume, 1);
  assert.ok(state.currentTime > before);
  assert.equal(state.contextState, "running");
  assert.equal(state.sourceToGain, true);
  assert.equal(state.gainToDestination, true);
  assert.ok(state.maxRms > 0.001, `${label}: BGM RMS is silent (${state.maxRms})`);
  assert.ok(state.maxPeak > 0.01, `${label}: BGM peak is silent (${state.maxPeak})`);

  await modeButton.click();
  await modeButton.click();
  const reenabled = await page.evaluate(() => ({
    mode: JSON.parse(localStorage.getItem("v2.bgm")).state.backgroundMode,
    paused: document.querySelector("audio").paused,
  }));
  assert.deepEqual(reenabled, { mode: true, paused: false });
}

test("AudioLines uses the real Web Audio graph without falling back on desktop", async (t) => {
  await runAudioLinesScenario(t, { width: 1280, height: 900 }, "desktop");
});

test("AudioLines uses the real Web Audio graph without falling back on mobile responsive layout", async (t) => {
  await runAudioLinesScenario(t, { width: 390, height: 844 }, "mobile");
});

test("mobile starts with AudioLines already enabled and still emits audio", async (t) => {
  const browser = await chromium.launch({ headless: true });
  t.after(() => browser.close());
  const page = await browser.newPage({ viewport: { width: 390, height: 844 } });
  // Any track this server has: a fixed id only exists in one music folder.
  const { tracks } = await (await fetch(`${baseUrl}/api/music`)).json();
  assert.ok(tracks?.length, "this test needs a server with at least one track");
  await page.addInitScript((currentId) => {
    localStorage.setItem("v2.bgm", JSON.stringify({
      state: {
        currentId,
        volume: 0.28,
        loop: "all",
        shuffle: false,
        backgroundMode: true,
        positions: {},
      },
      version: 2,
    }));
  }, tracks[0].id);
  await page.goto(`${baseUrl}/music`);
  const player = page.locator('[role="progressbar"]').locator("xpath=..");
  await player.getByRole("button", { name: "Phát", exact: true }).click();
  try {
    await page.waitForFunction(() => {
      const audio = document.querySelector("audio");
      const progress = document.querySelector('[role="progressbar"]');
      return audio && progress && !audio.paused && audio.currentTime > 0 &&
        Number(progress.getAttribute("aria-valuenow")) > 0;
    }, { timeout: 5000 });
  } catch (error) {
    const diagnostic = await page.evaluate(() => ({
      audio: [...document.querySelectorAll("audio")].map((audio) => ({
        paused: audio.paused,
        currentTime: audio.currentTime,
        readyState: audio.readyState,
        volume: audio.volume,
        muted: audio.muted,
        error: audio.error?.message || null,
        src: audio.currentSrc,
      })),
      store: localStorage.getItem("v2.bgm"),
    }));
    throw new Error(`${error.message}: ${JSON.stringify(diagnostic)}`);
  }
  const result = await page.evaluate(() => ({
    paused: document.querySelector("audio").paused,
    currentTime: document.querySelector("audio").currentTime,
    progress: document.querySelector('[role="progressbar"]').getAttribute("aria-valuenow"),
    mode: JSON.parse(localStorage.getItem("v2.bgm")).state.backgroundMode,
  }));
  assert.equal(result.mode, true);
  assert.equal(result.paused, false);
  assert.ok(result.currentTime > 0);
  assert.ok(Number(result.progress) > 0);
});
