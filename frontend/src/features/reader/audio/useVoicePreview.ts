/**
 * "Nghe thử" — one sentence in the selected voice, played once.
 *
 * Its own hook because it is the only place that keeps a second audio element:
 * the preview must not touch the chapter player (pressing it while reading left
 * two voices talking), and it is the one path that plays a blob straight from
 * the synthesise response.
 */
import { useCallback, useState } from "react";

import { synthesizeTts } from "../../../lib/api";
import type { TtsStatus } from "../../../lib/api";


export function useVoicePreview(options: {
  status: TtsStatus | undefined;
  voiceRef: React.RefObject<string>;
  rateRef: React.RefObject<number>;
  testAudioRef: React.RefObject<HTMLAudioElement | null>;
}) {
  const { status, voiceRef, rateRef, testAudioRef } = options;
  const [testing, setTesting] = useState(false);
  const [error, setError] = useState("");

  const test = useCallback(async () => {
    if (testing) return;
    setTesting(true);
    setError("");
    let audio: HTMLAudioElement | null = null;
    let url = "";
    try {
      const selected = status?.voices?.find((item: TtsStatus["voices"][number]) => item.id === voiceRef.current);
      const name = selected?.label || selected?.id || "tiếng Việt";
      const result = await synthesizeTts(`Xin chào, đây là giọng đọc ${name}.`, voiceRef.current || null);
      url = URL.createObjectURL(result.blob);
      audio = new Audio(url);
      testAudioRef.current = audio;
      audio.playbackRate = rateRef.current;
      audio.preservesPitch = true;
      await new Promise<void>((resolve, reject) => {
        audio!.onended = () => resolve();
        audio!.onerror = () => reject(new Error("Không phát được audio nghe thử."));
        void audio!.play().catch(reject);
      });
    } catch (err) {
      setError(err instanceof Error ? err.message : "Nghe thử thất bại.");
    } finally {
      audio?.pause();
      if (url) URL.revokeObjectURL(url);
      if (testAudioRef.current === audio) testAudioRef.current = null;
      setTesting(false);
    }
  }, [rateRef, status?.voices, testAudioRef, testing, voiceRef]);

  return { test, testing, error };
}
