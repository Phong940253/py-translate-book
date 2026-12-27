export function createBackgroundAudioRouter(audio) {
  let context = null;
  let source = null;
  let gain = null;
  let active = false;
  let connected = false;

  function ensureContext() {
    if (context) return context;
    const AudioContextCtor = window.AudioContext || window.webkitAudioContext;
    if (!AudioContextCtor) {
      throw new Error("Chế độ phát nền tương thích yêu cầu Web Audio API.");
    }
    context = new AudioContextCtor();
    source = context.createMediaElementSource(audio);
    gain = context.createGain();
    source.connect(gain);
    gain.connect(context.destination);
    connected = true;
    return context;
  }

  async function activate(volume) {
    if (active) {
      setVolume(volume);
      return true;
    }
    const ctx = ensureContext();
    if (ctx.state === "suspended") {
      await ctx.resume();
      if (ctx.state === "suspended") {
        throw new Error("Không thể kích hoạt AudioContext cho chế độ phát nền.");
      }
    }
    if (!connected) {
      gain.connect(ctx.destination);
      connected = true;
    }
    gain.gain.value = Math.max(0, Math.min(1, volume));
    audio.volume = 1;
    audio.muted = false;
    active = true;
    return true;
  }

  function deactivate() {
    if (!active) return;
    // `createMediaElementSource` is for life: the element's sound only comes out
    // of the graph from then on, so disconnecting it here silenced the music.
    // The graph turns into a plain wire and the element sets the volume again.
    if (gain) gain.gain.value = 1;
    audio.muted = false;
    active = false;
  }

  function setVolume(volume) {
    const value = Math.max(0, Math.min(1, volume));
    if (active && gain) {
      gain.gain.value = value;
    } else {
      audio.volume = value;
    }
  }

  function getVolume() {
    return active && gain ? gain.gain.value : audio.volume;
  }

  function setPlaying() {
    // The media element remains the clock/source in both modes. Its playback
    // lifecycle is controlled by the shared playback session.
  }

  function sync(enabled, volume) {
    if (enabled) return activate(volume);
    deactivate();
    audio.volume = volume;
    return Promise.resolve(false);
  }

  function dispose() {
    deactivate();
    source?.disconnect();
    gain?.disconnect();
    connected = false;
    void context?.close();
  }

  return {
    sync,
    setVolume,
    getVolume,
    setPlaying,
    dispose,
  };
}
