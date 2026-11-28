export type PlaybackPlan = {
  engine: "native" | "element";
  stopElement: boolean;
  stopNative: boolean;
};

export declare function planPlayback(options: {
  hasNative: boolean;
  src?: string | null;
}): PlaybackPlan;
