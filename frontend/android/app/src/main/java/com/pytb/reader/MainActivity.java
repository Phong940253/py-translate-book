package com.pytb.reader;

import android.view.KeyEvent;
import android.view.View;
import android.webkit.JavascriptInterface;
import android.webkit.WebSettings;
import android.webkit.WebView;

import androidx.annotation.NonNull;
import androidx.core.graphics.Insets;
import androidx.core.view.ViewCompat;
import androidx.core.view.WindowCompat;
import androidx.core.view.WindowInsetsControllerCompat;
import androidx.core.view.WindowInsetsCompat;

import android.support.v4.media.MediaMetadataCompat;
import android.support.v4.media.session.MediaSessionCompat;
import android.support.v4.media.session.PlaybackStateCompat;
import android.support.v4.media.session.MediaSessionCompat.Callback;

import org.json.JSONObject;

import com.getcapacitor.BridgeActivity;

/**
 * The two things a WebView does not provide for this app.
 *
 * <p>1. Safe-area insets. {@code env(safe-area-inset-bottom)} is always 0 in a
 * WebView, so every fixed bottom bar (the tab bar, the read-aloud bar, the music
 * strip) sat underneath Android's navigation bar. The real insets are measured
 * here and written to the document as {@code --safe-top} / {@code --safe-bottom},
 * which the stylesheet prefers over {@code env()}.
 *
 * <p>2. Hardware media keys. Chrome owns a platform MediaSession and forwards
 * headset presses into the page; a bare WebView has no such session, so
 * play/pause/next/previous on a headset reached nothing at all. A
 * {@link MediaSessionCompat} is kept here, its queue is the page's current
 * title/artist, and its callbacks call {@code window.__pytbMediaKey(...)} which
 * {@code lib/androidBridge.mjs} routes to whoever owns the page's session.
 */
public class MainActivity extends BridgeActivity {

    private MediaSessionCompat mediaSession;
    private WebView webView;
    private boolean bridgeAdded;
    private UpdateBridge updateBridge;
    /** Does the page have something loaded? Mirrors the last `setState`. */
    private volatile boolean mediaOwned;
    private int insetTop;
    private int insetBottom;
    /** True between hide and show of the system bars (see enableFullscreen). */
    private boolean fullscreen;

    @Override
    public void onStart() {
        super.onStart();
        if (this.bridge == null) return;
        webView = this.bridge.getWebView();
        if (webView != null && !bridgeAdded) {
            webView.addJavascriptInterface(new MediaBridge(), "PytbMedia");
            // The updater needs the WebView as well: it reports progress back
            // through window.__pytbUpdateState, which survives a reload.
            updateBridge = new UpdateBridge(this, webView, this::runJs);
            webView.addJavascriptInterface(updateBridge, "PytbUpdate");
            // Read-aloud with the screen off: the page hands the same chapter
            // URL to a foreground service, which is what keeps decoding while
            // the WebView is frozen.
            webView.addJavascriptInterface(new PlayerBridge(this), "PytbAudio");
            bridgeAdded = true;
        }
        tuneWebView();
        installInsets();
        installMediaSession();
        // onStop switched it off; the page only reports *changes*, so without
        // this the headset stayed dead after coming back to a playing app.
        if (mediaOwned && mediaSession != null) mediaSession.setActive(true);
    }

    @Override
    public void onStop() {
        if (mediaSession != null) {
            mediaSession.setActive(false);
        }
        super.onStop();
    }

    @Override
    public void onDestroy() {
        // Not in onStop: the system's own install screens stop this activity, and
        // releasing there cancelled the update they belong to.
        if (updateBridge != null) {
            updateBridge.release();
            updateBridge = null;
        }
        if (mediaSession != null) {
            mediaSession.release();
            mediaSession = null;
        }
        super.onDestroy();
    }

    // -------------------------------------------------------------- fullscreen

    /**
     * The reader's fullscreen button used to call
     * {@code document.documentElement.requestFullscreen()}, which the WebView
     * does not implement — the button did nothing at all on a phone. Android's
     * own "fullscreen" is hiding the system bars, so that is what the bridge
     * does instead, and the page calls it through {@code PytbMedia}.
     */
    private void enableFullscreen(final boolean on) {
        runOnUiThread(() -> {
            View decor = getWindow().getDecorView();
            WindowInsetsControllerCompat controller =
                    WindowCompat.getInsetsController(getWindow(), decor);
            if (controller == null) return;
            fullscreen = on;
            if (on) {
                // Hiding the bars is not enough on a window that "fits system
                // windows": the decor keeps reserving the *reported* status bar
                // height — a swipe-revealable bar keeps reporting it while it
                // is hidden — so the icons vanished but the empty band stayed.
                // Dropping the fit flag is what actually hands the space back.
                decor.setFitsSystemWindows(false);
                WindowCompat.setDecorFitsSystemWindows(getWindow(), false);
                controller.hide(WindowInsetsCompat.Type.systemBars());
                controller.setSystemBarsBehavior(
                        WindowInsetsControllerCompat.BEHAVIOR_SHOW_TRANSIENT_BARS_BY_SWIPE);
                // Nothing is reserved while the bars are gone, whatever the
                // framework still reports: the page's bottom bars must not sit
                // above a navigation bar that is not there.
                pushInsets(0, 0);
                publishFullscreenFacts(decor, 320);
            } else {
                controller.show(WindowInsetsCompat.Type.systemBars());
                decor.setFitsSystemWindows(true);
                WindowCompat.setDecorFitsSystemWindows(getWindow(), true);
                reapplyInsets(decor);
                publishFullscreenFacts(decor, 320);
            }
            decor.requestApplyInsets();
        });
    }

    /**
     * Publish what only the shell can see: whether the window still "fits
     * system windows" (the flag that used to keep the status bar's space) and
     * how tall the WebView really is next to the display.
     *
     * <p>The page cannot measure either, and both are exactly what a probe needs
     * to tell "the bars are hidden" (which looked right in a screenshot) from
     * "the space came back" (the actual bug). Read it with
     * {@code tools/android/fullscreen_probe.mjs} or by hand in devtools:
     * {@code window.__pytbFullscreen} = "on,fits,webviewPx,displayPx".
     */
    private void publishFullscreenFacts(View decor, long delayMs) {
        decor.postDelayed(() -> {
            int displayH = getResources().getDisplayMetrics().heightPixels;
            int webH = webView == null ? 0 : webView.getHeight();
            runJs("(function(){window.__pytbFullscreen='"
                    + (fullscreen ? 1 : 0) + "," + (decor.getFitsSystemWindows() ? 1 : 0)
                    + "," + webH + "," + displayH + "';})();");
        }, delayMs);
    }

    /** Re-read the real insets after the bars came back. */
    private void reapplyInsets(View decor) {
        WindowInsetsCompat now = ViewCompat.getRootWindowInsets(decor);
        if (now == null) return;
        Insets bars = now.getInsets(
                WindowInsetsCompat.Type.systemBars() | WindowInsetsCompat.Type.displayCutout());
        pushInsets(bars.top, bars.bottom);
    }

    // ----------------------------------------------------------------- webview

    /**
     * Two settings the app cannot live without, set here because Capacitor's
     * {@code allowMixedContent} did not take effect for media.
     *
     * <p>1. Mixed content. The shell is served from {@code https://localhost}
     * and Flask answers on the LAN over {@code http://}, so every track URL is
     * "insecure" from the page's point of view. Fetch/XHR got through (they are
     * CORS-enabled), but {@code <audio src="http://…">} was blocked and reported
     * {@code MEDIA_ERR_SRC_NOT_SUPPORTED} — the music looked like it started and
     * stayed silent.
     *
     * <p>2. Autoplay. Read aloud runs chapter after chapter; without this every
     * new chapter waited for a tap, which reads as "it stopped at the end".
     */
    private void tuneWebView() {
        if (webView == null) return;
        WebSettings settings = webView.getSettings();
        settings.setMixedContentMode(WebSettings.MIXED_CONTENT_ALWAYS_ALLOW);
        settings.setMediaPlaybackRequiresUserGesture(false);
    }

    // ---------------------------------------------------------------- insets

    private void installInsets() {
        final View root = getWindow().getDecorView();
        ViewCompat.setOnApplyWindowInsetsListener(root, (view, windowInsets) -> {
            // While fullscreen the bars are ours to ignore: a dispatch that
            // still carries their height would resurrect the reserved band.
            if (fullscreen) {
                pushInsets(0, 0);
                return windowInsets;
            }
            Insets bars = windowInsets.getInsets(
                    WindowInsetsCompat.Type.systemBars() | WindowInsetsCompat.Type.displayCutout());
            pushInsets(bars.top, bars.bottom);
            return windowInsets;
        });
        ViewCompat.requestApplyInsets(root);
    }

    private float density() {
        return getResources().getDisplayMetrics().density;
    }

    private void pushInsets(int topDp, int bottomDp) {
        float d = density();
        // Kept so the page can ask again: the first dispatch happens while the
        // WebView is still blank, and an evaluateJavascript into a blank page is
        // simply lost.
        insetTop = Math.round(topDp / d);
        insetBottom = Math.round(bottomDp / d);
        if (webView == null) return;
        final int top = insetTop;
        final int bottom = insetBottom;
        // --safe-bottom has to win over the stylesheet's env() default, so it is
        // written as an inline custom property on the root element.
        final String js = "(function(){var r=document.documentElement;if(!r)return;"
                + "r.style.setProperty('--safe-top','" + top + "px');"
                + "r.style.setProperty('--safe-bottom','" + bottom + "px');"
                + "r.style.setProperty('--android-insets','" + top + "," + bottom + "');})();";
        runJs(js);
    }

    // ----------------------------------------------------------- media session

    private void installMediaSession() {
        if (mediaSession != null) return;
        mediaSession = new MediaSessionCompat(this, "pytb-reader");
        mediaSession.setFlags(MediaSessionCompat.FLAG_HANDLES_MEDIA_BUTTONS
                | MediaSessionCompat.FLAG_HANDLES_TRANSPORT_CONTROLS);
        mediaSession.setCallback(new Callback() {
            @Override
            public void onPlay() {
                key("play");
            }

            @Override
            public void onPause() {
                key("pause");
            }

            @Override
            public void onStop() {
                key("stop");
            }

            @Override
            public void onSkipToNext() {
                key("nexttrack");
            }

            @Override
            public void onSkipToPrevious() {
                key("previoustrack");
            }

            @Override
            public void onFastForward() {
                key("seekforward");
            }

            @Override
            public void onRewind() {
                key("seekbackward");
            }

            @Override
            public boolean onMediaButtonEvent(@NonNull android.content.Intent mediaButtonIntent) {
                // A single headset button arrives as KEYCODE_HEADSETHOOK /
                // KEYCODE_MEDIA_PLAY_PAUSE, which the platform only turns into
                // onPlay/onPause for a session it manages itself; parse it here
                // so one press toggles instead of doing nothing.
                android.os.Bundle extras = mediaButtonIntent.getExtras();
                if (extras == null) return super.onMediaButtonEvent(mediaButtonIntent);
                KeyEvent event = (KeyEvent) extras.get(android.content.Intent.EXTRA_KEY_EVENT);
                if (event == null) return super.onMediaButtonEvent(mediaButtonIntent);
                if (event.getAction() != KeyEvent.ACTION_DOWN) return true;
                switch (event.getKeyCode()) {
                    case KeyEvent.KEYCODE_HEADSETHOOK:
                    case KeyEvent.KEYCODE_MEDIA_PLAY_PAUSE:
                        key("toggle");
                        return true;
                    case KeyEvent.KEYCODE_MEDIA_PLAY:
                        key("play");
                        return true;
                    case KeyEvent.KEYCODE_MEDIA_PAUSE:
                        key("pause");
                        return true;
                    case KeyEvent.KEYCODE_MEDIA_NEXT:
                        key("nexttrack");
                        return true;
                    case KeyEvent.KEYCODE_MEDIA_PREVIOUS:
                        key("previoustrack");
                        return true;
                    case KeyEvent.KEYCODE_MEDIA_STOP:
                        key("stop");
                        return true;
                    default:
                        return super.onMediaButtonEvent(mediaButtonIntent);
                }
            }
        });
        mediaSession.setActive(true);
    }

    private void key(String action) {
        runJs("(function(){try{if(window.__pytbMediaKey)window.__pytbMediaKey('" + action + "');}catch(e){}})();");
    }

    private void runJs(final String js) {
        if (webView == null) return;
        webView.post(() -> webView.evaluateJavascript(js, null));
    }

    /** Called from the page whenever the media owner or its state changes. */
    private class MediaBridge {
        /** "top,bottom" in CSS pixels; the page applies it on boot. */
        @JavascriptInterface
        public String insets() {
            return insetTop + "," + insetBottom;
        }

        /** "1" hides the system bars and spends the whole screen on reading. */
        @JavascriptInterface
        public void setFullscreen(final String on) {
            enableFullscreen("1".equals(on));
        }

        @JavascriptInterface
        public void setState(String json) {
            if (mediaSession == null) return;
            try {
                JSONObject state = new JSONObject(json == null ? "{}" : json);
                boolean playing = state.optBoolean("playing", false);
                String title = state.optString("title", "");
                String artist = state.optString("artist", "");

                MediaMetadataCompat.Builder meta = new MediaMetadataCompat.Builder()
                        .putString(MediaMetadataCompat.METADATA_KEY_TITLE, title)
                        .putString(MediaMetadataCompat.METADATA_KEY_ARTIST, artist);
                mediaSession.setMetadata(meta.build());

                PlaybackStateCompat.Builder playback = new PlaybackStateCompat.Builder()
                        .setActions(PlaybackStateCompat.ACTION_PLAY
                                | PlaybackStateCompat.ACTION_PAUSE
                                | PlaybackStateCompat.ACTION_PLAY_PAUSE
                                | PlaybackStateCompat.ACTION_STOP
                                | PlaybackStateCompat.ACTION_SKIP_TO_NEXT
                                | PlaybackStateCompat.ACTION_SKIP_TO_PREVIOUS);
                boolean hasOwner = state.optString("owner", "").length() > 0;
                int stateCode = playing ? PlaybackStateCompat.STATE_PLAYING
                        : hasOwner ? PlaybackStateCompat.STATE_PAUSED
                        : PlaybackStateCompat.STATE_NONE;
                playback.setState(stateCode, 0L, playing ? 1f : 0f);
                mediaSession.setPlaybackState(playback.build());
                // Active only while something is loaded: an idle session would
                // keep stealing the headset button from other apps.
                mediaOwned = hasOwner;
                mediaSession.setActive(hasOwner);
            } catch (Exception ignored) {
                // A malformed state must not stop the audio.
            }
        }
    }
}
