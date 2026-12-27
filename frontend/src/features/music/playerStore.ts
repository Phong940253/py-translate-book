import { create } from "zustand";
import { persist } from "zustand/middleware";
import type { Track } from "../../lib/api";

export type LoopMode = "off" | "one" | "all";

type PlayerState = {
  tracks: Track[];
  currentId: string | null;
  playing: boolean;
  volume: number;
  loop: LoopMode;
  shuffle: boolean;
  backgroundMode: boolean;
  positions: Record<string, number>;
  /** Moves when "next" lands on the track already playing: same id, so nothing
   *  else in the store would tell the player to start it over. */
  restarts: number;
  setTracks: (tracks: Track[]) => void;
  playTrack: (track: Track) => void;
  toggle: () => void;
  pause: () => void;
  setPlaying: (playing: boolean) => void;
  next: () => void;
  prev: () => void;
  setVolume: (volume: number) => void;
  setLoop: (loop: LoopMode) => void;
  setShuffle: (shuffle: boolean) => void;
  setBackgroundMode: (enabled: boolean) => void;
  setPosition: (id: string, position: number) => void;
  removeTrack: (id: string) => void;
};

export const usePlayerStore = create<PlayerState>()(
  persist(
    (set, get) => ({
      tracks: [],
      currentId: null,
      playing: false,
      volume: 0.28,
      loop: "all",
      shuffle: false,
      backgroundMode: false,
      positions: {},
      restarts: 0,

      setTracks: (tracks) => {
        const { currentId } = get();
        const exists = currentId && tracks.some((track) => track.id === currentId);
        set({
          tracks,
          // Never auto-select the first track: a global mini-player should only
          // appear after the user has actually chosen something.
          currentId: exists ? currentId : null,
        });
      },

      playTrack: (track) => set({ currentId: track.id, playing: true }),

      toggle: () => {
        const { currentId, tracks, playing } = get();
        if (!currentId && tracks[0]) {
          set({ currentId: tracks[0].id, playing: true });
          return;
        }
        set({ playing: !playing });
      },

      pause: () => set({ playing: false }),
      setPlaying: (playing) => set({ playing }),

      next: () => {
        const { tracks, currentId, shuffle, restarts } = get();
        if (!tracks.length) return;
        const index = Math.max(0, tracks.findIndex((track) => track.id === currentId));
        const others = tracks.filter((track) => track.id !== currentId);
        const nextTrack = shuffle && others.length
          ? others[Math.floor(Math.random() * others.length)]
          : tracks[(index + 1) % tracks.length];
        set({
          currentId: nextTrack.id,
          playing: true,
          restarts: nextTrack.id === currentId ? restarts + 1 : restarts,
        });
      },

      prev: () => {
        const { tracks, currentId, restarts } = get();
        if (!tracks.length) return;
        const index = Math.max(0, tracks.findIndex((track) => track.id === currentId));
        const prevTrack = tracks[(index - 1 + tracks.length) % tracks.length];
        set({
          currentId: prevTrack.id,
          playing: true,
          restarts: prevTrack.id === currentId ? restarts + 1 : restarts,
        });
      },

      setVolume: (volume) => set({ volume: Math.min(1, Math.max(0, volume)) }),
      setLoop: (loop) => set({ loop }),
      setShuffle: (shuffle) => set({ shuffle }),
      setBackgroundMode: (backgroundMode) => set({ backgroundMode }),
      setPosition: (id, position) => set((state) => ({
        positions: { ...state.positions, [id]: Math.max(0, position) },
      })),

      removeTrack: (id) => {
        const { tracks, currentId } = get();
        const index = tracks.findIndex((track) => track.id === id);
        const remaining = tracks.filter((track) => track.id !== id);
        if (currentId !== id) {
          set({ tracks: remaining });
          return;
        }
        const fallback = remaining[Math.min(index, Math.max(0, remaining.length - 1))] ?? null;
        set({
          tracks: remaining,
          currentId: fallback?.id ?? null,
          playing: false,
        });
      },
    }),
    {
      name: "v2.bgm",
      version: 2,
      migrate: (persisted) => {
        const state = persisted as {
          currentId?: string | null;
          volume?: number;
          loop?: boolean | LoopMode;
          shuffle?: boolean;
          backgroundMode?: boolean;
          positions?: Record<string, number>;
        };
        const loop = state.loop === true ? "all" : state.loop === false ? "off" : state.loop;
        return {
          currentId: state.currentId ?? null,
          volume: state.volume ?? 0.28,
          loop: loop === "off" || loop === "one" || loop === "all" ? loop : "all",
          shuffle: state.shuffle ?? false,
          backgroundMode: state.backgroundMode ?? false,
          positions: state.positions ?? {},
        };
      },
      partialize: (state) => ({
        currentId: state.currentId,
        volume: state.volume,
        loop: state.loop,
        shuffle: state.shuffle,
        backgroundMode: state.backgroundMode,
        positions: state.positions,
      }),
    },
  ),
);

export function currentTrack(state: PlayerState) {
  return state.tracks.find((track) => track.id === state.currentId) ?? null;
}
