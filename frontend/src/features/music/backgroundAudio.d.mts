export function createBackgroundAudioRouter(audio: HTMLAudioElement): {
  sync: (enabled: boolean, volume: number) => Promise<boolean>;
  setVolume: (volume: number) => void;
  getVolume: () => number;
  setPlaying: (playing: boolean) => void;
  dispose: () => void;
};
