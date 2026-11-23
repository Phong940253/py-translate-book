// How long a resume gives its seek to take effect before deciding the playhead
// really is back at the start of the file.
export const RESUME_GRACE_MS = 1200;

/**
 * Notice a resume that restarted the file instead of continuing it.
 *
 * Desktop browsers keep the playhead of a paused element, so restoring it with
 * `currentTime` works there. A phone lets the element drop its media resource
 * (Android Chrome at about half a minute, iOS under memory pressure): the
 * playhead comes back at 0 and the seek back is a request the browser may
 * refuse without telling anyone — the reader then hears the chapter from its
 * first second while the card sits on the paused paragraph.
 *
 * Nothing observable says in advance whether a seek survived, so it is checked
 * afterwards: within `RESUME_GRACE_MS` playback must reach the saved position,
 * otherwise `repair()` is called to start a file that *begins* at the
 * paragraph (a fresh request, not a jump inside a loaded one).
 */
export function watchRestarted(audio: HTMLAudioElement, target: number, isLive: () => boolean, repair: () => void) {
  const startedAt = Date.now();
  const tick = () => {
    if (!isLive()) return;
    if (audio.currentTime >= target - 1.5) return; // the seek took effect
    if (Date.now() - startedAt >= RESUME_GRACE_MS) {
      repair();
      return;
    }
    window.setTimeout(tick, 150);
  };
  window.setTimeout(tick, 150);
}


