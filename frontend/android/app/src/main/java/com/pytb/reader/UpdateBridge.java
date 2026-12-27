package com.pytb.reader;

import android.app.PendingIntent;
import android.content.BroadcastReceiver;
import android.content.Context;
import android.content.Intent;
import android.content.IntentFilter;
import android.content.pm.PackageInfo;
import android.content.pm.PackageInstaller;
import android.net.Uri;
import android.os.Build;
import android.provider.Settings;
import android.webkit.JavascriptInterface;
import android.webkit.WebView;

import androidx.core.content.ContextCompat;

import org.json.JSONObject;

import java.io.File;
import java.io.FileInputStream;
import java.io.FileOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.io.OutputStream;
import java.net.HttpURLConnection;
import java.net.URL;
import java.security.MessageDigest;
import java.util.Locale;
import java.util.regex.Pattern;

/**
 * Downloads the next APK from the server and hands it to the system installer.
 *
 * <p>Android never lets a sideloaded app install anything without one
 * confirmation screen — that needs {@code UPDATE_PACKAGES_WITHOUT_USER_ACTION},
 * a signature|privileged permission. What is possible is the whole rest of the
 * journey: fetch the file, prove it is intact, and open the system's "Update
 * app?" prompt. That is what MoMo and every other self-updating sideload does.
 *
 * <p>Three details are load-bearing and were each a bug somewhere before:
 *
 * <ul>
 *   <li>the checksum is verified <em>here</em>, not in the page: a file only
 *       reaches {@link PackageInstaller} after its sha256 matches the published
 *       one, so a truncated download or a man-in-the-middle on the plain-HTTP LAN
 *       turns into a clean failure instead of an install attempt;</li>
 *   <li>the install {@link PendingIntent} must be {@code FLAG_MUTABLE} from
 *       Android 12 on, or {@code commit()} throws — the system writes the status
 *       into it;</li>
 *   <li>a dropped download resumes: the partial file is kept as {@code .part}
 *       and the retry asks for {@code Range: bytes=<size>-}.</li>
 * </ul>
 *
 * <p>Progress is reported into the page as plain globals
 * ({@code window.__pytbUpdate*}) rather than through a callback object: the same
 * one-way style as {@code window.__pytbMediaKey}, and it keeps working after a
 * reload.
 */
public class UpdateBridge {

    /** How the bridge talks back to the page. */
    public interface Page {
        void run(String js);
    }

    private static final String APK_DIR = "apk";
    private static final Pattern APK_NAME =
            Pattern.compile("^py-translate-book-\\d+(\\.\\d+)*\\.apk$");
    private static final String ACTION_STATUS = "com.pytb.reader.INSTALL_STATUS";
    private static final int CHUNK = 128 * 1024;

    private final Context context;
    private final WebView webView;
    private final Page page;
    private final BroadcastReceiver statusReceiver;

    private volatile Thread worker;
    private volatile HttpURLConnection connection;

    UpdateBridge(Context context, WebView webView, Page page) {
        this.context = context;
        this.webView = webView;
        this.page = page;
        this.statusReceiver = new BroadcastReceiver() {
            @Override
            public void onReceive(Context ctx, Intent intent) {
                onInstallStatus(intent);
            }
        };
        // Runtime registration, not the manifest: the status only ever comes back
        // to this process, and an exported receiver would be a way in: another app
        // could send a "confirm" intent of its own, which this one would start.
        // ContextCompat closes it before Android 13 too, with a signature permission.
        ContextCompat.registerReceiver(context, statusReceiver, new IntentFilter(ACTION_STATUS),
                ContextCompat.RECEIVER_NOT_EXPORTED);
    }

    void release() {
        cancel();
        try {
            context.unregisterReceiver(statusReceiver);
        } catch (IllegalArgumentException ignored) {
            // Already gone.
        }
    }

    // ------------------------------------------------------------------ state

    /** What the page needs to decide whether to offer an update at all. */
    @JavascriptInterface
    public String info() {
        JSONObject out = new JSONObject();
        try {
            PackageInfo self = context.getPackageManager()
                    .getPackageInfo(context.getPackageName(), 0);
            out.put("versionCode", Build.VERSION.SDK_INT >= Build.VERSION_CODES.P
                    ? self.getLongVersionCode() : self.versionCode);
            out.put("versionName", self.versionName == null ? "" : self.versionName);
            out.put("canInstall", canInstall());
            out.put("downloading", worker != null && worker.isAlive());
            out.put("apkDir", apkDir().getAbsolutePath());
        } catch (Exception e) {
            return "{\"error\":\"" + escape(e.getMessage()) + "\"}";
        }
        return out.toString();
    }

    @JavascriptInterface
    public boolean canInstall() {
        return Build.VERSION.SDK_INT < Build.VERSION_CODES.O
                || context.getPackageManager().canRequestPackageInstalls();
    }

    /** Opens the per-app "install unknown apps" switch; the user grants it once. */
    @JavascriptInterface
    public void requestInstallPermission() {
        try {
            Intent intent = new Intent(Settings.ACTION_MANAGE_UNKNOWN_APP_SOURCES,
                    Uri.parse("package:" + context.getPackageName()));
            intent.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK);
            context.startActivity(intent);
        } catch (Exception e) {
            state("error", "Không mở được màn hình cấp quyền: " + e.getMessage());
        }
    }

    // --------------------------------------------------------------- download

    @JavascriptInterface
    public void download(final String url, final String sha256, final String fileName) {
        final Thread previous = worker;
        cancel();
        if (!APK_NAME.matcher(String.valueOf(fileName)).matches()) {
            state("error", "Tên file APK không hợp lệ.");
            return;
        }
        Uri parsed = Uri.parse(String.valueOf(url));
        String scheme = parsed.getScheme() == null ? "" : parsed.getScheme().toLowerCase(Locale.ROOT);
        if (!scheme.equals("http") && !scheme.equals("https")) {
            state("error", "Địa chỉ tải không hợp lệ.");
            return;
        }
        if (sha256 == null || sha256.trim().isEmpty()) {
            state("error", "Thiếu mã sha256 của bản cập nhật.");
            return;
        }
        Thread next = new Thread(() -> {
            // Both write the same .part: the cancelled one has to be gone first.
            if (previous != null) {
                try {
                    previous.join();
                } catch (InterruptedException e) {
                    return;
                }
            }
            fetch(parsed.toString(), sha256, fileName);
        }, "pytb-apk");
        worker = next;
        next.start();
    }

    @JavascriptInterface
    public void cancel() {
        HttpURLConnection open = connection;
        if (open != null) {
            open.disconnect();
        }
        Thread running = worker;
        worker = null;
        if (running != null) {
            running.interrupt();
        }
        state("idle", "");
    }

    /** Is the calling download still the one the page is waiting for? */
    private boolean isCurrent() {
        return Thread.currentThread() == worker;
    }

    private void fetch(String url, String sha256, String fileName) {
        File dir = apkDir();
        File partial = new File(dir, fileName + ".part");
        File target = new File(dir, fileName);
        try {
            if (!dir.isDirectory() && !dir.mkdirs()) {
                state("error", "Không tạo được thư mục tải về.");
                return;
            }
            long have = partial.isFile() ? partial.length() : 0;
            if (target.isFile() && sha256.equalsIgnoreCase(digestOf(target))) {
                state("ready", fileName);
                return;
            }
            // Killed between the last byte and the rename: nothing is left to
            // ask for, and a Range past the end only ever answers 416.
            if (have > 0 && sha256.equalsIgnoreCase(digestOf(partial))
                    && partial.renameTo(target)) {
                state("ready", fileName);
                return;
            }
            if (!isCurrent()) return;
            HttpURLConnection http = (HttpURLConnection) new URL(url).openConnection();
            connection = http;
            http.setConnectTimeout(15000);
            http.setReadTimeout(30000);
            http.setInstanceFollowRedirects(true);
            if (have > 0) {
                http.setRequestProperty("Range", "bytes=" + have + "-");
            }
            int code = http.getResponseCode();
            boolean resuming = code == HttpURLConnection.HTTP_PARTIAL && have > 0;
            if (code != HttpURLConnection.HTTP_OK && !resuming) {
                // 416: the kept part does not fit this file, so a retry with it
                // would fail the same way for ever.
                if (code == 416) partial.delete();
                http.disconnect();
                if (!isCurrent()) return;
                state("error", "Máy chủ trả về " + code + ".");
                return;
            }
            if (!resuming) {
                have = 0;
            }
            // Not getContentLengthLong(): Android 6 does not have it.
            long total = have + http.getContentLength();
            state("downloading", "0");
            try (InputStream in = http.getInputStream();
                 OutputStream out = new FileOutputStream(partial, resuming)) {
                byte[] buffer = new byte[CHUNK];
                long done = have;
                int reported = -1;
                int read;
                while ((read = in.read(buffer)) > 0) {
                    if (!isCurrent() || Thread.currentThread().isInterrupted()) {
                        return;
                    }
                    out.write(buffer, 0, read);
                    done += read;
                    int pct = total > 0 ? (int) Math.min(100, done * 100 / total) : 0;
                    if (pct / 2 != reported / 2) {
                        reported = pct;
                        state("downloading", Integer.toString(pct));
                    }
                }
            } finally {
                http.disconnect();
            }
            if (!isCurrent()) return;
            if (!sha256.equalsIgnoreCase(digestOf(partial))) {
                // Keep nothing: a corrupt file that matches the name is exactly
                // what a retry must not resume from.
                partial.delete();
                state("error", "File tải về bị hỏng (sai sha256).");
                return;
            }
            if (target.exists() && !target.delete()) {
                state("error", "Không ghi đè được file cũ.");
                return;
            }
            if (!partial.renameTo(target)) {
                state("error", "Không đổi tên được file tải về.");
                return;
            }
            state("ready", fileName);
        } catch (IOException e) {
            if (isCurrent()) {
                state("error", "Mất kết nối khi đang tải: " + e.getMessage());
            }
        } finally {
            if (isCurrent()) connection = null;
        }
    }

    // ---------------------------------------------------------------- install

    @JavascriptInterface
    public void install(String fileName) {
        if (!APK_NAME.matcher(String.valueOf(fileName)).matches()) {
            state("error", "Tên file APK không hợp lệ.");
            return;
        }
        File apk = new File(apkDir(), fileName);
        if (!apk.isFile()) {
            state("error", "Chưa có file APK để cài.");
            return;
        }
        if (!canInstall()) {
            state("permission", "");
            requestInstallPermission();
            return;
        }
        PackageInstaller installer = context.getPackageManager().getPackageInstaller();
        try {
            PackageInstaller.SessionParams params = new PackageInstaller.SessionParams(
                    PackageInstaller.SessionParams.MODE_FULL_INSTALL);
            int sessionId = installer.createSession(params);
            try (PackageInstaller.Session session = installer.openSession(sessionId)) {
                try (InputStream in = new FileInputStream(apk);
                     OutputStream out = session.openWrite("pytb.apk", 0, apk.length())) {
                    byte[] buffer = new byte[CHUNK];
                    int read;
                    while ((read = in.read(buffer)) > 0) {
                        out.write(buffer, 0, read);
                    }
                    session.fsync(out);
                }
                Intent callback = new Intent(ACTION_STATUS).setPackage(context.getPackageName());
                // FLAG_MUTABLE is mandatory from Android 12: the system writes the
                // result into the intent it is handed, and an immutable one makes
                // commit() throw instead of returning.
                PendingIntent pending = PendingIntent.getBroadcast(context, sessionId, callback,
                        PendingIntent.FLAG_UPDATE_CURRENT | PendingIntent.FLAG_MUTABLE);
                session.commit(pending.getIntentSender());
            }
            state("installing", "");
        } catch (Exception e) {
            state("error", "Không mở được phiên cài: " + e.getMessage());
        }
    }

    private void onInstallStatus(Intent intent) {
        int status = intent.getIntExtra(PackageInstaller.EXTRA_STATUS,
                PackageInstaller.STATUS_FAILURE);
        if (status == PackageInstaller.STATUS_PENDING_USER_ACTION) {
            // "Update app?" — the one screen Android insists on. It has to be
            // started from here, and it replaces this activity on success.
            Intent confirm = intent.getParcelableExtra(Intent.EXTRA_INTENT);
            if (confirm != null) {
                confirm.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK);
                try {
                    context.startActivity(confirm);
                    state("confirm", "");
                } catch (Exception e) {
                    state("error", "Không mở được hộp thoại cài: " + e.getMessage());
                }
            }
            return;
        }
        if (status == PackageInstaller.STATUS_SUCCESS) {
            state("installed", "");
            return;
        }
        String message = intent.getStringExtra(PackageInstaller.EXTRA_STATUS_MESSAGE);
        state("error", message == null || message.isEmpty() ? "Cài đặt thất bại." : message);
    }

    // ----------------------------------------------------------------- detail

    private File apkDir() {
        File base = context.getExternalFilesDir(null);
        if (base == null) {
            base = context.getFilesDir();
        }
        return new File(base, APK_DIR);
    }

    private static String digestOf(File file) throws IOException {
        try {
            MessageDigest digest = MessageDigest.getInstance("SHA-256");
            try (InputStream in = new FileInputStream(file)) {
                byte[] buffer = new byte[CHUNK];
                int read;
                while ((read = in.read(buffer)) > 0) {
                    digest.update(buffer, 0, read);
                }
            }
            StringBuilder hex = new StringBuilder();
            for (byte cell : digest.digest()) {
                hex.append(String.format(Locale.ROOT, "%02x", cell));
            }
            return hex.toString();
        } catch (java.security.NoSuchAlgorithmException e) {
            throw new IOException("SHA-256 unavailable", e);
        }
    }

    /** One place that tells the page (and only the page) what just happened. */
    private void state(final String status, final String detail) {
        final String js = "(function(){try{var f=window.__pytbUpdateState;if(f)f("
                + quote(status) + "," + quote(detail) + ");}catch(e){}})();";
        page.run(js);
    }

    private static String quote(String value) {
        StringBuilder out = new StringBuilder("'");
        for (char cell : String.valueOf(value == null ? "" : value).toCharArray()) {
            // The installer's messages span lines; a raw line break ends the
            // literal and the whole script is thrown away.
            if (cell == '\n' || cell == '\r' || cell == (char) 0x2028 || cell == (char) 0x2029) {
                out.append(' ');
                continue;
            }
            if (cell == '\'' || cell == '\\') {
                out.append('\\');
            }
            out.append(cell);
        }
        return out.append('\'').toString();
    }

    private static String escape(String value) {
        return String.valueOf(value).replace("\"", "'");
    }
}
