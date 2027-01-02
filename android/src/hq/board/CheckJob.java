package hq.board;

import android.app.Notification;
import android.app.NotificationChannel;
import android.app.NotificationManager;
import android.app.PendingIntent;
import android.app.job.JobInfo;
import android.app.job.JobParameters;
import android.app.job.JobScheduler;
import android.app.job.JobService;
import android.content.ComponentName;
import android.content.Context;
import android.content.Intent;
import android.content.SharedPreferences;
import android.content.pm.PackageManager;
import android.net.Uri;
import android.os.PersistableBundle;
import android.service.notification.StatusBarNotification;
import android.util.Log;
import java.io.IOException;
import java.io.InputStream;
import java.net.HttpURLConnection;
import java.net.URL;
import java.nio.charset.StandardCharsets;
import java.util.Collections;
import java.util.HashSet;
import java.util.LinkedHashMap;
import java.util.Map;
import java.util.Set;
import java.util.regex.Matcher;
import java.util.regex.Pattern;
import org.json.JSONArray;
import org.json.JSONException;
import org.json.JSONObject;

/** Asks the board every 15 minutes what waits for him, and tells him once per decision or blocked chat. No push service. */
public final class CheckJob extends JobService {
    private static final String CHANNEL = "decisions";
    private static final int EVERY = 1, NOW = 2, NOTE = 1;
    private static final Pattern TOKEN = Pattern.compile("name=\"hq-token\" content=\"([^\"]+)\"");

    /** Keeps the check going, also after a restart of the phone. Asking again does not restart the clock. */
    static void start(Context c) {
        JobScheduler jobs = c.getSystemService(JobScheduler.class);
        if (jobs.getPendingJob(EVERY) == null) {
            jobs.schedule(new JobInfo.Builder(EVERY, new ComponentName(c, CheckJob.class))
                    .setPeriodic(15 * 60_000L).setRequiredNetworkType(JobInfo.NETWORK_TYPE_ANY).setPersisted(true).build());
        }
    }

    /** He has just looked at the board: remember what is on it, without an alert. */
    static void seen(Context c) {
        PersistableBundle quiet = new PersistableBundle();
        quiet.putBoolean("quiet", true);
        c.getSystemService(JobScheduler.class).schedule(new JobInfo.Builder(NOW, new ComponentName(c, CheckJob.class))
                .setRequiredNetworkType(JobInfo.NETWORK_TYPE_ANY).setOverrideDeadline(1000).setExtras(quiet).build());
    }

    static void channel(Context c) {
        NotificationChannel channel = new NotificationChannel(CHANNEL, "Waiting for you", NotificationManager.IMPORTANCE_HIGH);
        channel.setDescription("A decision, or a chat that needs a password, an approval or an answer");
        c.getSystemService(NotificationManager.class).createNotificationChannel(channel);
    }

    static String url(Context c) {
        try {
            return c.getPackageManager().getApplicationInfo(c.getPackageName(), PackageManager.GET_META_DATA).metaData.getString("hq.url");
        } catch (PackageManager.NameNotFoundException e) {
            throw new IllegalStateException(e);
        }
    }

    @Override
    public boolean onStartJob(JobParameters job) {
        new Thread(() -> {
            try {
                check(job.getExtras().getBoolean("quiet") || MainActivity.visible);
            } catch (IOException | JSONException | RuntimeException e) {
                Log.w("hq", "no answer from the board: " + e.getClass().getSimpleName()); // Tailscale off or Mac asleep: next time
            }
            jobFinished(job, false);
        }).start();
        return true;
    }

    @Override
    public boolean onStopJob(JobParameters job) {
        return false;
    }

    private void check(boolean quiet) throws IOException, JSONException {
        Matcher token = TOKEN.matcher(get("/", ""));
        if (!token.find()) throw new IOException("no token");
        JSONObject answer = new JSONObject(get("/api/waiting", token.group(1)));
        JSONArray turns = answer.getJSONArray("turns");
        boolean sure = answer.getBoolean("sure");
        Map<String, JSONObject> open = new LinkedHashMap<>();
        for (int i = 0; i < turns.length(); i++) open.put(turns.getJSONObject(i).getString("key"), turns.getJSONObject(i));
        SharedPreferences saved = getSharedPreferences("told", MODE_PRIVATE);
        Set<String> told = new HashSet<>(saved.getStringSet("keys", Collections.emptySet()));
        NotificationManager notes = getSystemService(NotificationManager.class);
        if (!quiet) {
            for (String key : Waiting.fresh(told, open.keySet())) notes.notify(key, NOTE, note(open.get(key)));
        }
        for (StatusBarNotification shown : notes.getActiveNotifications()) { // answered somewhere else: take it away
            if (sure && shown.getTag() != null && !open.containsKey(shown.getTag())) notes.cancel(shown.getTag(), NOTE);
        }
        saved.edit().putStringSet("keys", Waiting.remember(told, open.keySet(), sure)).apply();
    }

    /** Names the computer and what it needs. A tap opens the chat in T3 Code, or the board for a decision. */
    private Notification note(JSONObject turn) throws JSONException {
        String title = turn.getString("title"), text = turn.getString("text"), link = turn.getString("link");
        Intent answer = link.startsWith("https://app.t3.codes/threads/")
                ? new Intent(Intent.ACTION_VIEW, Uri.parse(link)) : new Intent(this, MainActivity.class);
        PendingIntent tap = PendingIntent.getActivity(this, turn.getString("key").hashCode(), answer, PendingIntent.FLAG_IMMUTABLE);
        Notification.Builder locked = new Notification.Builder(this, CHANNEL).setSmallIcon(R.drawable.mark).setContentTitle(title);
        return new Notification.Builder(this, CHANNEL).setSmallIcon(R.drawable.mark).setColor(getColor(R.color.you))
                .setContentTitle(title).setContentText(text).setStyle(new Notification.BigTextStyle().bigText(text))
                .setContentIntent(tap).setAutoCancel(true)
                .setVisibility(Notification.VISIBILITY_PRIVATE).setPublicVersion(locked.build()).build();
    }

    private String get(String path, String token) throws IOException {
        HttpURLConnection conn = (HttpURLConnection) new URL(url(this) + path).openConnection();
        try {
            conn.setConnectTimeout(20_000);
            conn.setReadTimeout(60_000);
            conn.setInstanceFollowRedirects(false);
            conn.setRequestProperty("X-HQ-Token", token);
            if (conn.getResponseCode() != 200) throw new IOException("status " + conn.getResponseCode());
            try (InputStream in = conn.getInputStream()) {
                return new String(in.readAllBytes(), StandardCharsets.UTF_8);
            }
        } finally {
            conn.disconnect();
        }
    }
}
