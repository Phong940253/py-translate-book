import test from "node:test";
import assert from "node:assert/strict";

class FakeNode {
  constructor() {
    this.connections = [];
    this.disconnections = [];
  }

  connect(node) {
    this.connections.push(node);
  }

  disconnect(node) {
    this.disconnections.push(node);
    if (node) this.connections = this.connections.filter((item) => item !== node);
    else this.connections = [];
  }
}

class FakeAudioContext {
  constructor() {
    this.state = "running";
    this.destination = new FakeNode();
    this.source = new FakeNode();
    this.gain = Object.assign(new FakeNode(), { gain: { value: 0 } });
    FakeAudioContext.instance = this;
  }

  createMediaElementSource(audio) {
    this.source.audio = audio;
    return this.source;
  }

  createGain() {
    return this.gain;
  }

  async resume() {
    this.state = "running";
  }

  async close() {}
}

function installBrowser({ contextState = "running", audioContext = FakeAudioContext } = {}) {
  const originalWindow = globalThis.window;
  globalThis.window = { AudioContext: audioContext };
  const originalDocument = globalThis.document;
  globalThis.document = {};
  FakeAudioContext.prototype.state = contextState;
  return () => {
    globalThis.window = originalWindow;
    globalThis.document = originalDocument;
  };
}

const { createBackgroundAudioRouter } = await import("../src/features/music/backgroundAudio.mjs");

function audio() {
  return { muted: false, volume: 0.28 };
}

test("compatible mode uses MediaElementSource -> GainNode -> AudioContext destination", async () => {
  const restore = installBrowser();
  try {
    const element = audio();
    const router = createBackgroundAudioRouter(element);
    assert.equal(await router.sync(true, 0.4), true);
    const ctx = FakeAudioContext.instance;
    assert.equal(ctx.source.audio, element);
    assert.deepEqual(ctx.source.connections, [ctx.gain]);
    assert.deepEqual(ctx.gain.connections, [ctx.destination]);
    assert.equal(element.volume, 1);
    assert.equal(element.muted, false);
    assert.equal(router.getVolume(), 0.4);
    router.dispose();
  } finally {
    restore();
  }
});

test("compatible mode never creates or uses a fallback audio output", async () => {
  const restore = installBrowser();
  try {
    const element = audio();
    const router = createBackgroundAudioRouter(element);
    await router.sync(true, 0.6);
    assert.equal(Object.keys(globalThis.document).length, 0);
    assert.equal(element.volume, 1);
    router.setVolume(0.6);
    assert.equal(element.volume, 1);
    assert.equal(router.getVolume(), 0.6);
    router.dispose();
  } finally {
    restore();
  }
});

test("missing Web Audio API rejects compatible mode instead of falling back", async () => {
  const restore = installBrowser({ audioContext: null });
  try {
    const element = audio();
    const router = createBackgroundAudioRouter(element);
    await assert.rejects(router.sync(true, 0.5), /Web Audio API/);
    assert.equal(element.volume, 0.28);
    assert.equal(element.muted, false);
  } finally {
    restore();
  }
});

test("suspended AudioContext rejection does not fall back to default audio", async () => {
  class BlockedContext extends FakeAudioContext {
    constructor() {
      super();
      this.state = "suspended";
    }

    async resume() {
      this.state = "suspended";
    }
  }
  const restore = installBrowser({ audioContext: BlockedContext });
  try {
    const element = audio();
    const router = createBackgroundAudioRouter(element);
    await assert.rejects(router.sync(true, 0.5), /AudioContext/);
    assert.equal(element.volume, 0.28);
    assert.equal(element.muted, false);
  } finally {
    restore();
  }
});

test("disabling compatible mode keeps the graph audible and restores native volume", async () => {
  const restore = installBrowser();
  try {
    const element = audio();
    const router = createBackgroundAudioRouter(element);
    await router.sync(true, 0.5);
    await router.sync(false, 0.25);
    const ctx = FakeAudioContext.instance;
    // An element with a MediaElementSource only sounds through the graph:
    // disconnecting it is what silenced the music.
    assert.deepEqual(ctx.gain.connections, [ctx.destination]);
    assert.equal(ctx.gain.gain.value, 1);
    assert.equal(element.volume, 0.25);
    router.dispose();
  } finally {
    restore();
  }
});

test("re-enabling compatible mode reuses the existing Web Audio graph", async () => {
  const restore = installBrowser();
  try {
    const element = audio();
    const router = createBackgroundAudioRouter(element);
    await router.sync(true, 0.5);
    await router.sync(false, 0.25);
    await router.sync(true, 0.5);
    const ctx = FakeAudioContext.instance;
    assert.deepEqual(ctx.gain.connections, [ctx.destination]);
    assert.equal(router.getVolume(), 0.5);
    router.dispose();
  } finally {
    restore();
  }
});
