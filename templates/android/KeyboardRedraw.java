package com.anything.android;

import android.app.Activity;
import android.os.Build;
import android.os.Looper;
import android.view.KeyEvent;
import android.view.View;
import android.view.ViewGroup;
import android.view.ViewTreeObserver;
import android.view.WindowInsets;

import java.util.WeakHashMap;

/**
 * Shared on-by-default "Redraw screen when virtual keyboard is open" support.
 *
 * <p>Android 15 / edge-to-edge apps no longer get a resized window for the soft keyboard:
 * the IME is drawn over the app. When this setting is enabled (the default), the activity
 * tracks the IME inset, wakes the native event loop whenever the keyboard opens or closes
 * (forcing a redraw), and exposes the inset through {@link #effectiveSafeBottom} so egui-winit's
 * Android safe-area bridge lays the interface out above the keyboard. Apps with their own
 * layout bridge (RSCode, TraceDraw) read {@link #imeInset} directly.</p>
 *
 * <p>Setting state lives in the app's {@code artcraft_prefs} SharedPreferences under
 * {@code keyboard_redraw}, so it persists across launches and is shared with the Activity's
 * JNI getter/setter methods.</p>
 */
public final class KeyboardRedraw {
    private static final String PREFS = "artcraft_prefs";
    private static final String PREF_KEY = "keyboard_redraw";

    private static final Object LOCK = new Object();
    private static final WeakHashMap<Activity, Boolean> ENABLED = new WeakHashMap<>();
    private static final WeakHashMap<Activity, Integer> IME_INSET = new WeakHashMap<>();
    private static final WeakHashMap<Activity, Boolean> PADDING_MODE = new WeakHashMap<>();
    private static final WeakHashMap<View, Boolean> INSTALLED = new WeakHashMap<>();

    private KeyboardRedraw() {}

    /** Whether keyboard-open redrawing is enabled (default true). */
    public static boolean isEnabled(Activity activity) {
        if (activity == null) {
            return true;
        }
        synchronized (LOCK) {
            Boolean cached = ENABLED.get(activity);
            if (cached != null) {
                return cached;
            }
        }
        boolean enabled = true;
        try {
            enabled = activity.getSharedPreferences(PREFS, Activity.MODE_PRIVATE)
                    .getBoolean(PREF_KEY, true);
        } catch (Throwable ignored) {
        }
        synchronized (LOCK) {
            ENABLED.put(activity, enabled);
        }
        return enabled;
    }

    /** Persists the setting and immediately applies/repaints the current keyboard state. */
    public static void setEnabled(final Activity activity, final boolean enabled) {
        if (activity == null) {
            return;
        }
        try {
            activity.getSharedPreferences(PREFS, Activity.MODE_PRIVATE)
                    .edit()
                    .putBoolean(PREF_KEY, enabled)
                    .apply();
        } catch (Throwable ignored) {
        }
        synchronized (LOCK) {
            ENABLED.put(activity, enabled);
        }
        Runnable apply = () -> {
            try {
                applyPadding(activity);
                if (activity.getWindow() != null) {
                    View decor = activity.getWindow().getDecorView();
                    decor.requestApplyInsets();
                    decor.requestLayout();
                }
            } catch (Throwable ignored) {
            }
            wakeNativeLoop(activity);
        };
        if (Looper.myLooper() == Looper.getMainLooper()) {
            apply.run();
        } else {
            activity.runOnUiThread(apply);
        }
    }

    /** IME bottom inset in physical pixels, gated by the setting (0 when disabled). */
    public static int imeInset(Activity activity) {
        if (activity == null || !isEnabled(activity)) {
            return 0;
        }
        synchronized (LOCK) {
            Integer value = IME_INSET.get(activity);
            return value == null ? 0 : Math.max(0, value);
        }
    }

    /** The safe bottom inset including the IME when keyboard redraw is enabled. */
    public static int effectiveSafeBottom(Activity activity, int safeBottom) {
        return Math.max(Math.max(0, safeBottom), imeInset(activity));
    }

    /** Records the IME inset from a window-inset dispatch and wakes the app when it changes. */
    public static void updateIme(Activity activity, WindowInsets insets) {
        if (activity == null || insets == null) {
            return;
        }
        int bottom = 0;
        try {
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.R) {
                bottom = insets.getInsets(WindowInsets.Type.ime()).bottom;
            }
        } catch (Throwable ignored) {
            bottom = 0;
        }
        updateImePixels(activity, bottom);
    }

    private static void updateImePixels(Activity activity, int bottom) {
        if (activity == null) {
            return;
        }
        final int value = Math.max(0, bottom);
        boolean changed;
        synchronized (LOCK) {
            Integer previous = IME_INSET.get(activity);
            changed = previous == null || previous != value;
            if (changed) {
                IME_INSET.put(activity, value);
            }
        }
        if (!changed) {
            return;
        }
        applyPadding(activity);
        if (isEnabled(activity)) {
            wakeNativeLoop(activity);
        }
    }

    /**
     * Installs IME tracking. When {@code applyPadding} is true the content view's bottom
     * padding is driven by the keyboard height; egui apps use {@link #effectiveSafeBottom}
     * through the shared safe-area bridge instead.
     */
    public static void install(final Activity activity) {
        install(activity, false);
    }

    public static void install(final Activity activity, final boolean applyPadding) {
        if (activity == null) {
            return;
        }
        synchronized (LOCK) {
            PADDING_MODE.put(activity, applyPadding);
        }
        // Warm the preference cache and read the current inset once the view exists.
        isEnabled(activity);
        try {
            if (activity.getWindow() == null) {
                return;
            }
            final View decor = activity.getWindow().getDecorView();
            if (decor == null) {
                return;
            }
            synchronized (LOCK) {
                if (INSTALLED.containsKey(decor)) {
                    return;
                }
                INSTALLED.put(decor, Boolean.TRUE);
            }
            decor.getViewTreeObserver().addOnGlobalLayoutListener(
                    new ViewTreeObserver.OnGlobalLayoutListener() {
                        @Override
                        public void onGlobalLayout() {
                            try {
                                updateIme(activity, decor.getRootWindowInsets());
                            } catch (Throwable ignored) {
                            }
                        }
                    });
            if (applyPadding) {
                decor.setOnApplyWindowInsetsListener((view, insets) -> {
                    updateIme(activity, insets);
                    return insets;
                });
            }
            decor.post(() -> {
                try {
                    updateIme(activity, decor.getRootWindowInsets());
                    applyPadding(activity);
                } catch (Throwable ignored) {
                }
            });
        } catch (Throwable ignored) {
        }
    }

    private static void applyPadding(Activity activity) {
        boolean padding;
        synchronized (LOCK) {
            padding = Boolean.TRUE.equals(PADDING_MODE.get(activity));
        }
        if (!padding) {
            return;
        }
        try {
            if (activity.getWindow() == null) {
                return;
            }
            View content = activity.getWindow().getDecorView().findViewById(android.R.id.content);
            if (content == null) {
                return;
            }
            int bottom = imeInset(activity);
            if (content.getPaddingBottom() != bottom) {
                content.setPadding(
                        content.getPaddingLeft(),
                        content.getPaddingTop(),
                        content.getPaddingRight(),
                        bottom);
                if (content.getLayoutParams() instanceof ViewGroup.MarginLayoutParams) {
                    content.requestLayout();
                }
            }
        } catch (Throwable ignored) {
        }
    }

    private static void wakeNativeLoop(Activity activity) {
        try {
            com.anything.ime.ArtCraftIme.wake();
        } catch (Throwable ignored) {
        }
        if (activity == null) {
            return;
        }
        Runnable wake = () -> {
            try {
                activity.dispatchKeyEvent(new KeyEvent(KeyEvent.ACTION_DOWN, KeyEvent.KEYCODE_UNKNOWN));
                activity.dispatchKeyEvent(new KeyEvent(KeyEvent.ACTION_UP, KeyEvent.KEYCODE_UNKNOWN));
            } catch (Throwable ignored) {
            }
        };
        if (Looper.myLooper() == Looper.getMainLooper()) {
            wake.run();
        } else {
            activity.runOnUiThread(wake);
        }
    }
}
