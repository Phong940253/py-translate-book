package com.pytb.reader;

import android.content.Context;
import android.webkit.JavascriptInterface;

/**
 * The page's handle on {@link PlaybackService}.
 *
 * <p>Deliberately tiny and synchronous: `state()` is polled, everything else is
 * fire-and-forget. The page cannot rely on callbacks here — with the screen off
 * it is frozen, so any event pushed while hidden is lost. Polling after the wake
 * gets the truth, including "the chapter ended while you were asleep".
 */
public class PlayerBridge {

    private final Context context;

    PlayerBridge(Context context) {
        this.context = context;
    }

    @JavascriptInterface
    public String state() {
        return PlaybackService.snapshot();
    }

    /**
     * Start (or restart) native playback of one chapter.
     *
     * @param url      absolute URL of the chapter audio (the same one the page
     *                 would have used, including a `?from=` slice)
     * @param title    notification title, e.g. "Chương 12"
     * @param subtitle book name
     * @param chapter  chapter number, so the page can resume at the right place
     *                 after a screen-off session
     */
    @JavascriptInterface
    public void play(String url, String title, String subtitle, int chapter,
                     double rate, double start, String queueJson) {
        PlaybackService.start(context, url, title, subtitle, chapter, (float) rate, start,
                queueJson);
    }

    /** More chapters for the session that is already running. */
    @JavascriptInterface
    public void queue(String queueJson) {
        PlaybackService.appendQueue(context, queueJson);
    }

    @JavascriptInterface
    public void pause() {
        PlaybackService.send(context, PlaybackService.ACTION_PAUSE);
    }

    @JavascriptInterface
    public void resume() {
        PlaybackService.send(context, PlaybackService.ACTION_RESUME);
    }

    @JavascriptInterface
    public void stop() {
        PlaybackService.send(context, PlaybackService.ACTION_STOP);
    }

    @JavascriptInterface
    public void seek(double seconds) {
        if (!PlaybackService.isActive()) return;
        android.content.Intent intent = new android.content.Intent(context, PlaybackService.class);
        intent.setAction(PlaybackService.ACTION_SEEK);
        intent.putExtra("position", seconds);
        try {
            context.startService(intent);
        } catch (IllegalStateException ignored) {
            // Background start refused: a seek is not worth crashing over.
        }
    }

    @JavascriptInterface
    public void setRate(double rate) {
        // The page sends the rate again with every play(), so an idle service
        // has nothing to learn from this and must not be started for it.
        if (!PlaybackService.isActive()) return;
        android.content.Intent intent = new android.content.Intent(context, PlaybackService.class);
        intent.setAction(PlaybackService.ACTION_RATE);
        intent.putExtra("rate", (float) rate);
        try {
            context.startService(intent);
        } catch (IllegalStateException ignored) {
            // Same as seek: the rate is cosmetic when nothing is playing.
        }
    }
}
