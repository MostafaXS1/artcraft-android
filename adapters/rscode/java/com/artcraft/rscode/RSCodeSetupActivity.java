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
 * selected container before starting the workbench. The UI follows the RSCode / VS Code
 * Dark+ workbench chrome so setup feels like part of the editor rather than a separate app.
 */
public final class RSCodeSetupActivity extends Activity {
    static final String BACKEND_FILE = "linux-backend.conf";

    private static final int COLOR_BG = 0xFF1E1E1E;
    private static final int COLOR_TITLE = 0xFF181818;
    private static final int COLOR_TAB_INACTIVE = 0xFF181818;
    private static final int COLOR_TAB_ACTIVE = 0xFF1E1E1E;
    private static final int COLOR_PANEL = 0xFF252526;
    private static final int COLOR_PANEL_ALT = 0xFF2D2D30;
    private static final int COLOR_BORDER = 0xFF3C3C3C;
    private static final int COLOR_TEXT = 0xFFCCCCCC;
    private static final int COLOR_STRONG = 0xFFF3F3F3;
    private static final int COLOR_MUTED = 0xFF9D9D9D;
    private static final int COLOR_DIM = 0xFF6E7681;
    private static final int COLOR_ACCENT = 0xFF007ACC;
    private static final int COLOR_LINK = 0xFF3794FF;
    private static final int COLOR_BUTTON = 0xFF0078D4;
    private static final int COLOR_BUTTON_DISABLED = 0xFF2B3A48;
    private static final int COLOR_STATUS = 0xFF007ACC;
    private static final int COLOR_GREEN = 0xFF3FB950;
    private static final int COLOR_RED = 0xFFF14C4C;
    private static final int COLOR_BADGE = 0xFF333333;
    private static final int COLOR_SELECTION = 0xFF04395E;
    private static final int COLOR_LOG_BG = 0xFF181818;

    private final Handler ui = new Handler(Looper.getMainLooper());
    private String page = "chooser";
    private String selected = null;
    private FrameLayout contentHost;
    private TextView statusRightView;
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
        window.setStatusBarColor(COLOR_TITLE);
        window.setNavigationBarColor(COLOR_TITLE);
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
        frame.setBackgroundColor(COLOR_BG);
        frame.setOnApplyWindowInsetsListener((view, insets) -> {
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.R) {
                android.graphics.Insets bars = insets.getInsets(WindowInsets.Type.systemBars() | WindowInsets.Type.displayCutout());
                view.setPadding(bars.left, bars.top, bars.right, bars.bottom);
            }
            return insets;
        });
        return frame;
    }

    private View menuBar() {
        LinearLayout bar = new LinearLayout(this);
        bar.setOrientation(LinearLayout.HORIZONTAL);
        bar.setGravity(Gravity.CENTER_VERTICAL);
        bar.setBackgroundColor(COLOR_TITLE);
        bar.setPadding(dp(8), 0, dp(8), 0);
        TextView menu = text("File   Edit   Selection   View   Go   Terminal   Help", 10.5f, COLOR_TEXT, false);
        menu.setSingleLine(true);
        bar.addView(menu);
        bar.addView(new View(this), new LinearLayout.LayoutParams(0, 1, 1f));
        TextView brand = text("RSCode", 10f, COLOR_MUTED, false);
        brand.setSingleLine(true);
        bar.addView(brand);
        return bar;
    }

    private View tabBar(String label) {
        LinearLayout strip = new LinearLayout(this);
        strip.setOrientation(LinearLayout.HORIZONTAL);
        strip.setBackgroundColor(COLOR_TAB_INACTIVE);
        FrameLayout tab = new FrameLayout(this);
        tab.setBackgroundColor(COLOR_TAB_ACTIVE);
        View accent = new View(this);
        accent.setBackgroundColor(COLOR_ACCENT);
        tab.addView(accent, new FrameLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, dp(2), Gravity.TOP));
        TextView title = text(label, 11f, COLOR_STRONG, false);
        title.setSingleLine(true);
        title.setGravity(Gravity.CENTER_VERTICAL);
        title.setPadding(dp(12), dp(2), dp(14), 0);
        tab.addView(title, new FrameLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT));
        strip.addView(tab, new LinearLayout.LayoutParams(dp(176), ViewGroup.LayoutParams.MATCH_PARENT));
        View separator = new View(this);
        separator.setBackgroundColor(COLOR_BORDER);
        strip.addView(separator, new LinearLayout.LayoutParams(dp(1), ViewGroup.LayoutParams.MATCH_PARENT));
        return strip;
    }

    private View statusBar(String rightText) {
        LinearLayout bar = new LinearLayout(this);
        bar.setOrientation(LinearLayout.HORIZONTAL);
        bar.setGravity(Gravity.CENTER_VERTICAL);
        bar.setBackgroundColor(COLOR_STATUS);
        bar.setPadding(dp(8), 0, dp(8), 0);
        TextView left = text("RSCode   •   Linux Backend Setup", 10f, Color.WHITE, false);
        left.setSingleLine(true);
        bar.addView(left);
        bar.addView(new View(this), new LinearLayout.LayoutParams(0, 1, 1f));
        statusRightView = text(rightText, 10f, Color.WHITE, false);
        statusRightView.setSingleLine(true);
        bar.addView(statusRightView);
        return bar;
    }

    private FrameLayout workbench(String tabTitle, String statusRight) {
        FrameLayout frame = baseLayout();
        LinearLayout root = new LinearLayout(this);
        root.setOrientation(LinearLayout.VERTICAL);
        root.setBackgroundColor(COLOR_BG);
        root.addView(menuBar(), new LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, dp(28)));
        root.addView(tabBar(tabTitle), new LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, dp(30)));
        contentHost = new FrameLayout(this);
        root.addView(contentHost, new LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, 0, 1f));
        root.addView(statusBar(statusRight), new LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, dp(22)));
        frame.addView(root, new FrameLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT));
        return frame;
    }

    private LinearLayout column(FrameLayout frame, boolean scrollable) {
        int screenWidth = getResources().getDisplayMetrics().widthPixels;
        int width = Math.min(dp(640), Math.max(dp(260), screenWidth - dp(40)));
        LinearLayout column = new LinearLayout(this);
        column.setOrientation(LinearLayout.VERTICAL);
        column.setPadding(dp(2), dp(14), dp(2), dp(18));
        FrameLayout.LayoutParams columnParams = new FrameLayout.LayoutParams(width, ViewGroup.LayoutParams.WRAP_CONTENT);
        columnParams.gravity = Gravity.CENTER_HORIZONTAL;
        column.setLayoutParams(columnParams);
        FrameLayout center = new FrameLayout(this);
        center.addView(column);
        if (scrollable) {
            ScrollView scroll = new ScrollView(this);
            scroll.setFillViewport(true);
            scroll.setClipToPadding(false);
            scroll.setVerticalScrollBarEnabled(false);
            scroll.addView(center, new ScrollView.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT));
            contentHost.addView(scroll, new FrameLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT));
        } else {
            contentHost.addView(center, new FrameLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT));
        }
        return column;
    }

    private TextView text(CharSequence value, float sizeSp, int color, boolean bold) {
        TextView view = new TextView(this);
        view.setText(value);
        view.setTextSize(TypedValue.COMPLEX_UNIT_SP, sizeSp);
        view.setTextColor(color);
        view.setTypeface(Typeface.create("sans-serif", bold ? Typeface.BOLD : Typeface.NORMAL));
        view.setLineSpacing(0f, 1.16f);
        view.setIncludeFontPadding(false);
        return view;
    }

    private TextView monoText(CharSequence value, float sizeSp, int color, boolean bold) {
        TextView view = text(value, sizeSp, color, bold);
        view.setTypeface(Typeface.create("monospace", bold ? Typeface.BOLD : Typeface.NORMAL));
        return view;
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
        if (strokeColor != 0 && strokeDp > 0) drawable.setStroke(Math.max(1, dp(strokeDp)), strokeColor);
        return drawable;
    }

    private int lighten(int color, float factor) {
        int red = Math.min(255, (int) (Color.red(color) * factor));
        int green = Math.min(255, (int) (Color.green(color) * factor));
        int blue = Math.min(255, (int) (Color.blue(color) * factor));
        return Color.rgb(red, green, blue);
    }

    private int blend(int base, int over, float amount) {
        int red = Math.round(Color.red(base) * (1f - amount) + Color.red(over) * amount);
        int green = Math.round(Color.green(base) * (1f - amount) + Color.green(over) * amount);
        int blue = Math.round(Color.blue(base) * (1f - amount) + Color.blue(over) * amount);
        return Color.rgb(red, green, blue);
    }

    private LinearLayout brandHeader() {
        LinearLayout row = new LinearLayout(this);
        row.setOrientation(LinearLayout.HORIZONTAL);
        row.setGravity(Gravity.CENTER_VERTICAL);
        TextView logo = text("R", 13f, Color.WHITE, true);
        logo.setGravity(Gravity.CENTER);
        logo.setBackground(rounded(0xFFE65A28, 4, 0, 0));
        row.addView(logo, new LinearLayout.LayoutParams(dp(26), dp(26)));
        TextView app = text("RSCode", 14f, COLOR_STRONG, true);
        LinearLayout.LayoutParams appParams = new LinearLayout.LayoutParams(ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        appParams.leftMargin = dp(8);
        row.addView(app, appParams);
        TextView crumb = text("  ›  Linux Backend Setup", 11.5f, COLOR_MUTED, false);
        row.addView(crumb);
        return row;
    }

    private TextView sectionLabel(String label) {
        TextView view = text(label, 9.5f, COLOR_MUTED, true);
        view.setLetterSpacing(0.09f);
        return view;
    }

    private TextView iconBox(String label, int color, int sizeDp, float textSize) {
        TextView box = monoText(label, textSize, lighten(color, 1.3f), true);
        box.setGravity(Gravity.CENTER);
        box.setBackground(rounded(blend(COLOR_PANEL, color, 0.15f), 4, blend(COLOR_BORDER, color, 0.38f), 1));
        box.setLayoutParams(new LinearLayout.LayoutParams(dp(sizeDp), dp(sizeDp)));
        return box;
    }

    private TextView pill(String label) {
        TextView pill = text(label, 8.8f, COLOR_MUTED, true);
        pill.setLetterSpacing(0.04f);
        pill.setPadding(dp(6), dp(2), dp(6), dp(2));
        pill.setBackground(rounded(COLOR_BADGE, 3, 0, 0));
        return pill;
    }

    private TextView infoNote(String value) {
        TextView note = text(value, 11.5f, COLOR_MUTED, false);
        note.setPadding(dp(10), dp(9), dp(10), dp(9));
        note.setBackground(rounded(COLOR_PANEL, 3, COLOR_BORDER, 1));
        return note;
    }

    private void addHeader(LinearLayout column, String title, String subtitle) {
        column.addView(brandHeader());
        column.addView(space(14));
        column.addView(text(title, 21f, COLOR_STRONG, true));
        column.addView(space(6));
        column.addView(text(subtitle, 12.5f, COLOR_MUTED, false));
        column.addView(space(15));
    }

    private LinearLayout optionCard(String badgeText, int badgeColor, String title, String tag,
                                    String description, String trailing, boolean selected, View.OnClickListener onClick) {
        LinearLayout card = new LinearLayout(this);
        card.setOrientation(LinearLayout.HORIZONTAL);
        card.setGravity(Gravity.CENTER_VERTICAL);
        card.setPadding(dp(13), dp(10), dp(12), dp(10));
        card.setBackground(rounded(selected ? COLOR_SELECTION : COLOR_PANEL, 4,
                selected ? COLOR_ACCENT : COLOR_BORDER, selected ? 1.4f : 1f));
        card.setClickable(true);
        card.setFocusable(true);
        card.setOnClickListener(onClick);
        LinearLayout.LayoutParams cardParams = new LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        cardParams.bottomMargin = dp(8);
        card.setLayoutParams(cardParams);
        card.addView(iconBox(badgeText, badgeColor, 36, 15f));
        LinearLayout body = new LinearLayout(this);
        body.setOrientation(LinearLayout.VERTICAL);
        LinearLayout.LayoutParams bodyParams = new LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f);
        bodyParams.leftMargin = dp(12);
        body.setLayoutParams(bodyParams);
        LinearLayout titleRow = new LinearLayout(this);
        titleRow.setOrientation(LinearLayout.HORIZONTAL);
        titleRow.setGravity(Gravity.CENTER_VERTICAL);
        titleRow.addView(text(title, 14.5f, COLOR_STRONG, true));
        if (tag != null && !tag.isEmpty()) {
            LinearLayout.LayoutParams tagParams = new LinearLayout.LayoutParams(ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.WRAP_CONTENT);
            tagParams.leftMargin = dp(8);
            titleRow.addView(pill(tag), tagParams);
        }
        body.addView(titleRow);
        body.addView(space(4));
        TextView desc = text(description, 11.5f, COLOR_MUTED, false);
        body.addView(desc);
        card.addView(body);
        if (trailing != null && !trailing.isEmpty()) {
            TextView tail = text(trailing, trailing.length() <= 2 ? 18f : 11.5f, selected ? COLOR_LINK : COLOR_DIM, trailing.length() > 2);
            LinearLayout.LayoutParams tailParams = new LinearLayout.LayoutParams(ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.WRAP_CONTENT);
            tailParams.leftMargin = dp(10);
            card.addView(tail, tailParams);
        }
        return card;
    }

    private TextView primaryButton(String label, int color, View.OnClickListener onClick) {
        TextView button = text(label, 13f, Color.WHITE, false);
        button.setTypeface(Typeface.create("sans-serif-medium", Typeface.NORMAL));
        button.setGravity(Gravity.CENTER);
        button.setMinHeight(dp(36));
        button.setPadding(dp(16), dp(9), dp(16), dp(9));
        button.setBackground(rounded(color, 2, 0, 0));
        button.setClickable(true);
        button.setFocusable(true);
        button.setOnClickListener(onClick);
        LinearLayout.LayoutParams params = new LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        params.topMargin = dp(8);
        button.setLayoutParams(params);
        return button;
    }

    private TextView secondaryButton(String label, int color, View.OnClickListener onClick) {
        TextView button = text(label, 13f, color, false);
        button.setTypeface(Typeface.create("sans-serif-medium", Typeface.NORMAL));
        button.setGravity(Gravity.CENTER);
        button.setMinHeight(dp(34));
        button.setPadding(dp(14), dp(8), dp(14), dp(8));
        button.setBackground(rounded(COLOR_PANEL_ALT, 2, COLOR_BORDER, 1));
        button.setClickable(true);
        button.setFocusable(true);
        button.setOnClickListener(onClick);
        LinearLayout.LayoutParams params = new LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        params.topMargin = dp(8);
        button.setLayoutParams(params);
        return button;
    }

    private TextView linkButton(String label, int color, View.OnClickListener onClick) {
        TextView button = text(label, 12.5f, color, false);
        button.setTypeface(Typeface.create("sans-serif-medium", Typeface.NORMAL));
        button.setGravity(Gravity.CENTER_VERTICAL);
        button.setPadding(dp(2), dp(10), dp(8), dp(8));
        button.setClickable(true);
        button.setFocusable(true);
        button.setOnClickListener(onClick);
        LinearLayout.LayoutParams params = new LinearLayout.LayoutParams(ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        params.topMargin = dp(4);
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
        FrameLayout frame = workbench("Linux Backend Setup", "Choose backend");
        LinearLayout column = column(frame, true);
        addHeader(column, "Choose your Linux backend",
                "Select how Git, the terminal, and language tools should run on this device.");

        column.addView(sectionLabel("BACKEND"));
        column.addView(space(6));
        column.addView(optionCard(
            ">_", COLOR_GREEN, "Termux", "EXISTING APP",
            "Connect to the Termux app for Git, terminal, Python, Node.js and language servers. Lightweight when Termux is already installed.",
            "›", false, view -> finishWithBackend("termux")));
        column.addView(optionCard(
            "PR", COLOR_LINK, "Built-in Proot", "STANDALONE",
            "Install a self-contained Linux container inside RSCode with Git, curl, Python, Node.js and other essentials. No Termux needed.",
            "›", false, view -> {
                page = "distros";
                render();
            }));
        column.addView(space(4));
        column.addView(infoNote("Projects stay in shared storage. The backend only supplies the Linux tools RSCode runs."));
        setContentView(frame);
    }

    private void renderDistros() {
        FrameLayout frame = workbench("Linux Backend Setup", "Select distribution");
        LinearLayout column = column(frame, true);
        TextView back = linkButton("←  Back", COLOR_LINK, view -> {
            page = "chooser";
            render();
        });
        back.setPadding(dp(2), 0, dp(8), dp(6));
        column.addView(back);
        column.addView(space(6));
        column.addView(brandHeader());
        column.addView(space(12));
        column.addView(text("Select a Linux distribution", 20f, COLOR_STRONG, true));
        column.addView(space(5));
        column.addView(text("RSCode downloads the base image and installs Git, curl, Python, Node.js, ripgrep and essentials for the rscode user.", 12f, COLOR_MUTED, false));
        column.addView(space(12));
        column.addView(sectionLabel("DISTRIBUTIONS"));
        column.addView(space(6));

        for (RSCodeProotInstaller.Distro distro : RSCodeProotInstaller.DISTROS) {
            boolean selectedNow = distro.id.equals(selected);
            column.addView(optionCard(
                distro.badge, distro.accent, distro.name, distro.sizeLabel,
                distro.description + " " + distro.tagline,
                selectedNow ? "✓" : "", selectedNow, view -> {
                    selected = distro.id;
                    render();
                }));
        }
        column.addView(space(4));
        RSCodeProotInstaller.Distro chosen = RSCodeProotInstaller.distro(selected);
        String label = chosen == null ? "Select a distribution" : "Install " + chosen.name;
        TextView install = primaryButton(label, chosen == null ? COLOR_BUTTON_DISABLED : COLOR_BUTTON, view -> {
            if (selected == null) return;
            RSCodeProotInstaller.start(this, selected);
            page = "progress";
            render();
        });
        install.setAlpha(chosen == null ? 0.6f : 1f);
        column.addView(install);
        column.addView(linkButton("Use Termux instead", COLOR_LINK, view -> finishWithBackend("termux")));
        setContentView(frame);
    }

    private void renderProgress() {
        if (selected == null) selected = RSCodeProotInstaller.activeDistro;
        RSCodeProotInstaller.Distro distro = RSCodeProotInstaller.distro(RSCodeProotInstaller.activeDistro);
        if (distro == null) distro = RSCodeProotInstaller.distro(selected);
        FrameLayout frame = workbench("Linux Backend Setup", "Installing");
        LinearLayout column = column(frame, true);
        column.addView(brandHeader());
        column.addView(space(12));
        column.addView(text("Setting up " + (distro == null ? "Linux" : distro.name), 20f, COLOR_STRONG, true));
        column.addView(space(6));
        phaseView = text(RSCodeProotInstaller.phase, 12.5f, COLOR_MUTED, false);
        column.addView(phaseView);
        column.addView(space(12));

        LinearLayout panel = new LinearLayout(this);
        panel.setOrientation(LinearLayout.VERTICAL);
        panel.setPadding(dp(13), dp(11), dp(13), dp(11));
        panel.setBackground(rounded(COLOR_PANEL, 4, COLOR_BORDER, 1));
        LinearLayout top = new LinearLayout(this);
        top.setOrientation(LinearLayout.HORIZONTAL);
        top.setGravity(Gravity.CENTER_VERTICAL);
        percentView = text("0%", 14f, COLOR_STRONG, true);
        top.addView(percentView);
        bytesView = text("", 11f, COLOR_MUTED, false);
        bytesView.setGravity(Gravity.END);
        top.addView(bytesView, new LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f));
        panel.addView(top);
        panel.addView(space(9));

        progressBar = new ProgressBar(this, null, android.R.attr.progressBarStyleHorizontal);
        progressBar.setMax(100);
        progressBar.setProgressTintList(ColorStateList.valueOf(distro == null ? COLOR_ACCENT : lighten(distro.accent, 1.3f)));
        progressBar.setProgressBackgroundTintList(ColorStateList.valueOf(COLOR_BORDER));
        progressBar.setLayoutParams(new LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, dp(5)));
        panel.addView(progressBar);
        column.addView(panel);
        column.addView(space(12));

        column.addView(sectionLabel("INSTALL LOG"));
        column.addView(space(6));
        logScroll = new ScrollView(this);
        logScroll.setBackground(rounded(COLOR_LOG_BG, 3, COLOR_BORDER, 1));
        logScroll.setPadding(dp(10), dp(8), dp(10), dp(8));
        logView = monoText("", 9.8f, 0xFF9DB5D0, false);
        logView.setLineSpacing(dp(1), 1f);
        logScroll.addView(logView);
        column.addView(logScroll, new LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, dp(150)));

        column.addView(space(8));
        column.addView(text("Keep RSCode open while the container is installed. This only happens once.", 11.5f, COLOR_DIM, false));
        setContentView(frame);
        updateProgress();
        ui.postDelayed(ticker, 120);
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
        if (statusRightView != null) {
            statusRightView.setText(indeterminate ? "Installing…" : "Installing " + RSCodeProotInstaller.progress + "%");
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
        FrameLayout frame = workbench("Linux Backend Setup", "Ready");
        LinearLayout column = column(frame, true);
        column.addView(brandHeader());
        column.addView(space(16));
        LinearLayout titleRow = new LinearLayout(this);
        titleRow.setOrientation(LinearLayout.HORIZONTAL);
        titleRow.setGravity(Gravity.CENTER_VERTICAL);
        TextView check = iconBox("✓", COLOR_GREEN, 26, 13f);
        titleRow.addView(check);
        TextView title = text((distro == null ? "Linux" : distro.name) + " is ready", 20f, COLOR_STRONG, true);
        LinearLayout.LayoutParams titleParams = new LinearLayout.LayoutParams(ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        titleParams.leftMargin = dp(9);
        titleRow.addView(title, titleParams);
        column.addView(titleRow);
        column.addView(space(8));
        column.addView(text("Git, curl, Python, Node.js, ripgrep and essential tools are installed for the rscode user.", 12.5f, COLOR_MUTED, false));
        column.addView(space(14));

        LinearLayout card = new LinearLayout(this);
        card.setOrientation(LinearLayout.VERTICAL);
        card.setPadding(dp(13), dp(11), dp(13), dp(11));
        card.setBackground(rounded(COLOR_PANEL, 4, COLOR_BORDER, 1));
        card.addView(sectionLabel("BACKEND"));
        card.addView(space(5));
        card.addView(text("Proot • " + (distro == null ? id : distro.name), 14f, COLOR_STRONG, true));
        card.addView(space(4));
        card.addView(text("Default user: rscode   •   Passwordless sudo enabled", 11.5f, COLOR_MUTED, false));
        column.addView(card);
        column.addView(space(16));
        final String backendId = id;
        column.addView(primaryButton("Start RSCode", COLOR_BUTTON, view -> finishWithBackend("proot:" + backendId)));
        setContentView(frame);
    }

    private void renderError() {
        if (selected == null) selected = RSCodeProotInstaller.activeDistro;
        RSCodeProotInstaller.Distro distro = RSCodeProotInstaller.distro(RSCodeProotInstaller.activeDistro);
        if (distro == null) distro = RSCodeProotInstaller.distro(selected);
        FrameLayout frame = workbench("Linux Backend Setup", "Setup failed");
        LinearLayout column = column(frame, true);
        column.addView(brandHeader());
        column.addView(space(14));
        LinearLayout titleRow = new LinearLayout(this);
        titleRow.setOrientation(LinearLayout.HORIZONTAL);
        titleRow.setGravity(Gravity.CENTER_VERTICAL);
        titleRow.addView(iconBox("!", COLOR_RED, 26, 13f));
        TextView title = text("Setup couldn't finish", 20f, COLOR_STRONG, true);
        LinearLayout.LayoutParams titleParams = new LinearLayout.LayoutParams(ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        titleParams.leftMargin = dp(9);
        titleRow.addView(title, titleParams);
        column.addView(titleRow);
        column.addView(space(8));
        String message = RSCodeProotInstaller.error;
        if (message == null || message.isEmpty()) message = "The container installation did not complete.";
        column.addView(text(message, 12.5f, 0xFFF48771, false));
        column.addView(space(12));

        column.addView(sectionLabel("DETAILS"));
        column.addView(space(6));
        ScrollView scroll = new ScrollView(this);
        scroll.setBackground(rounded(COLOR_LOG_BG, 3, COLOR_BORDER, 1));
        scroll.setPadding(dp(10), dp(8), dp(10), dp(8));
        scroll.addView(monoText(RSCodeProotInstaller.logTail(), 9.8f, 0xFF9DB5D0, false));
        column.addView(scroll, new LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, dp(140)));
        column.addView(space(12));

        column.addView(primaryButton("Try again", COLOR_BUTTON, view -> {
            if (selected == null) return;
            RSCodeProotInstaller.start(this, selected);
            page = "progress";
            render();
        }));
        column.addView(secondaryButton("Choose another distribution", COLOR_TEXT, view -> {
            page = "distros";
            render();
        }));
        column.addView(linkButton("Use Termux instead", COLOR_LINK, view -> finishWithBackend("termux")));
        setContentView(frame);
    }
}
