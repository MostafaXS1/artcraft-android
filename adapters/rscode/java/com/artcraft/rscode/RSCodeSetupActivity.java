package com.artcraft.rscode;

import android.app.Activity;
import android.content.Context;
import android.content.Intent;
import android.content.res.ColorStateList;
import android.content.res.Configuration;
import android.graphics.Color;
import android.graphics.Typeface;
import android.graphics.drawable.GradientDrawable;
import android.os.Build;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.text.TextUtils;
import android.util.TypedValue;
import android.view.Gravity;
import android.view.View;
import android.view.ViewGroup;
import android.view.Window;
import android.view.WindowInsets;
import android.widget.FrameLayout;
import android.widget.LinearLayout;
import android.widget.ProgressBar;
import android.widget.ScrollView;
import android.widget.TextView;

import java.io.File;
import java.io.FileInputStream;
import java.io.FileOutputStream;
import java.io.IOException;
import java.nio.charset.StandardCharsets;

/**
 * First-launch setup for RSCode on Android. Lets the user choose the Termux app or a
 * self-contained proot container (Debian, Fedora, Alpine or Arch Linux), then installs the
 * selected container with a polished progress screen before starting the workbench.
 */
public final class RSCodeSetupActivity extends Activity {
    static final String BACKEND_FILE = "linux-backend.conf";

    private static final int COLOR_BG_TOP = 0xFF141922;
    private static final int COLOR_BG_BOTTOM = 0xFF0B0E13;
    private static final int COLOR_CARD = 0xFF181D26;
    private static final int COLOR_CARD_SELECTED = 0xFF17263F;
    private static final int COLOR_BORDER = 0xFF2B3443;
    private static final int COLOR_TEXT = 0xFFF3F6FB;
    private static final int COLOR_MUTED = 0xFFA6B1C4;
    private static final int COLOR_DIM = 0xFF7C889E;
    private static final int COLOR_ACCENT = 0xFF3B82F6;
    private static final int COLOR_GREEN = 0xFF1F9D74;

    private final Handler ui = new Handler(Looper.getMainLooper());
    private String page = "chooser";
    private String selected = null;
    private ProgressBar progressBar;
    private TextView phaseView;
    private TextView percentView;
    private TextView bytesView;
    private TextView logView;
    private ScrollView logScroll;

    private final Runnable ticker = new Runnable() {
        @Override
        public void run() {
            if (!"progress".equals(page)) return;
            if (RSCodeProotInstaller.failed) {
                page = "error";
                render();
                return;
            }
            if (!RSCodeProotInstaller.running && RSCodeProotInstaller.succeeded) {
                page = "success";
                render();
                return;
            }
            updateProgress();
            ui.postDelayed(this, 120);
        }
    };

    static String readBackend(Context context) {
        File file = new File(context.getFilesDir(), BACKEND_FILE);
        if (!file.isFile()) return "";
        try (FileInputStream in = new FileInputStream(file)) {
            byte[] data = new byte[(int) Math.min(256, file.length())];
            int read = in.read(data);
            return read <= 0 ? "" : new String(data, 0, read, StandardCharsets.UTF_8).trim();
        } catch (IOException error) {
            return "";
        }
    }

    static void writeBackend(Context context, String value) {
        try (FileOutputStream out = new FileOutputStream(new File(context.getFilesDir(), BACKEND_FILE))) {
            out.write(value.getBytes(StandardCharsets.UTF_8));
        } catch (IOException ignored) {
        }
    }

    static boolean isProotBackend(Context context) {
        return readBackend(context).startsWith("proot:");
    }

    static boolean isBackendReady(Context context) {
        String backend = readBackend(context);
        if ("termux".equals(backend)) return true;
        if (backend.startsWith("proot:")) {
            String id = backend.substring("proot:".length());
            return RSCodeProotInstaller.distro(id) != null && RSCodeProotInstaller.isInstalled(context, id);
        }
        return false;
    }

    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);
        setupWindow();
        if (isBackendReady(this)) {
            launchRSCode();
            return;
        }
        page = "chooser";
        render();
    }

    @Override
    protected void onResume() {
        super.onResume();
        if ("progress".equals(page)) {
            ui.removeCallbacks(ticker);
            ui.post(ticker);
        }
    }

    @Override
    protected void onPause() {
        ui.removeCallbacks(ticker);
        super.onPause();
    }

    @Override
    protected void onDestroy() {
        ui.removeCallbacks(ticker);
        super.onDestroy();
    }

    @Override
    public void onConfigurationChanged(Configuration newConfig) {
        super.onConfigurationChanged(newConfig);
        render();
    }

    @Override
    public void onBackPressed() {
        if ("distros".equals(page)) {
            page = "chooser";
            render();
        } else if ("error".equals(page)) {
            page = "distros";
            render();
        } else if ("progress".equals(page)) {
            if (!RSCodeProotInstaller.running) {
                page = "distros";
                render();
            }
        } else if ("chooser".equals(page)) {
            super.onBackPressed();
        }
    }

    private void setupWindow() {
        Window window = getWindow();
        window.setStatusBarColor(Color.TRANSPARENT);
        window.setNavigationBarColor(Color.TRANSPARENT);
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.Q) {
            window.setNavigationBarContrastEnforced(false);
        }
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.R) {
            window.setDecorFitsSystemWindows(false);
        }
    }

    private void launchRSCode() {
        Intent intent = new Intent(this, RSCodeActivity.class);
        startActivity(intent);
        finish();
        overridePendingTransition(android.R.anim.fade_in, android.R.anim.fade_out);
    }

    private void finishWithBackend(String value) {
        writeBackend(this, value);
        launchRSCode();
    }

    private int dp(float value) {
        return Math.round(TypedValue.applyDimension(TypedValue.COMPLEX_UNIT_DIP, value, getResources().getDisplayMetrics()));
    }

    private void render() {
        ui.removeCallbacks(ticker);
        if ("chooser".equals(page)) renderChooser();
        else if ("distros".equals(page)) renderDistros();
        else if ("progress".equals(page)) renderProgress();
        else if ("success".equals(page)) renderSuccess();
        else renderError();
    }

    private FrameLayout baseLayout() {
        FrameLayout frame = new FrameLayout(this);
        GradientDrawable background = new GradientDrawable(GradientDrawable.Orientation.TL_BR, new int[]{COLOR_BG_TOP, COLOR_BG_BOTTOM});
        frame.setBackground(background);
        frame.setOnApplyWindowInsetsListener((view, insets) -> {
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.R) {
                android.graphics.Insets bars = insets.getInsets(WindowInsets.Type.systemBars() | WindowInsets.Type.displayCutout());
                view.setPadding(bars.left, bars.top, bars.right, bars.bottom);
            }
            return insets;
        });
        return frame;
    }

    private LinearLayout column(FrameLayout frame, boolean scrollable) {
        int screenWidthDp = getResources().getConfiguration().screenWidthDp;
        int side = Math.max(dp(18), Math.round((screenWidthDp - 540) * getResources().getDisplayMetrics().density / 2f));
        LinearLayout column = new LinearLayout(this);
        column.setOrientation(LinearLayout.VERTICAL);
        column.setPadding(side, dp(22), side, dp(26));
        if (scrollable) {
            ScrollView scroll = new ScrollView(this);
            scroll.setFillViewport(true);
            scroll.setClipToPadding(false);
            scroll.addView(column, new ViewGroup.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT));
            frame.addView(scroll, new FrameLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT));
        } else {
            frame.addView(column, new FrameLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT));
        }
        return column;
    }

    private TextView text(CharSequence value, float sizeSp, int color, boolean bold) {
        TextView view = new TextView(this);
        view.setText(value);
        view.setTextSize(TypedValue.COMPLEX_UNIT_SP, sizeSp);
        view.setTextColor(color);
        view.setTypeface(Typeface.create("sans-serif", bold ? Typeface.BOLD : Typeface.NORMAL));
        view.setLineSpacing(0f, 1.18f);
        view.setIncludeFontPadding(false);
        return view;
    }

    private LinearLayout.LayoutParams params(int width, int height) {
        return new LinearLayout.LayoutParams(width, height);
    }

    private View space(int heightDp) {
        View view = new View(this);
        view.setLayoutParams(new LinearLayout.LayoutParams(1, dp(heightDp)));
        return view;
    }

    private GradientDrawable rounded(int fill, float radiusDp, int strokeColor, float strokeDp) {
        GradientDrawable drawable = new GradientDrawable();
        drawable.setColor(fill);
        drawable.setCornerRadius(dp(radiusDp));
        if (strokeColor != 0 && strokeDp > 0) drawable.setStroke(dp(strokeDp), strokeColor);
        return drawable;
    }

    private TextView badge(String label, int color, int sizeDp, float textSize) {
        TextView badge = text(label, textSize, Color.WHITE, true);
        badge.setGravity(Gravity.CENTER);
        badge.setLayoutParams(new LinearLayout.LayoutParams(dp(sizeDp), dp(sizeDp)));
        GradientDrawable background = new GradientDrawable(GradientDrawable.Orientation.TL_BR, new int[]{lighten(color, 1.18f), color});
        background.setCornerRadius(dp(sizeDp * 0.28f));
        badge.setBackground(background);
        badge.setElevation(dp(1));
        return badge;
    }

    private int lighten(int color, float factor) {
        int red = Math.min(255, (int) (Color.red(color) * factor));
        int green = Math.min(255, (int) (Color.green(color) * factor));
        int blue = Math.min(255, (int) (Color.blue(color) * factor));
        return Color.rgb(red, green, blue);
    }

    private TextView pill(String label, int textColor, int backgroundColor) {
        TextView pill = text(label, 10.5f, textColor, true);
        pill.setPadding(dp(9), dp(4), dp(9), dp(4));
        pill.setBackground(rounded(backgroundColor, 100, 0, 0));
        return pill;
    }

    private View brand() {
        LinearLayout row = new LinearLayout(this);
        row.setOrientation(LinearLayout.HORIZONTAL);
        row.setGravity(Gravity.CENTER_VERTICAL);
        TextView logo = text("R", 22f, Color.WHITE, true);
        logo.setGravity(Gravity.CENTER);
        logo.setLayoutParams(new LinearLayout.LayoutParams(dp(42), dp(42)));
        GradientDrawable logoBg = new GradientDrawable(GradientDrawable.Orientation.TL_BR, new int[]{0xFFFF9A5A, 0xFFE65A28});
        logoBg.setCornerRadius(dp(12));
        logo.setBackground(logoBg);
        row.addView(logo);
        LinearLayout titles = new LinearLayout(this);
        titles.setOrientation(LinearLayout.VERTICAL);
        LinearLayout.LayoutParams titleParams = new LinearLayout.LayoutParams(ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        titleParams.leftMargin = dp(12);
        TextView name = text("RSCode", 18f, COLOR_TEXT, true);
        TextView setup = text("FIRST-TIME SETUP", 9.5f, COLOR_DIM, true);
        setup.setLetterSpacing(0.16f);
        titles.addView(name);
        titles.addView(setup);
        row.addView(titles, titleParams);
        return row;
    }

    private void addHeader(LinearLayout column, String title, String subtitle) {
        column.addView(brand());
        column.addView(space(26));
        column.addView(text(title, 24f, COLOR_TEXT, true));
        column.addView(space(10));
        column.addView(text(subtitle, 14f, COLOR_MUTED, false));
        column.addView(space(22));
    }

    private LinearLayout optionCard(String badgeText, int badgeColor, String title, String tag,
                                    String description, String trailing, boolean selected, View.OnClickListener onClick) {
        LinearLayout card = new LinearLayout(this);
        card.setOrientation(LinearLayout.HORIZONTAL);
        card.setGravity(Gravity.CENTER_VERTICAL);
        card.setPadding(dp(16), dp(16), dp(14), dp(16));
        card.setBackground(rounded(selected ? COLOR_CARD_SELECTED : COLOR_CARD, 16, selected ? COLOR_ACCENT : COLOR_BORDER, selected ? 1.6f : 1f));
        card.setClickable(true);
        card.setFocusable(true);
        card.setOnClickListener(onClick);
        LinearLayout.LayoutParams cardParams = new LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        cardParams.bottomMargin = dp(12);
        card.setLayoutParams(cardParams);
        card.addView(badge(badgeText, badgeColor, 44, 19f));
        LinearLayout body = new LinearLayout(this);
        body.setOrientation(LinearLayout.VERTICAL);
        LinearLayout.LayoutParams bodyParams = new LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f);
        bodyParams.leftMargin = dp(14);
        body.setLayoutParams(bodyParams);
        LinearLayout titleRow = new LinearLayout(this);
        titleRow.setOrientation(LinearLayout.HORIZONTAL);
        titleRow.setGravity(Gravity.CENTER_VERTICAL);
        titleRow.addView(text(title, 17f, COLOR_TEXT, true));
        if (tag != null && !tag.isEmpty()) {
            TextView tagView = pill(tag, 0xFFBFD7FF, 0x222F6BD8);
            LinearLayout.LayoutParams tagParams = new LinearLayout.LayoutParams(ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.WRAP_CONTENT);
            tagParams.leftMargin = dp(8);
            titleRow.addView(tagView, tagParams);
        }
        body.addView(titleRow);
        body.addView(space(5));
        body.addView(text(description, 13f, COLOR_MUTED, false));
        card.addView(body);
        if (trailing != null) {
            TextView tail = text(trailing, trailing.length() <= 2 ? 22f : 12f, selected ? 0xFF9CC4FF : COLOR_DIM, trailing.length() > 2);
            LinearLayout.LayoutParams tailParams = new LinearLayout.LayoutParams(ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.WRAP_CONTENT);
            tailParams.leftMargin = dp(10);
            card.addView(tail, tailParams);
        }
        return card;
    }

    private TextView primaryButton(String label, int color, View.OnClickListener onClick) {
        TextView button = text(label, 15f, Color.WHITE, true);
        button.setGravity(Gravity.CENTER);
        button.setMinHeight(dp(52));
        button.setPadding(dp(18), dp(14), dp(18), dp(14));
        GradientDrawable background = new GradientDrawable(GradientDrawable.Orientation.TL_BR, new int[]{lighten(color, 1.12f), color});
        background.setCornerRadius(dp(14));
        button.setBackground(background);
        button.setElevation(dp(2));
        button.setClickable(true);
        button.setFocusable(true);
        button.setOnClickListener(onClick);
        LinearLayout.LayoutParams params = new LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        params.topMargin = dp(10);
        button.setLayoutParams(params);
        return button;
    }

    private TextView secondaryButton(String label, int color, View.OnClickListener onClick) {
        TextView button = text(label, 14f, color, true);
        button.setGravity(Gravity.CENTER);
        button.setPadding(dp(14), dp(13), dp(14), dp(13));
        button.setBackground(rounded(0xFF151A22, 13, COLOR_BORDER, 1f));
        button.setClickable(true);
        button.setFocusable(true);
        button.setOnClickListener(onClick);
        LinearLayout.LayoutParams params = new LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        params.topMargin = dp(10);
        button.setLayoutParams(params);
        return button;
    }

    private TextView linkButton(String label, int color, View.OnClickListener onClick) {
        TextView button = text(label, 13.5f, color, true);
        button.setGravity(Gravity.CENTER);
        button.setPadding(dp(8), dp(12), dp(8), dp(8));
        button.setClickable(true);
        button.setFocusable(true);
        button.setOnClickListener(onClick);
        LinearLayout.LayoutParams params = new LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        params.topMargin = dp(6);
        button.setLayoutParams(params);
        return button;
    }

    private void renderChooser() {
        progressBar = null;
        phaseView = null;
        percentView = null;
        bytesView = null;
        logView = null;
        logScroll = null;
        FrameLayout frame = baseLayout();
        LinearLayout column = column(frame, true);
        addHeader(column, "Choose your Linux backend", "RSCode needs Git, a terminal, and language tools. Pick how they should run on this device.");

        column.addView(optionCard(
            ">_", COLOR_GREEN, "Termux", "EXISTING APP",
            "Connect to the Termux app for git, terminal, Python, Node.js and language servers. Lightweight if you already use Termux.",
            "›", false, view -> finishWithBackend("termux")));
        column.addView(optionCard(
            "PR", COLOR_ACCENT, "Built-in Proot", "STANDALONE",
            "Install a self-contained Linux container inside RSCode with git, curl, Python, Node.js and other essentials. No Termux needed.",
            "›", false, view -> {
                page = "distros";
                render();
            }));

        column.addView(space(8));
        TextView note = text("Your projects stay in shared storage. The backend only provides the Linux tools RSCode runs.", 12.5f, COLOR_DIM, false);
        note.setGravity(Gravity.CENTER);
        column.addView(note);
        setContentView(frame);
    }

    private void renderDistros() {
        FrameLayout frame = baseLayout();
        LinearLayout column = column(frame, true);
        TextView back = text("‹  Back", 14f, 0xFF9CC4FF, true);
        back.setPadding(0, dp(6), dp(14), dp(8));
        back.setClickable(true);
        back.setOnClickListener(view -> {
            page = "chooser";
            render();
        });
        column.addView(back);
        column.addView(space(14));
        column.addView(text("Pick a Linux distribution", 24f, COLOR_TEXT, true));
        column.addView(space(10));
        column.addView(text("RSCode downloads the base image and installs git, curl, Python, Node.js, ripgrep and other essentials.", 14f, COLOR_MUTED, false));
        column.addView(space(20));

        for (RSCodeProotInstaller.Distro distro : RSCodeProotInstaller.DISTROS) {
            boolean selectedNow = distro.id.equals(selected);
            column.addView(optionCard(
                distro.badge, distro.accent, distro.name, distro.sizeLabel,
                distro.description + "\n" + distro.tagline,
                selectedNow ? "✓" : "○", selectedNow, view -> {
                    selected = distro.id;
                    render();
                }));
        }
        column.addView(space(4));
        RSCodeProotInstaller.Distro chosen = RSCodeProotInstaller.distro(selected);
        String label = chosen == null ? "Select a distribution" : "Install " + chosen.name;
        TextView install = primaryButton(label, chosen == null ? 0xFF34445E : COLOR_ACCENT, view -> {
            if (selected == null) return;
            RSCodeProotInstaller.start(this, selected);
            page = "progress";
            render();
        });
        install.setAlpha(chosen == null ? 0.55f : 1f);
        column.addView(install);
        column.addView(linkButton("Use Termux instead", 0xFF9CC4FF, view -> finishWithBackend("termux")));
        setContentView(frame);
    }

    private void renderProgress() {
        if (selected == null) selected = RSCodeProotInstaller.activeDistro;
        RSCodeProotInstaller.Distro distro = RSCodeProotInstaller.distro(RSCodeProotInstaller.activeDistro);
        if (distro == null) distro = RSCodeProotInstaller.distro(selected);
        FrameLayout frame = baseLayout();
        LinearLayout column = column(frame, true);
        column.addView(brand());
        column.addView(space(24));
        column.addView(text("Setting up " + (distro == null ? "Linux" : distro.name), 23f, COLOR_TEXT, true));
        column.addView(space(8));

        phaseView = text(RSCodeProotInstaller.phase, 13.5f, COLOR_MUTED, false);
        column.addView(phaseView);
        column.addView(space(18));

        LinearLayout panel = new LinearLayout(this);
        panel.setOrientation(LinearLayout.VERTICAL);
        panel.setPadding(dp(18), dp(18), dp(18), dp(16));
        panel.setBackground(rounded(COLOR_CARD, 16, COLOR_BORDER, 1f));

        LinearLayout top = new LinearLayout(this);
        top.setOrientation(LinearLayout.HORIZONTAL);
        top.setGravity(Gravity.CENTER_VERTICAL);
        percentView = text("0%", 22f, COLOR_TEXT, true);
        top.addView(percentView);
        bytesView = text("", 12f, COLOR_DIM, false);
        bytesView.setGravity(Gravity.END);
        LinearLayout.LayoutParams bytesParams = new LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f);
        top.addView(bytesView, bytesParams);
        panel.addView(top);
        panel.addView(space(12));

        progressBar = new ProgressBar(this, null, android.R.attr.progressBarStyleHorizontal);
        progressBar.setMax(100);
        progressBar.setProgressTintList(ColorStateList.valueOf(distro == null ? COLOR_ACCENT : lighten(distro.accent, 1.35f)));
        progressBar.setProgressBackgroundTintList(ColorStateList.valueOf(0xFF2A3343));
        progressBar.setLayoutParams(new LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, dp(10)));
        panel.addView(progressBar);
        column.addView(panel);
        column.addView(space(14));

        TextView logLabel = text("INSTALL LOG", 9.5f, COLOR_DIM, true);
        logLabel.setLetterSpacing(0.13f);
        column.addView(logLabel);
        column.addView(space(7));
        logScroll = new ScrollView(this);
        logScroll.setBackground(rounded(0xFF0D1118, 12, COLOR_BORDER, 1f));
        logScroll.setPadding(dp(12), dp(10), dp(12), dp(10));
        logView = text("", 10.5f, 0xFFA9BAD4, false);
        logView.setTypeface(Typeface.create("monospace", Typeface.NORMAL));
        logView.setLineSpacing(dp(2), 1f);
        logScroll.addView(logView);
        LogScrollLayoutParams logParams = new LogScrollLayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, dp(168));
        column.addView(logScroll, logParams);

        column.addView(space(12));
        TextView hint = text("Keep RSCode open while the container is installed. This only happens once.", 12f, COLOR_DIM, false);
        hint.setGravity(Gravity.CENTER);
        column.addView(hint);
        setContentView(frame);
        updateProgress();
        ui.postDelayed(ticker, 120);
    }

    private static final class LogScrollLayoutParams extends LinearLayout.LayoutParams {
        LogScrollLayoutParams(int width, int height) {
            super(width, height);
        }
    }

    private void updateProgress() {
        if (progressBar == null) return;
        boolean indeterminate = RSCodeProotInstaller.indeterminate;
        progressBar.setIndeterminate(indeterminate);
        if (!indeterminate) progressBar.setProgress(Math.max(0, Math.min(100, RSCodeProotInstaller.progress)));
        if (percentView != null) {
            percentView.setText(indeterminate ? "•••" : RSCodeProotInstaller.progress + "%");
        }
        if (phaseView != null) {
            String phase = RSCodeProotInstaller.phase;
            phaseView.setText(phase == null || phase.isEmpty() ? "Working…" : phase);
        }
        if (bytesView != null) {
            long read = RSCodeProotInstaller.bytesRead;
            long total = RSCodeProotInstaller.bytesTotal;
            if (read > 0 && total > 0 && RSCodeProotInstaller.phase != null && RSCodeProotInstaller.phase.startsWith("Downloading")) {
                bytesView.setText(RSCodeProotInstaller.formatBytes(read) + " / " + RSCodeProotInstaller.formatBytes(total));
            } else {
                bytesView.setText("");
            }
        }
        if (logView != null) {
            String log = RSCodeProotInstaller.logTail();
            if (!TextUtils.equals(logView.getText(), log)) {
                logView.setText(log);
                if (logScroll != null) {
                    logScroll.post(() -> logScroll.fullScroll(View.FOCUS_DOWN));
                }
            }
        }
    }

    private void renderSuccess() {
        if (selected == null) selected = RSCodeProotInstaller.activeDistro;
        RSCodeProotInstaller.Distro distro = RSCodeProotInstaller.distro(RSCodeProotInstaller.activeDistro);
        if (distro == null) distro = RSCodeProotInstaller.distro(selected);
        String id = distro == null ? selected : distro.id;
        FrameLayout frame = baseLayout();
        LinearLayout column = column(frame, true);
        column.addView(brand());
        column.addView(space(34));
        TextView check = badge("✓", COLOR_GREEN, 58, 27f);
        column.addView(check);
        column.addView(space(20));
        column.addView(text((distro == null ? "Linux" : distro.name) + " is ready", 26f, COLOR_TEXT, true));
        column.addView(space(10));
        column.addView(text("Git, curl, Python, Node.js, ripgrep and essential tools are installed in your RSCode container.", 14f, COLOR_MUTED, false));
        column.addView(space(20));
        LinearLayout card = new LinearLayout(this);
        card.setOrientation(LinearLayout.VERTICAL);
        card.setPadding(dp(16), dp(14), dp(16), dp(14));
        card.setBackground(rounded(COLOR_CARD, 14, COLOR_BORDER, 1f));
        card.addView(text("BACKEND", 9.5f, COLOR_DIM, true));
        card.addView(space(4));
        card.addView(text("Proot • " + (distro == null ? id : distro.name), 15f, COLOR_TEXT, true));
        card.addView(space(4));
        card.addView(text("You can now use the terminal, Git, Python, Node.js and language servers through this container.", 12.5f, COLOR_MUTED, false));
        column.addView(card);
        column.addView(space(24));
        final String backendId = id;
        column.addView(primaryButton("Start RSCode", COLOR_ACCENT, view -> finishWithBackend("proot:" + backendId)));
        setContentView(frame);
    }

    private void renderError() {
        if (selected == null) selected = RSCodeProotInstaller.activeDistro;
        RSCodeProotInstaller.Distro distro = RSCodeProotInstaller.distro(RSCodeProotInstaller.activeDistro);
        if (distro == null) distro = RSCodeProotInstaller.distro(selected);
        FrameLayout frame = baseLayout();
        LinearLayout column = column(frame, true);
        column.addView(brand());
        column.addView(space(28));
        column.addView(badge("!", 0xFFD84B4B, 52, 26f));
        column.addView(space(18));
        column.addView(text("Setup couldn't finish", 24f, COLOR_TEXT, true));
        column.addView(space(10));
        String message = RSCodeProotInstaller.error;
        if (message == null || message.isEmpty()) message = "The container installation did not complete.";
        column.addView(text(message, 14f, 0xFFFFB4B4, false));
        column.addView(space(16));

        TextView logLabel = text("DETAILS", 9.5f, COLOR_DIM, true);
        logLabel.setLetterSpacing(0.13f);
        column.addView(logLabel);
        column.addView(space(7));
        ScrollView scroll = new ScrollView(this);
        scroll.setBackground(rounded(0xFF0D1118, 12, COLOR_BORDER, 1f));
        scroll.setPadding(dp(12), dp(10), dp(12), dp(10));
        TextView log = text(RSCodeProotInstaller.logTail(), 10.5f, 0xFFA9BAD4, false);
        log.setTypeface(Typeface.create("monospace", Typeface.NORMAL));
        scroll.addView(log);
        column.addView(scroll, new LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, dp(170)));
        column.addView(space(16));

        column.addView(primaryButton("Try again", COLOR_ACCENT, view -> {
            if (selected == null) return;
            RSCodeProotInstaller.start(this, selected);
            page = "progress";
            render();
        }));
        column.addView(secondaryButton("Choose another distribution", COLOR_TEXT, view -> {
            page = "distros";
            render();
        }));
        column.addView(linkButton("Use Termux instead", 0xFF9CC4FF, view -> finishWithBackend("termux")));
        setContentView(frame);
    }
}
