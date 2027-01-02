package hq.board;

import android.Manifest;
import android.annotation.SuppressLint;
import android.app.Activity;
import android.app.NotificationManager;
import android.content.ActivityNotFoundException;
import android.content.Intent;
import android.content.res.Configuration;
import android.graphics.Insets;
import android.net.Uri;
import android.os.Bundle;
import android.os.PowerManager;
import android.provider.Settings;
import android.view.Gravity;
import android.view.View;
import android.view.WindowInsets;
import android.view.WindowInsetsController;
import android.webkit.RenderProcessGoneDetail;
import android.webkit.WebResourceError;
import android.webkit.WebResourceRequest;
import android.webkit.WebResourceResponse;
import android.webkit.WebView;
import android.webkit.WebViewClient;
import android.widget.Button;
import android.widget.FrameLayout;
import android.widget.LinearLayout;
import android.widget.TextView;

/** The HQ board, full screen. Only the board's own address opens here; other links go to their own app. */
public final class MainActivity extends Activity {
    static volatile boolean visible; // he has the board open (or it is loading), not the "does not answer" screen
    private WebView web;
    private View offline;
    private TextView why;
    private boolean failed, loaded, started;

    @Override
    protected void onCreate(Bundle state) {
        super.onCreate(state);
        CheckJob.channel(this);
        CheckJob.start(this);
        FrameLayout root = new FrameLayout(this);
        root.addView(web = board());
        root.addView(offline = offline());
        root.setOnApplyWindowInsetsListener((v, all) -> {
            Insets in = all.getInsets(WindowInsets.Type.systemBars() | WindowInsets.Type.displayCutout() | WindowInsets.Type.ime());
            v.setPadding(in.left, in.top, in.right, in.bottom);
            return WindowInsets.CONSUMED;
        });
        setContentView(root);
        boolean night = (getResources().getConfiguration().uiMode & Configuration.UI_MODE_NIGHT_MASK) == Configuration.UI_MODE_NIGHT_YES;
        int dark = WindowInsetsController.APPEARANCE_LIGHT_STATUS_BARS | WindowInsetsController.APPEARANCE_LIGHT_NAVIGATION_BARS;
        root.getWindowInsetsController().setSystemBarsAppearance(night ? 0 : dark, dark);
        load();
        if (state == null) ask();
    }

    /** Once: may it alert him, and may the check run on time while the phone sleeps? */
    private void ask() {
        if (!getSystemService(NotificationManager.class).areNotificationsEnabled()) {
            requestPermissions(new String[] {Manifest.permission.POST_NOTIFICATIONS}, 1);
        } else {
            askBattery();
        }
    }

    @Override
    public void onRequestPermissionsResult(int code, String[] names, int[] results) {
        if (getSystemService(NotificationManager.class).areNotificationsEnabled()) askBattery();
    }

    @SuppressLint("BatteryLife")
    private void askBattery() {
        if (getPreferences(MODE_PRIVATE).getBoolean("asked", false)
                || getSystemService(PowerManager.class).isIgnoringBatteryOptimizations(getPackageName())) return;
        getPreferences(MODE_PRIVATE).edit().putBoolean("asked", true).apply();
        startActivity(new Intent(Settings.ACTION_REQUEST_IGNORE_BATTERY_OPTIMIZATIONS, Uri.parse("package:" + getPackageName())));
    }

    private void load() {
        failed = loaded = false;
        look();
        web.loadUrl(CheckJob.url(this) + "/");
    }

    @SuppressLint("SetJavaScriptEnabled") // only the board's own script runs: see CSP in scripts/hq_board.py
    private WebView board() {
        WebView view = new WebView(this);
        view.setBackgroundColor(getColor(R.color.page));
        view.getSettings().setJavaScriptEnabled(true);
        view.getSettings().setAllowFileAccess(false);
        view.getSettings().setAllowContentAccess(false);
        view.setWebViewClient(new WebViewClient() {
            @Override
            public boolean shouldOverrideUrlLoading(WebView v, WebResourceRequest r) {
                Uri home = Uri.parse(CheckJob.url(MainActivity.this)), to = r.getUrl();
                if (home.getScheme().equals(to.getScheme()) && home.getAuthority().equals(to.getAuthority())) return false;
                if ("https".equals(to.getScheme())) {
                    try {
                        startActivity(new Intent(Intent.ACTION_VIEW, to));
                    } catch (ActivityNotFoundException e) {
                        // no browser on this phone: stay on the board
                    }
                }
                return true;
            }

            @Override
            public void onReceivedError(WebView v, WebResourceRequest r, WebResourceError e) {
                if (r.isForMainFrame()) fail("The Mac mini does not answer.\nIs Tailscale on, on this phone?");
            }

            @Override
            public void onReceivedHttpError(WebView v, WebResourceRequest r, WebResourceResponse e) {
                if (r.isForMainFrame()) fail("The board said no (" + e.getStatusCode() + ").\nOnly your own Tailscale account may open it.");
            }

            @Override
            public void onPageFinished(WebView v, String url) {
                if (failed) return;
                offline.setVisibility(View.GONE);
                web.setVisibility(View.VISIBLE);
                loaded = true;
                look();
            }

            @Override
            public boolean onRenderProcessGone(WebView v, RenderProcessGoneDetail d) {
                recreate();
                return true;
            }
        });
        return view;
    }

    private void fail(String words) {
        failed = true;
        loaded = false;
        look();
        why.setText(words);
        web.setVisibility(View.INVISIBLE);
        offline.setVisibility(View.VISIBLE);
    }

    private View offline() {
        int gap = Math.round(24 * getResources().getDisplayMetrics().density);
        LinearLayout box = new LinearLayout(this);
        box.setOrientation(LinearLayout.VERTICAL);
        box.setGravity(Gravity.CENTER);
        box.setPadding(gap, gap, gap, gap);
        why = new TextView(this);
        why.setTextSize(17);
        why.setTextColor(getColor(R.color.text));
        why.setGravity(Gravity.CENTER);
        why.setPadding(0, 0, 0, gap);
        Button again = new Button(this);
        again.setText("Try again");
        again.setOnClickListener(v -> load());
        box.addView(why);
        box.addView(again, new LinearLayout.LayoutParams(LinearLayout.LayoutParams.WRAP_CONTENT, LinearLayout.LayoutParams.WRAP_CONTENT));
        box.setVisibility(View.GONE);
        return box;
    }

    private void look() {
        visible = started && !failed;
        if (started && loaded) getSystemService(NotificationManager.class).cancelAll();
    }

    @Override
    protected void onStart() {
        super.onStart();
        started = true;
        look();
        if (failed) load();
    }

    @Override
    protected void onStop() {
        if (loaded) CheckJob.seen(this);
        started = false;
        look();
        super.onStop();
    }

    @Override
    protected void onDestroy() {
        web.destroy();
        super.onDestroy();
    }
}
