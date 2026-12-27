package com.pytb.reader;

import android.app.Notification;
import android.app.NotificationChannel;
import android.app.NotificationManager;
import android.app.PendingIntent;
import android.app.Service;
import android.content.Context;
import android.content.Intent;
import android.media.AudioAttributes;
import android.media.MediaPlayer;
import android.media.PlaybackParams;
import android.media.session.MediaSession;
import android.media.session.PlaybackState;
import android.os.Build;
import android.os.IBinder;
import android.os.PowerManager;

import java.io.File;

/**
 * Read-aloud that keeps playing with the screen off.
 *
 * <p>The WebView can do this on its own in a browser tab (see
 * {@code docs/read-aloud-background.md}), but inside the app the page is frozen
 * the moment the screen goes dark: rendering stops, timers stop, and with them
 * the code that loads the next chapter. A music app does not have that problem
 * because its playback lives in a foreground service and the audio is decoded by
 * the platform, not by a page.
 *
 * <p>So the same thing is done here: one {@link MediaPlayer} fed with the very
 * same chapter URL the page would have used ({@code /api/tts/chapter-audio},
 * including its {@code ?from=} slices and offline packs), a foreground service
 * with {@code mediaPlayback} type, a {@link MediaSession} with metadata and a
 * notification. Three details are what actually keep it alive with the screen
 * off:
 *
 * <ul>
 *   <li>{@code setWakeMode(PARTIAL_WAKE_LOCK)} — the CPU keeps running while the
 *       display is off, which is the difference between "music app" and "stops
 *       after a minute";</li>
 *   <li>a foreground service of type {@code mediaPlayback} — otherwise the
 *       process is a background app and gets frozen by the platform;</li>
 *   <li>the media session — Android keeps audio focus and shows the controls on
 *       the lock screen instead of treating playback as an accident.</li>
 * </ul>
 *
 * <p>State is polled by the page (`PlayerBridge.state()`), not pushed: when the
 * screen is off nobody is listening, and a frozen page that missed pushes would
 * show the wrong paragraph when it comes back. Polling after the wake gives the
 * truth. The service keeps a static {@link #snapshot()} for exactly that.
 */
public class PlaybackService extends Service {

    public static final String ACTION_PLAY = "com.pytb.reader.PLAY";
    public static final String ACTION_PAUSE = "com.pytb.reader.PAUSE";
    public static final String ACTION_RESUME = "com.pytb.reader.RESUME";
    public static final String ACTION_STOP = "com.pytb.reader.STOP";
    public static final String ACTION_SEEK = "com.pytb.reader.SEEK";
    public static final String ACTION_RATE = "com.pytb.reader.RATE";
    /** More chapters for a session that is already reading. */
    public static final String ACTION_QUEUE = "com.pytb.reader.QUEUE";
    /** The notification's "Trước": this chapter's start, or the one before it. */
    public static final String ACTION_PREVIOUS = "com.pytb.reader.PREVIOUS";
    /** Past this point "previous" means "from the top", as in every player. */
    private static final int RESTART_AFTER_MS = 5000;

    private static final String CHANNEL = "pytb-read-aloud";
    private static final int NOTIFICATION_ID = 4711;

    /** The running service, kept so the bridge can answer without binding. */
    private static volatile PlaybackService current;
    /** A start was requested and the service is not created yet: a stop sent in
     *  that gap still has to reach it. */
    private static volatile boolean starting;
    private static volatile boolean playing;
    private static volatile boolean prepared;
    private static volatile boolean ended;
    private static volatile String lastError;
    static { lastError = ""; }
    /** Survives the service going away, so the page still learns "it finished". */
    private static volatile boolean lastEnded;
    /** Every MediaPlayer this process created and did not release yet.
     *
     *  One service instance owns one player, but a session can be replaced in
     *  several ways (a new chapter, a paragraph jump, a stop arriving while a
     *  download is in flight) and any missed release leaves a voice playing
     *  under the next one. The list makes "there is exactly one player" true by
     *  construction: `prepare()` adds, `release()` stops *all* of them. */
    private static final java.util.List<MediaPlayer> LIVE =
            java.util.Collections.synchronizedList(new java.util.ArrayList<>());

    private MediaPlayer player;
    private MediaSession session;
    /** Chapters to play after this one, so a screen-off session crosses a
     *  chapter boundary instead of stopping at the end of the current one. */
    private final java.util.ArrayDeque<Track> queue = new java.util.ArrayDeque<>();
    /** Chapters this session already played, newest last, for "Trước". */
    private final java.util.ArrayDeque<Track> history = new java.util.ArrayDeque<>();
    /** The chapter file the player is preparing or playing; never evicted. */
    private File currentFile = null;

    /** One chapter of the sequence: what to fetch and how to describe it. */
    private static class Track {
        final String url;
        final int chapter;

        Track(String url, int chapter) {
            this.url = url;
            this.chapter = chapter;
        }
    }

    private String url = "";
    private String title = "";
    private String subtitle = "";
    private int chapter;
    private float rate = 1f;
    private long durationMs;
    private int seekToMs = -1;
    /** Bumped on every `open()`: a download or prepare that finishes late must
     *  not start a player for a chapter the reader has already left. */
    private static int sessionToken;
    /** URL currently being fetched, so two identical opens do not race on the
     *  same `.part` file (the loser used to fail with "cannot rename"). */
    private String downloadingUrl = "";

    /** What the page asks for after a wake: position, length, and whether the
     *  native side is the one playing. */
    static String snapshot() {
        PlaybackService service = current;
        if (service == null) {
            return "{\"active\":false,\"playing\":false,\"ended\":" + lastEnded
                    + ",\"position\":0,\"duration\":0,\"chapter\":0,\"error\":"
                    + org.json.JSONObject.quote(lastError) + "}";
        }
        long position = 0;
        long duration = service.durationMs;
        try {
            if (service.player != null) {
                position = service.player.getCurrentPosition();
                duration = service.player.getDuration();
                if (duration > 0) {
                    service.durationMs = duration;
                }
            }
        } catch (IllegalStateException ignored) {
            // Between tracks: report the last known values rather than a hard 0,
            // which would make "continue" restart the chapter.
        }
        return "{\"active\":true,\"playing\":" + playing
                + ",\"ended\":" + ended
                + ",\"position\":" + (position / 1000.0)
                + ",\"duration\":" + (duration / 1000.0)
                + ",\"chapter\":" + service.chapter
                + ",\"rate\":" + service.rate
                + ",\"error\":" + org.json.JSONObject.quote(lastError) + "}";
    }

    /** Is there a session (or one about to exist) for a command to act on? */
    static boolean isActive() {
        return current != null || starting;
    }

    static void start(Context context, String url, String title, String subtitle,
                      int chapter, float rate, double startSeconds, String queueJson) {
        Intent intent = new Intent(context, PlaybackService.class);
        intent.setAction(ACTION_PLAY);
        intent.putExtra("url", url);
        intent.putExtra("title", title);
        intent.putExtra("subtitle", subtitle);
        intent.putExtra("chapter", chapter);
        intent.putExtra("rate", rate);
        intent.putExtra("start", startSeconds);
        intent.putExtra("queue", queueJson);
        // A new session: what the previous one ended with is not its answer.
        lastEnded = false;
        lastError = "";
        starting = true;
        try {
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
                context.startForegroundService(intent);
            } else {
                context.startService(intent);
            }
        } catch (RuntimeException e) {
            starting = false;
            throw e;
        }
    }

    /**
     * Give a running session more chapters to read.
     *
     * The queue handed to `play()` is two deep, which is enough for a screen-off
     * crossing but not for a longer listen: once it ran out the service stopped
     * by itself, and the page — which follows the voice but does not own the
     * session — never refilled it. That is the "read-aloud stops after a few
     * chapters" report.
     */
    static void appendQueue(Context context, String queueJson) {
        if (!isActive()) return;
        Intent intent = new Intent(context, PlaybackService.class);
        intent.setAction(ACTION_QUEUE);
        intent.putExtra("queue", queueJson);
        try {
            context.startService(intent);
        } catch (IllegalStateException ignored) {
            // App in the background on Android 12+: nothing to extend.
        }
    }

    static void send(Context context, String action) {
        // Starting the service only to tell it "stop" or "pause" left an empty
        // foreground notification and a session that claimed to be active.
        if (!isActive()) return;
        Intent intent = new Intent(context, PlaybackService.class);
        intent.setAction(action);
        try {
            context.startService(intent);
        } catch (IllegalStateException ignored) {
            // App in the background on Android 12+: nothing to resume anyway.
        }
    }

    @Override
    public IBinder onBind(Intent intent) {
        return null;
    }

    @Override
    public void onCreate() {
        super.onCreate();
        current = this;
        createChannel();
        session = new MediaSession(this, "pytb-read-aloud");
        session.setActive(true);
        // The page polls for position instead of receiving pushes, so the media
        // session only has to exist: it is what makes Android treat this as
        // playback (audio focus, lock-screen controls) rather than a stray
        // stream of sound.
        session.setCallback(new MediaSession.Callback() {
            @Override
            public void onPlay() {
                onStartCommand(new Intent(PlaybackService.this, PlaybackService.class)
                        .setAction(ACTION_RESUME), 0, 0);
            }

            @Override
            public void onPause() {
                onStartCommand(new Intent(PlaybackService.this, PlaybackService.class)
                        .setAction(ACTION_PAUSE), 0, 0);
            }

            @Override
            public void onStop() {
                onStartCommand(new Intent(PlaybackService.this, PlaybackService.class)
                        .setAction(ACTION_STOP), 0, 0);
            }
        });
    }

    @Override
    public int onStartCommand(Intent intent, int flags, int startId) {
        String action = intent == null || intent.getAction() == null ? "" : intent.getAction();
        // Go foreground before doing anything else, for *every* action. The
        // platform gives a service that was started for a foreground purpose
        // five seconds to call startForeground(); a chapter download is slower
        // than that, and the miss does not degrade — it kills the whole app
        // (`ForegroundServiceDidNotStartInTimeException`), which also throws away
        // the reader's position. The notification is cheap and already worded
        // for exactly this moment.
        startForegroundCompat();
        if (url.isEmpty() && !ACTION_PLAY.equals(action)) {
            // Nothing was ever opened here: a sticky restart by the system (no
            // intent) or a command that outlived its session.
            stopPlayback();
            return START_NOT_STICKY;
        }
        switch (action) {
            case ACTION_PLAY:
                starting = false;
                open(intent.getStringExtra("url"),
                        intent.getStringExtra("title"),
                        intent.getStringExtra("subtitle"),
                        intent.getIntExtra("chapter", 0),
                        intent.getFloatExtra("rate", 1f),
                        intent.getDoubleExtra("start", 0),
                        intent.getStringExtra("queue"));
                break;
            case ACTION_PAUSE:
                pause();
                break;
            case ACTION_RESUME:
                resume();
                break;
            case ACTION_STOP:
                stopPlayback();
                break;
            case ACTION_SEEK:
                seekToMs = (int) (intent.getDoubleExtra("position", 0) * 1000);
                if (player != null) {
                    applySeek();
                }
                break;
            case ACTION_RATE:
                setRate(intent.getFloatExtra("rate", 1f));
                break;
            case ACTION_QUEUE:
                appendTracks(intent.getStringExtra("queue"));
                break;
            case ACTION_PREVIOUS:
                previous();
                break;
            default:
                break;
        }
        return START_STICKY;
    }

    // ---------------------------------------------------------------- playback

    /** A session the page asked for: its queue replaces whatever was left. */
    private void open(String url, String title, String subtitle, int chapter,
                      float rate, double startSeconds, String queueJson) {
        boolean same = player != null && !ended && url != null && url.equals(this.url);
        if (!same) {
            queue.clear();
            queue.addAll(parseQueue(queueJson));
            history.clear();
        }
        open(url, title, subtitle, chapter, rate, startSeconds);
    }

    /** Move to another chapter of the running session, keeping its queue. */
    private void open(Track track) {
        open(track.url, "Chương " + track.chapter, subtitle, track.chapter, rate, 0);
    }

    /** The next queued chapter; the one being left is remembered for "Trước". */
    private void advance() {
        Track next = queue.poll();
        history.addLast(new Track(url, chapter));
        open(next);
    }

    private void previous() {
        boolean early = player == null || !prepared
                || player.getCurrentPosition() < RESTART_AFTER_MS;
        if (early && !history.isEmpty()) {
            queue.addFirst(new Track(url, chapter));
            open(history.pollLast());
            return;
        }
        seekToMs = 0;
        applySeek();
        resume();
    }

    private void open(String url, String title, String subtitle, int chapter,
                      float rate, double startSeconds) {
        // The page can ask for the same chapter twice in a row (a re-render, a
        // second press while the first is still preparing). Restarting would
        // release the player mid-prepare, and the platform reports that as a
        // media error from the *new* player.
        android.util.Log.i("PlaybackService", "open ch=" + chapter
                + " url=" + (url == null ? "null" : url.substring(Math.max(0, url.length() - 24))));
        if (player != null && !ended && url != null && url.equals(this.url)) {
            this.rate = rate <= 0 ? 1f : rate;
            this.title = title == null ? "" : title;
            this.subtitle = subtitle == null ? "" : subtitle;
            resume();
            return;
        }
        this.url = url == null ? "" : url;
        this.title = title == null ? "" : title;
        this.subtitle = subtitle == null ? "" : subtitle;
        this.chapter = chapter;
        this.rate = rate <= 0 ? 1f : rate;
        this.seekToMs = (int) Math.max(0, startSeconds * 1000);
        this.ended = false;
        lastEnded = false;
        lastError = "";
        prepared = false;
        playing = false;
        release();
        if (this.url.isEmpty()) {
            lastError = "no url";
            stopSelf();
            return;
        }
        startForegroundCompat();
        updateSession();
        notifyState();
        // Download, then play from the app's own storage.
        //
        // Playing the URL directly through MediaPlayer looked right and was not:
        // this endpoint is one virtual file stitched from dozens of MP3s, and
        // NuPlayer answered `Error (-38,0)` for most chapters while the very
        // same URL played fine when requested by hand. A local file removes
        // that whole class of failure (and makes seeking a file rather than a
        // re-request), at the cost of one download per chapter — a couple of
        // seconds on the LAN, during which the notification is already up.
        final String source = this.url;
        if (player == null && source.equals(downloadingUrl)) {
            return;
        }
        final int token = ++sessionToken;
        final File target = cacheFileFor(source);
        if (target.isFile() && target.length() > 0) {
            prepare(target, token);
            return;
        }
        downloadingUrl = source;
        new Thread(() -> {
            // One name per session: leaving a chapter and coming back while its
            // first download still runs put two writers in the same file.
            File partial = new File(target.getAbsolutePath() + "." + token + ".part");
            try {
                download(source, partial);
                if (!partial.renameTo(target)) {
                    throw new java.io.IOException("cannot rename download");
                }
                final File ready = target;
                android.os.Handler main = new android.os.Handler(getMainLooper());
                main.post(() -> prepare(ready, token));
            } catch (Exception e) {
                partial.delete();
                android.util.Log.e("PlaybackService", "download failed: " + e + " @" + source);
                // Only when this session is still the current one. A superseded
                // download (the reader tapped "Đoạn sau" twice, or jumped
                // paragraphs) is *aborted*, and treating that as "this chapter
                // is broken" moved the queue on: two quick taps on the read-aloud
                // bar skipped to the next chapter (reported on Android only — the
                // browser has no queue to skip through).
                // On the main thread, like every other player transition.
                new android.os.Handler(getMainLooper()).post(() -> {
                    if (token != sessionToken) return;
                    lastError = "download failed: " + e + " @" + source;
                    skipOrStop();
                });
            } finally {
                if (source.equals(downloadingUrl)) downloadingUrl = "";
            }
        }, "pytb-chapter-download").start();
    }

    private void download(String url, File partial) throws java.io.IOException {
        java.net.HttpURLConnection http =
                (java.net.HttpURLConnection) new java.net.URL(url).openConnection();
        http.setConnectTimeout(15000);
        http.setReadTimeout(30000);
        int code = http.getResponseCode();
        if (code != java.net.HttpURLConnection.HTTP_OK) {
            throw new java.io.IOException("server said " + code);
        }
        try (java.io.InputStream in = http.getInputStream();
             java.io.OutputStream out = new java.io.FileOutputStream(partial, false)) {
            byte[] buffer = new byte[128 * 1024];
            int read;
            while ((read = in.read(buffer)) > 0) {
                out.write(buffer, 0, read);
            }
        } finally {
            http.disconnect();
        }
    }

    /**
     * Cached chapter file for a URL; a tiny LRU keeps the last two.
     *
     * The file the player is about to open (or is playing) is never evicted.
     * It was: tapping "Đoạn sau" while a chapter was still downloading created
     * a second file, the eviction picked the *current* one (its mtime is the
     * oldest of the two), `prepare` then failed with FileNotFoundException and
     * `skipOrStop()` carried the queue on to the next chapter — the reader
     * jumped a whole chapter on a cold chapter, only on Android.
     */
    private File cacheFileFor(String url) {
        File dir = new File(getCacheDir(), "chapters");
        if (!dir.isDirectory() && !dir.mkdirs()) {
            dir = getCacheDir();
        }
        String name = Integer.toHexString(url.hashCode()) + "-" + Math.abs(url.length()) + ".mp3";
        File[] existing = dir.listFiles((d, n) -> n.endsWith(".mp3"));
        if (existing != null && existing.length > 2) {
            java.util.Arrays.sort(existing, (a, b) -> Long.compare(a.lastModified(), b.lastModified()));
            for (int i = 0; i < existing.length - 2; i += 1) {
                if (existing[i].getName().equals(name)) continue;
                if (currentFile != null && existing[i].equals(currentFile)) continue;
                existing[i].delete();
            }
        }
        return new File(dir, name);
    }

    private void prepare(File file, int token) {
        // Pressing "next" several times starts several opens; the download of the
        // abandoned one can land after the new chapter is already playing, and an
        // unguarded `prepare` then started a *second* MediaPlayer — two readers
        // talking at once, which is exactly what a rapid next/next sounds like.
        if (token != sessionToken) {
            return;
        }
        currentFile = file;
        try {
            player = new MediaPlayer();
            LIVE.add(player);
            // Only one voice: whatever else this process still holds goes quiet
            // before the new player starts. Guarding releases with an instance
            // token was not enough — two service instances can each think they
            // are the current one.
            for (MediaPlayer other : new java.util.ArrayList<>(LIVE)) {
                if (other == player) continue;
                LIVE.remove(other);
                try {
                    other.stop();
                } catch (Exception ignored) {
                    // Not started: nothing to stop.
                }
                try {
                    other.reset();
                } catch (Exception ignored) {
                    // Already torn down.
                }
                try {
                    other.release();
                } catch (Exception ignored) {
                    // Already released.
                }
            }
            player.setAudioAttributes(new AudioAttributes.Builder()
                    .setUsage(AudioAttributes.USAGE_MEDIA)
                    .setContentType(AudioAttributes.CONTENT_TYPE_SPEECH)
                    .build());
            player.setWakeMode(this, PowerManager.PARTIAL_WAKE_LOCK);
            player.setDataSource(file.getAbsolutePath());
            player.setOnPreparedListener(mp -> {
                if (mp != player) return;
                prepared = true;
                durationMs = mp.getDuration();
                if (seekToMs > 0) {
                    mp.seekTo(seekToMs);
                    seekToMs = -1;
                }
                mp.start();
                playing = true;
                applyRate();
                updateSession();
                notifyState();
            });
            player.setOnCompletionListener(mp -> {
                if (mp != player) return;
                android.util.Log.i("PlaybackService", "completion ch=" + chapter + " queue=" + queue.size());
                ended = true;
                lastEnded = true;
                playing = false;
                if (!queue.isEmpty()) {
                    advance();
                    return;
                }
                updateSession();
                stopSelf();
            });
            player.setOnErrorListener((mp, what, extra) -> {
                if (mp != player) return true;
                lastError = "media error " + what + "/" + extra;
                android.util.Log.e("PlaybackService", lastError);
                playing = false;
                skipOrStop();
                return true;
            });
            player.prepareAsync();
        } catch (Exception e) {
            lastError = "open failed: " + e;
            android.util.Log.e("PlaybackService", lastError);
            // A file that vanished under us is our own cache doing the evicting,
            // not a broken chapter: skipping would move the queue on by a whole
            // chapter. Ask for nothing, and let the next press re-download it.
            if (file != null && file.isFile()) {
                skipOrStop();
            } else {
                stopPlayback();
            }
        }
    }

    /** Add chapters to the end of the queue, skipping ones already there. */
    private void appendTracks(String json) {
        for (Track track : parseQueue(json)) {
            boolean known = false;
            for (Track queued : queue) {
                if (queued.chapter == track.chapter) {
                    known = true;
                    break;
                }
            }
            if (!known && track.chapter != chapter) queue.addLast(track);
        }
    }

    /** One broken chapter must not end a book-long listen: move to the next. */
    private void skipOrStop() {
        android.util.Log.i("PlaybackService", "skipOrStop ch=" + chapter + " queue=" + queue.size()
                + " err=" + lastError);
        playing = false;
        if (!queue.isEmpty()) {
            advance();
            return;
        }
        updateSession();
        stopSelf();
    }

    /** `[{"url": "...", "chapter": 674}, ...]` — anything malformed is skipped. */
    private static java.util.List<Track> parseQueue(String json) {
        java.util.List<Track> out = new java.util.ArrayList<>();
        if (json == null || json.trim().isEmpty()) return out;
        try {
            org.json.JSONArray array = new org.json.JSONArray(json);
            for (int i = 0; i < array.length(); i += 1) {
                org.json.JSONObject item = array.optJSONObject(i);
                if (item == null) continue;
                String url = item.optString("url", "");
                if (!url.isEmpty()) {
                    out.add(new Track(url, item.optInt("chapter", 0)));
                }
            }
        } catch (Exception ignored) {
            // A bad queue is the same as no queue: play this chapter and stop.
        }
        return out;
    }

    private void pause() {
        if (player != null && prepared && player.isPlaying()) {
            player.pause();
        }
        playing = false;
        updateSession();
        notifyState();
    }

    private void resume() {
        if (player != null && prepared) {
            if (ended) {
                ended = false;
                player.seekTo(0);
            }
            player.start();
            playing = true;
            updateSession();
            notifyState();
        }
    }

    private void applySeek() {
        if (player != null && prepared) {
            player.seekTo(Math.max(0, seekToMs));
            seekToMs = -1;
        }
    }

    private void setRate(float value) {
        rate = value <= 0 ? 1f : value;
        applyRate();
        updateSession();
    }

    private void applyRate() {
        // Only while actually playing: the platform refuses a speed change on a
        // preparing/prepared player and reports it as a media error.
        if (player == null || !prepared || !playing || Build.VERSION.SDK_INT < Build.VERSION_CODES.M) {
            return;
        }
        try {
            PlaybackParams params = player.getPlaybackParams();
            // Pitch is corrected by the platform below 2.2×; above that it is
            // asked to preserve pitch explicitly, because read-aloud at 2× with
            // chipmunk voices is unusable.
            params.setSpeed(rate).setPitch(1f);
            player.setPlaybackParams(params);
        } catch (Exception ignored) {
            // Some decoders reject a speed change; playing at 1× beats crashing.
        }
    }

    private void stopPlayback() {
        android.util.Log.i("PlaybackService", "stopPlayback ch=" + chapter);
        // A chapter still downloading must not start once it lands, and a new
        // play of the same one has to be free to ask for it again.
        sessionToken += 1;
        downloadingUrl = "";
        release();
        playing = false;
        prepared = false;
        ended = false;
        stopForegroundCompat();
        stopSelf();
    }

    private void release() {
        MediaPlayer old = player;
        player = null;
        // Anything still alive in this process goes quiet, not just the player
        // this instance happens to hold.
        java.util.List<MediaPlayer> doomed = new java.util.ArrayList<>(LIVE);
        LIVE.clear();
        if (old != null && !doomed.contains(old)) doomed.add(old);
        prepared = false;
        playing = false;
        for (MediaPlayer each : doomed) {
            // Detach before releasing: a callback still in flight would otherwise
            // report an error for the session that is about to replace it.
            try {
                each.setOnPreparedListener(null);
                each.setOnCompletionListener(null);
                each.setOnErrorListener(null);
            } catch (Exception ignored) {
                // Already torn down.
            }
            // Two try blocks: a `reset()` that throws must not skip `release()`,
            // or the player keeps playing under the next chapter.
            try {
                each.reset();
            } catch (Exception ignored) {
                // Nothing to reset; release below is what matters.
            }
            try {
                each.release();
            } catch (Exception ignored) {
                // Already released.
            }
        }
    }

    @Override
    public void onDestroy() {
        // Same reason as in stopPlayback(); `stopSelf()` paths end here only.
        if (current == this) sessionToken += 1;
        release();
        if (session != null) {
            session.setActive(false);
            session.release();
            session = null;
        }
        if (current == this) current = null;
        super.onDestroy();
    }

    // ------------------------------------------------------------ notification

    private void createChannel() {
        if (Build.VERSION.SDK_INT < Build.VERSION_CODES.O) {
            return;
        }
        NotificationManager manager = (NotificationManager) getSystemService(NOTIFICATION_SERVICE);
        NotificationChannel channel = new NotificationChannel(CHANNEL, "Đọc truyện",
                NotificationManager.IMPORTANCE_LOW);
        channel.setShowBadge(false);
        channel.setSound(null, null);
        manager.createNotificationChannel(channel);
    }

    private PendingIntent contentIntent() {
        Intent launch = getPackageManager().getLaunchIntentForPackage(getPackageName());
        if (launch == null) {
            return null;
        }
        launch.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK | Intent.FLAG_ACTIVITY_SINGLE_TOP);
        return PendingIntent.getActivity(this, 0, launch,
                PendingIntent.FLAG_UPDATE_CURRENT | PendingIntent.FLAG_IMMUTABLE);
    }

    private PendingIntent actionIntent(String action, int requestCode) {
        Intent intent = new Intent(this, PlaybackService.class).setAction(action);
        return PendingIntent.getService(this, requestCode, intent,
                PendingIntent.FLAG_UPDATE_CURRENT | PendingIntent.FLAG_IMMUTABLE);
    }

    private Notification build() {
        Notification.Builder builder = Build.VERSION.SDK_INT >= Build.VERSION_CODES.O
                ? new Notification.Builder(this, CHANNEL)
                : new Notification.Builder(this);
        builder.setContentTitle(title)
                .setContentText(subtitle)
                .setSmallIcon(android.R.drawable.ic_media_play)
                .setOngoing(playing)
                .setOnlyAlertOnce(true)
                .setShowWhen(false)
                .setVisibility(Notification.VISIBILITY_PUBLIC)
                .addAction(new Notification.Action.Builder(
                        android.R.drawable.ic_media_previous, "Trước",
                        actionIntent(ACTION_PREVIOUS, 11)).build());
        if (playing) {
            builder.addAction(new Notification.Action.Builder(
                    android.R.drawable.ic_media_pause, "Tạm dừng",
                    actionIntent(ACTION_PAUSE, 12)).build());
        } else {
            builder.addAction(new Notification.Action.Builder(
                    android.R.drawable.ic_media_play, "Tiếp tục",
                    actionIntent(ACTION_RESUME, 13)).build());
        }
        builder.addAction(new Notification.Action.Builder(
                android.R.drawable.ic_menu_close_clear_cancel, "Dừng",
                actionIntent(ACTION_STOP, 14)).build());
        PendingIntent content = contentIntent();
        if (content != null) {
            builder.setContentIntent(content);
        }
        return builder.build();
    }

    private void notifyState() {
        NotificationManager manager = (NotificationManager) getSystemService(NOTIFICATION_SERVICE);
        try {
            manager.notify(NOTIFICATION_ID, build());
        } catch (Exception ignored) {
            // Notification permission denied on Android 13+: the service still
            // plays, and the lock-screen controls come from the media session.
        }
    }

    private void startForegroundCompat() {
        Notification notification = build();
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.Q) {
            startForeground(NOTIFICATION_ID, notification,
                    android.content.pm.ServiceInfo.FOREGROUND_SERVICE_TYPE_MEDIA_PLAYBACK);
        } else {
            startForeground(NOTIFICATION_ID, notification);
        }
    }

    private void stopForegroundCompat() {
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.N) {
            stopForeground(STOP_FOREGROUND_REMOVE);
        } else {
            stopForeground(true);
        }
    }

    private void updateSession() {
        if (session == null) {
            return;
        }
        MediaSession playback = session;
        playback.setMetadata(new android.media.MediaMetadata.Builder()
                .putString(android.media.MediaMetadata.METADATA_KEY_TITLE, title)
                .putString(android.media.MediaMetadata.METADATA_KEY_ARTIST, subtitle)
                .putLong(android.media.MediaMetadata.METADATA_KEY_DURATION, durationMs)
                .build());
        playback.setPlaybackState(new PlaybackState.Builder()
                .setActions(PlaybackState.ACTION_PLAY | PlaybackState.ACTION_PAUSE
                        | PlaybackState.ACTION_PLAY_PAUSE | PlaybackState.ACTION_STOP
                        | PlaybackState.ACTION_SEEK_TO)
                .setState(playing ? PlaybackState.STATE_PLAYING : PlaybackState.STATE_PAUSED,
                        player == null ? 0 : player.getCurrentPosition(), rate)
                .build());
    }
}
