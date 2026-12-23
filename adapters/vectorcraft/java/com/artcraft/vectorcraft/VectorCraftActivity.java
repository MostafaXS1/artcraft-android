package com.artcraft.vectorcraft;

import android.Manifest;
import android.content.ClipData;
import android.content.ClipDescription;
import android.content.ContentResolver;
import android.content.Intent;
import android.content.SharedPreferences;
import android.content.pm.PackageManager;
import android.database.Cursor;
import android.graphics.Rect;
import android.net.Uri;
import android.os.Build;
import android.os.Bundle;
import android.os.Environment;
import android.os.ParcelFileDescriptor;
import android.os.SystemClock;
import android.provider.DocumentsContract;
import android.provider.OpenableColumns;
import android.provider.Settings;
import android.util.DisplayMetrics;
import android.view.DragEvent;
import android.view.DragAndDropPermissions;
import android.view.ActionMode;
import android.view.Display;
import android.view.MotionEvent;
import android.view.View;
import android.view.ViewGroup;
import android.view.Window;
import android.view.WindowManager;
import android.view.WindowInsets;
import android.view.WindowInsetsController;

import androidx.core.view.WindowCompat;
import androidx.core.view.WindowInsetsControllerCompat;

import android.app.NativeActivity;
import android.content.Context;
import android.content.res.Configuration;
import android.os.Looper;
import android.text.Editable;
import android.text.InputType;
import android.text.Selection;
import android.text.SpannableStringBuilder;
import android.view.InputDevice;
import android.view.KeyEvent;
import android.view.inputmethod.BaseInputConnection;
import android.view.inputmethod.EditorInfo;
import android.view.inputmethod.InputConnection;
import android.view.inputmethod.InputMethodManager;
import java.util.ArrayDeque;
import java.util.concurrent.atomic.AtomicInteger;

import org.json.JSONArray;
import org.json.JSONObject;

import java.io.File;
import java.io.FileInputStream;
import java.io.FileOutputStream;
import java.io.InputStream;
import java.io.OutputStream;
import java.util.ArrayList;
import java.util.HashMap;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.concurrent.ConcurrentLinkedQueue;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.concurrent.TimeUnit;

/**
 * NativeActivity subclass that supplies Android Storage Access Framework (SAF) open/save results to
 * the Rust UI shell for VectorCraft.
 *
 * <p>Documents the user picks are staged as ordinary files under the app's external {@code media}
 * directory ({@code Android/data/<pkg>/files/media}, with internal storage only as a fallback) so the
 * Rust side can read them with the standard file API. For a save, the staged file's path is remembered
 * against the chosen SAF URI, and {@link #vcCommitIfMapped(String)} copies the staged bytes back
 * through ContentResolver after every write.
 */
public final class VectorCraftActivity extends NativeActivity {

    /**
     * Stderr logger used instead of the platform logger: diagnostics still reach
     * logcat for on-device debugging, but no platform logger calls (which would
     * expose diagnostic strings in release builds) are shipped.
     */
    private static final class ALogger {
        private static int emit(char level, String tag, String msg, Throwable tr) {
            System.err.format("%c/%s: %s%n", level, tag == null ? "" : tag, msg);
            if (tr != null) {
                tr.printStackTrace(System.err);
            }
            return 0;
        }
        static int i(String tag, String msg) { return emit('I', tag, msg, null); }
        static int i(String tag, String msg, Throwable tr) { return emit('I', tag, msg, tr); }
        static int w(String tag, String msg) { return emit('W', tag, msg, null); }
        static int w(String tag, String msg, Throwable tr) { return emit('W', tag, msg, tr); }
        static int e(String tag, String msg) { return emit('E', tag, msg, null); }
        static int e(String tag, String msg, Throwable tr) { return emit('E', tag, msg, tr); }
    }
    private static final String TAG = "VectorCraftSAF";
    private static final int REQ_OPEN = 0x5643;
    private static final int REQ_SAVE = 0x5644;
    private static final int REQ_PERMISSIONS = 0x5645;
    private static final int REQ_FOLDER = 0x5646;
    private static final String PREFS = "vectorcraft_saf_uri_map";
    /** Marks a {@code uri:} entry whose document the Save picker created (key: this prefix + staged path). */
    private static final String SAVE_TARGET_MARKER = "save:";

    private final ConcurrentLinkedQueue<String> results = new ConcurrentLinkedQueue<>();
    /** Font import results (File > Add Font File… / Add Font Folder…), kept apart from document picks. */
    private final ConcurrentLinkedQueue<String> fontResults = new ConcurrentLinkedQueue<>();
    private static final int REQ_FONT_FILES = 0x5146;
    private static final int REQ_FONT_FOLDER = 0x5145;
    private static final long FONT_MAX_ONE = 32L * 1024 * 1024;
    private static final long FONT_MAX_BYTES = 4L * 1024 * 1024 * 1024;
    private static final int FONT_MAX_FILES = 5000;
    private static final int FONT_MAX_FOLDERS = 1000;

    private final Map<Integer, Long> requestIds = new HashMap<>();
    private final Map<Long, String> suggestedNames = new HashMap<>();
    private final ExecutorService io = Executors.newSingleThreadExecutor();
    private int captionBarPadding = 0;
    private boolean lightTheme = false;
    private View.OnApplyWindowInsetsListener chainedInsetsListener;

    private final ConcurrentLinkedQueue<String> imeQueue = new ConcurrentLinkedQueue<>();
    private ArtCraftInputView inputView;

    private void wakeNativeLoop() {
        try {
            com.artcraft.ime.ArtCraftIme.wake();
            return;
        } catch (Throwable ignored) {}
        Runnable r = () -> {
            try {
                dispatchKeyEvent(new KeyEvent(KeyEvent.ACTION_DOWN, KeyEvent.KEYCODE_UNKNOWN));
                dispatchKeyEvent(new KeyEvent(KeyEvent.ACTION_UP, KeyEvent.KEYCODE_UNKNOWN));
            } catch (Throwable ignored) {}
        };
        if (Looper.myLooper() == Looper.getMainLooper()) {
            r.run();
        } else {
            runOnUiThread(r);
        }
    }

    private static boolean isFromSoftKeyboard(KeyEvent event) {
        if (event == null) return true;
        if ((event.getFlags() & KeyEvent.FLAG_SOFT_KEYBOARD) != 0) return true;
        if (event.getDeviceId() <= 0) return true;
        InputDevice device = event.getDevice();
        if (device == null || device.isVirtual()) return true;
        return (event.getSource() & InputDevice.SOURCE_KEYBOARD) != InputDevice.SOURCE_KEYBOARD;
    }

    public void onImeCommit(String text) {
        if (text == null || text.isEmpty()) return;
        imeQueue.add(text);
        wakeNativeLoop();
    }

    public void onImeDelete() {
        onImeDelete(1);
    }

    public void onImeDelete(int count) {
        for (int i = 0; i < count; i++) {
            imeQueue.add("\b");
        }
        if (count > 0) {
            wakeNativeLoop();
        }
    }

    public void onImeEnter() {
        imeQueue.add("\n");
        wakeNativeLoop();
    }

    public String pollIme() {
        return imeQueue.poll();
    }

    private volatile boolean imeShowImplicitFlag = false;

    public void imeShow() {
        imeShowWithFlags(false);
    }

    public void imeShowImplicit() {
        imeShowWithFlags(true);
    }

    private void imeShowWithFlags(boolean implicit) {
        imeShowImplicitFlag = implicit;
        runOnUiThread(() -> {
            try {
                if (inputView != null) {
                    inputView.setVisibility(View.VISIBLE);
                    inputView.setFocusable(true);
                    inputView.setFocusableInTouchMode(true);
                    boolean wasVisible = inputView.getVisibility() == View.VISIBLE && inputView.isFocused();
                    if (!wasVisible) {
                        inputView.setVisibility(View.VISIBLE);
                        inputView.setFocusable(true);
                        inputView.setFocusableInTouchMode(true);
                        inputView.requestFocus();
                    }
                    InputMethodManager imm = (InputMethodManager) getSystemService(Context.INPUT_METHOD_SERVICE);
                    if (imm != null) {
                        imm.showSoftInput(inputView, implicit ? InputMethodManager.SHOW_IMPLICIT : 0);
                    }
                }
            } catch (Throwable ignored) {}
        });
    }

    public void imeHide() {
        runOnUiThread(() -> {
            try {
                InputMethodManager imm = (InputMethodManager) getSystemService(Context.INPUT_METHOD_SERVICE);
                if (imm != null) {
                    View decor = getWindow() != null ? getWindow().getDecorView() : null;
                    if (decor != null) {
                        imm.hideSoftInputFromWindow(decor.getWindowToken(), 0);
                    }
                }
                if (inputView != null) {
                    inputView.clearEditable();
                    inputView.clearFocus();
                    inputView.setFocusable(false);
                    inputView.setFocusableInTouchMode(false);
                    inputView.setVisibility(View.GONE);
                }
                Window window = getWindow();
                if (window != null) {
                    View content = window.getDecorView().findViewById(android.R.id.content);
                    if (content instanceof ViewGroup) {
                        ViewGroup vg = (ViewGroup) content;
                        for (int i = 0; i < vg.getChildCount(); i++) {
                            View child = vg.getChildAt(i);
                            if (child != inputView) {
                                child.setFocusable(true);
                                child.setFocusableInTouchMode(true);
                                child.requestFocus();
                                break;
                            }
                        }
                    }
                }
            } catch (Throwable ignored) {}
        });
    }

    private void installInputView() {
        try {
            Window window = getWindow();
            if (window == null) return;
            View decor = window.getDecorView();
            ViewGroup content = decor.findViewById(android.R.id.content);
            if (content != null && inputView == null) {
                inputView = new ArtCraftInputView(this);
                content.addView(inputView, new ViewGroup.LayoutParams(1, 1));
                inputView.setVisibility(View.GONE);
                inputView.setFocusable(false);
                inputView.setFocusableInTouchMode(false);
            }
        } catch (Throwable e) {
            ALogger.e(TAG, "Failed to install input view", e);
        }
    }

    private final class ObservableEditable extends SpannableStringBuilder {
        @Override
        public SpannableStringBuilder replace(int start, int end, CharSequence tb, int tbstart, int tbend) {
            if (inputView != null && !inputView.suppressingWatcher) {
                int deleteCount = end - start;
                if (deleteCount > 0) {
                    for (int i = 0; i < deleteCount; i++) {
                        onImeDelete();
                    }
                }
                int insertCount = tbend - tbstart;
                if (insertCount > 0 && tb != null) {
                    String inserted = tb.subSequence(tbstart, tbend).toString();
                    if (!inserted.isEmpty()) {
                        onImeCommit(inserted);
                    }
                }
            }
            SpannableStringBuilder result = super.replace(start, end, tb, tbstart, tbend);
            if (inputView != null && !inputView.suppressingWatcher && length() > 2000) {
                inputView.suppressingWatcher = true;
                try {
                    super.delete(0, length() - 500);
                    Selection.setSelection(this, length());
                } finally {
                    inputView.suppressingWatcher = false;
                }
            }
            return result;
        }
    }

    private final class ArtCraftInputView extends View {
        private final ObservableEditable editable = new ObservableEditable();
        private boolean suppressingWatcher = false;

        public ArtCraftInputView(Context context) {
            super(context);
            setFocusable(false);
            setFocusableInTouchMode(false);
            setVisibility(View.GONE);
            setWillNotDraw(true);
        }

        public void clearEditable() {
            suppressingWatcher = true;
            try {
                editable.clear();
                Selection.setSelection(editable, 0);
            } finally {
                suppressingWatcher = false;
            }
        }

        public void deleteLastFromEditable() {
            if (editable.length() == 0) return;
            suppressingWatcher = true;
            try {
                int len = editable.length();
                editable.delete(len - 1, len);
                Selection.setSelection(editable, editable.length());
            } finally {
                suppressingWatcher = false;
            }
        }

        @Override
        public boolean onCheckIsTextEditor() {
            return getVisibility() == View.VISIBLE;
        }

        @Override
        public boolean onTouchEvent(MotionEvent event) {
            return false;
        }

        @Override
        public InputConnection onCreateInputConnection(EditorInfo outAttrs) {
            outAttrs.inputType = InputType.TYPE_CLASS_TEXT;
            outAttrs.imeOptions = EditorInfo.IME_FLAG_NO_EXTRACT_UI | EditorInfo.IME_FLAG_NO_FULLSCREEN;
            outAttrs.contentMimeTypes = new String[] {
                "image/png", "image/jpeg", "image/jpg", "image/webp", "image/gif", "image/*"
            };
            return new BaseInputConnection(this, true) {
                @Override
                public Editable getEditable() {
                    return editable;
                }

                @Override
                public boolean commitContent(android.view.inputmethod.InputContentInfo inputContentInfo, int flags, Bundle opts) {
                    if (Build.VERSION.SDK_INT >= 25) {
                        if ((flags & InputConnection.INPUT_CONTENT_GRANT_READ_URI_PERMISSION) != 0) {
                            try {
                                inputContentInfo.requestPermission();
                            } catch (Exception e) {
                                ALogger.e(TAG, "InputContentInfo requestPermission failed", e);
                                return false;
                            }
                        }
                        Uri uri = inputContentInfo.getContentUri();
                        if (uri != null) {
                            io.execute(() -> {
                                try {
                                    File stage = newStageFile(displayName(uri), uri);
                                    copyUriToFile(uri, stage);
                                    rememberUri(stage, uri);
                                    intentPaths.offer(stage.getAbsolutePath());
                                    try {
                                        android.content.ClipboardManager clipboard = (android.content.ClipboardManager) getSystemService(android.content.Context.CLIPBOARD_SERVICE);
                                        if (clipboard != null) {
                                            ClipData clip = ClipData.newUri(getContentResolver(), "Image", uri);
                                            clipboard.setPrimaryClip(clip);
                                        }
                                    } catch (Throwable ignored) {}
                                } catch (Exception e) {
                                    ALogger.e(TAG, "Could not stage committed content: " + uri, e);
                                } finally {
                                    try {
                                        inputContentInfo.releasePermission();
                                    } catch (Throwable ignored) {}
                                }
                            });
                            return true;
                        }
                    }
                    return super.commitContent(inputContentInfo, flags, opts);
                }

                @Override
                public boolean deleteSurroundingText(int beforeLength, int afterLength) {
                    // The mirror Editable only holds text typed through the IME since the last
                    // reset, not the document: a backspace over document text deletes nothing
                    // in the mirror and the watcher diff stays silent, so the editor never sees
                    // it. Delete from the mirror ourselves (watcher suppressed there) and queue
                    // the deletions directly, one \b per code point.
                    for (int i = 0; i < beforeLength; i++) {
                        deleteLastFromEditable();
                    }
                    if (beforeLength > 0) {
                        onImeDelete(beforeLength);
                    }
                    if (afterLength > 0) {
                        suppressingWatcher = true;
                        try {
                            super.deleteSurroundingText(0, afterLength);
                        } finally {
                            suppressingWatcher = false;
                        }
                    }
                    return true;
                }

                @Override
                public boolean deleteSurroundingTextInCodePoints(int beforeLength, int afterLength) {
                    return deleteSurroundingText(beforeLength, afterLength);
                }

                @Override
                public boolean sendKeyEvent(KeyEvent event) {
                    // DEL/ENTER from any keyboard (soft or hardware) queue directly: the mirror
                    // may be empty or just reset, in which case letting the default
                    // implementation delete from it queues nothing and the editor never deletes.
                    if (event != null && event.getAction() == KeyEvent.ACTION_DOWN) {
                        if (event.getKeyCode() == KeyEvent.KEYCODE_DEL) {
                            deleteLastFromEditable();
                            onImeDelete();
                            return true;
                        } else if (event.getKeyCode() == KeyEvent.KEYCODE_ENTER) {
                            onImeEnter();
                            return true;
                        }
                    } else if (event != null && event.getAction() == KeyEvent.ACTION_UP) {
                        if (event.getKeyCode() == KeyEvent.KEYCODE_DEL || event.getKeyCode() == KeyEvent.KEYCODE_ENTER) {
                            return true;
                        }
                    }
                    return super.sendKeyEvent(event);
                }

                @Override
                public boolean performEditorAction(int actionCode) {
                    onImeEnter();
                    return true;
                }
            };
        }
    }

    // Documents the system asked this app to open (an ACTION_VIEW/ACTION_SEND it is registered for):
    // the private path of each staged copy, drained one per call by the Rust shell through
    // intentPoll() and opened exactly like a file chosen in the picker.
    private final ConcurrentLinkedQueue<String> intentPaths = new ConcurrentLinkedQueue<>();

    // Desktop-style drag and drop: dragging a file out of the Files app (or a browser) onto this
    // window in split-screen lands it in the same intentPaths queue as a shared file, so the Rust
    // shell opens it through the unchanged intentPoll() path - one document per drop, pictures
    // landing on the open page wherever the app's inbox inserts them.
    private final View.OnDragListener dropListener = new View.OnDragListener() {
        @Override
        public boolean onDrag(View view, DragEvent event) {
            try {
                switch (event.getAction()) {
                    case DragEvent.ACTION_DRAG_STARTED: {
                        // Accept drags that declare file-related MIME types. Note that
                        // event.getClipData() is null during ACTION_DRAG_STARTED on Android,
                        // so we inspect ClipDescription here and validate URIs on ACTION_DROP.
                        ClipDescription desc = event.getClipDescription();
                        if (desc != null && hasFileMimeType(desc)) {
                            return true;
                        }
                        return !collectDragUris(event.getClipData()).isEmpty();
                    }
                    case DragEvent.ACTION_DRAG_ENTERED:
                    case DragEvent.ACTION_DRAG_LOCATION:
                    case DragEvent.ACTION_DRAG_EXITED:
                    case DragEvent.ACTION_DRAG_ENDED:
                        // Take the enter as well: the framework keeps a drag with the view that
                        // accepted the enter and hands the drop to that same view, so declining
                        // the enter here would swallow the drop before it arrives.
                        return true;
                    case DragEvent.ACTION_DROP: {
                        List<Uri> uris = collectDragUris(event.getClipData());
                        if (uris.isEmpty()) return false;
                        // Request temporary read access to content:// URIs carried by the drop;
                        // without this, Android denies ContentResolver access with SecurityException.
                        DragAndDropPermissions permissions = null;
                        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.N) {
                            permissions = requestDragAndDropPermissions(event);
                        }
                        // Keep a persistable grant if the source offered one, then copy on the I/O
                        // thread while the drop permission is held.
                        for (Uri uri : uris) persistDroppedPermission(uri);
                        stageDroppedFiles(uris, permissions);
                        return true;
                    }
                    default:
                        return false;
                }
            } catch (Throwable error) {
                ALogger.e(TAG, "Could not handle a dragged file", error);
                return false;
            }
        }

        private boolean hasFileMimeType(ClipDescription desc) {
            int count = desc.getMimeTypeCount();
            for (int i = 0; i < count; i++) {
                String mimeType = desc.getMimeType(i);
                if (mimeType != null && (mimeType.startsWith("application/") ||
                        mimeType.startsWith("image/") ||
                        mimeType.startsWith("video/") ||
                        mimeType.startsWith("audio/") ||
                        mimeType.startsWith("text/") ||
                        mimeType.startsWith("font/") ||
                        mimeType.startsWith("model/") ||
                        mimeType.startsWith("vnd.android.") ||
                        "message/rfc822".equals(mimeType) ||
                        "*/*".equals(mimeType))) {
                    return true;
                }
            }
            return false;
        }
    };

    /** App-private storage root, used by the Rust shell for preferences and scratch data. */
    public String vcFilesDir() {
        return appStorageDir().getAbsolutePath();
    }

    /**
     * True on phones: the display's smallest side is below 600 dp, so the launch applies the
     * app's own phone scale; tablets, desktops and PC-class devices (ChromeOS, DeX) stay at Auto.
     * It measures the display (getRealMetrics), not this window, so a phone-sized window on a
     * large screen is not taken for a phone. It is a width-in-dp test, not a density test: a
     * high-density phone is still a phone, and a low-density tablet is not.
     */
    public boolean isHighDensityDevice() {
        try {
            // The display's smallest width, not this window's: a phone-sized window on a
            // Chromebook, in DeX or in a freeform window is still on a large screen and must not
            // get the phone interface scale (#199, #212). PC-class devices never do.
            android.content.pm.PackageManager pm = getPackageManager();
            if (pm.hasSystemFeature("android.hardware.type.pc")
                    || pm.hasSystemFeature("org.chromium.arc")
                    || pm.hasSystemFeature("org.chromium.arc.device_management")) {
                return false;
            }
            android.util.DisplayMetrics real = new android.util.DisplayMetrics();
            getWindowManager().getDefaultDisplay().getRealMetrics(real);
            if (real.density <= 0f) {
                return getResources().getConfiguration().smallestScreenWidthDp < 600;
            }
            return Math.min(real.widthPixels, real.heightPixels) / real.density < 600f;
        } catch (Throwable error) {
            ALogger.w(TAG, "Could not read screen size; leaving UI scale at Auto", error);
            return false;
        }
    }

    /**
     * The app's private storage root: the app-specific external directory
     * {@code /storage/emulated/0/Android/data/<pkg>/files} whenever the device has it, so the
     * preferences, exports and the working copies of SAF documents stay reachable over USB/MTP, and
     * the internal directory otherwise.
     */
    private void migrateLegacyStorage(File targetMediaDir) {
        if (targetMediaDir == null) return;
        try {
            File legacyDataDir = getExternalFilesDir(null);
            if (legacyDataDir != null && legacyDataDir.exists()) {
                if (!legacyDataDir.getCanonicalPath().equals(targetMediaDir.getCanonicalPath())) {
                    copyOrMoveDir(legacyDataDir, targetMediaDir);
                }
            }
            if (legacyDataDir != null) {
                File pkgDataDir = legacyDataDir.getParentFile();
                if (pkgDataDir != null && pkgDataDir.exists()) {
                    File[] sub = pkgDataDir.listFiles();
                    if (sub != null) {
                        for (File f : sub) {
                            if (!"files".equals(f.getName())) {
                                copyOrMoveDir(f, new File(targetMediaDir, f.getName()));
                            }
                        }
                    }
                }
            }
        } catch (Throwable t) {
            ALogger.w("ArtcraftStorage", "Legacy migration error: " + t.getMessage());
        }
    }

    private static void copyOrMoveDir(File src, File dst) {
        if (!src.exists()) return;
        if (src.isDirectory()) {
            if (!dst.exists()) dst.mkdirs();
            File[] list = src.listFiles();
            if (list != null) {
                for (File f : list) {
                    copyOrMoveDir(f, new File(dst, f.getName()));
                }
            }
            src.delete();
        } else {
            if (src.renameTo(dst)) return;
            try (java.io.InputStream in = new java.io.FileInputStream(src);
                 java.io.OutputStream out = new java.io.FileOutputStream(dst)) {
                byte[] buf = new byte[8192];
                int n;
                while ((n = in.read(buf)) > 0) out.write(buf, 0, n);
                out.flush();
                src.delete();
            } catch (Throwable ignored) {}
        }
    }

    private File appStorageDir() {
        File target = null;
        try {
            File[] mediaDirs = getExternalMediaDirs();
            if (mediaDirs != null && mediaDirs.length > 0 && mediaDirs[0] != null) {
                if (mediaDirs[0].exists() || mediaDirs[0].mkdirs()) {
                    target = mediaDirs[0];
                }
            }
        } catch (Throwable ignored) {}
        if (target == null) {
            File external = getExternalFilesDir(null);
            if (external != null) {
                String path = external.getAbsolutePath().replace("/Android/data/", "/Android/media/");
                File mediaDir = new File(path);
                if (mediaDir.exists() || mediaDir.mkdirs()) {
                    target = mediaDir;
                } else {
                    target = external;
                }
            } else {
                target = getFilesDir();
            }
        }
        migrateLegacyStorage(target);
        return target;
    }

    /**
     * Hide the status and navigation bars so the egui canvas owns the whole screen.
     *
     * <p>The theme's {@code windowFullscreen} flag only hides the status bar; the navigation bar
     * stays until the window is put in sticky-immersive mode, and the system restores the bars
     * after a gesture or when the SAF picker activity closes. {@code onWindowFocusChanged} re-applies
     * it when focus returns.
     */
    /**
     * Ask once, on first launch, for broad file access so the app can read and write the device's
     * own storage — the files the user opens or exports directly, and the font folders the builder
     * links for the shell (the device's own faces and the user's {@code Fonts} folder). Android
     * 11+ grants it through the "All files access" settings screen; older versions request it at
     * runtime. The ask is remembered so a refusal never nags; the grant can be changed later in
     * Settings.
     */
    /**
     * Ask the user for broad device file access ("All files access"), so the app's own file
     * browsers can read and write files beyond the ones picked through SAF, and the font
     * folders the shell links are readable.
     *
     * The ask is repeated on every launch until the user grants it: the permission is what the
     * app needs to work with the device's storage, and a dismissal is not an answer that lasts.
     * Once it is granted, nothing is asked any more.
     */
    private void requestStoragePermission() {
        try {
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.R) {
                if (Environment.isExternalStorageManager()) return;
                Intent intent = new Intent(Settings.ACTION_MANAGE_APP_ALL_FILES_ACCESS_PERMISSION);
                intent.setData(Uri.parse("package:" + getPackageName()));
                startActivity(intent);
            } else if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.M) {
                if (checkSelfPermission(Manifest.permission.READ_EXTERNAL_STORAGE) == PackageManager.PERMISSION_GRANTED) return;
                requestPermissions(
                        new String[] {
                            Manifest.permission.READ_EXTERNAL_STORAGE,
                            Manifest.permission.WRITE_EXTERNAL_STORAGE
                        },
                        REQ_PERMISSIONS);
            }
        } catch (Exception e) {
            ALogger.e(TAG, "Could not request file access", e);
        }
    }

    public boolean isDesktopOrFreeform() {
        try {
            if (isInMultiWindowMode()) return true;
            Configuration config = getResources().getConfiguration();
            if ((config.uiMode & Configuration.UI_MODE_TYPE_MASK) == Configuration.UI_MODE_TYPE_DESK) {
                return true;
            }
            if (config.toString().contains("semDesktopModeEnabled=1") || config.toString().contains("desk-mode")) {
                return true;
            }
            PackageManager pm = getPackageManager();
            if (pm != null && (
                    pm.hasSystemFeature("org.chromium.arc") ||
                    pm.hasSystemFeature("org.chromium.arc.device_management") ||
                    (Build.VERSION.SDK_INT >= 27 && pm.hasSystemFeature(PackageManager.FEATURE_PC))
            )) {
                return true;
            }
        } catch (Throwable ignored) {}
        return false;
    }

    public int getSafeInsetTop() {
        return captionBarPadding;
    }

    private void applyImmersiveFullscreen() {
        Window window = getWindow();
        if (window == null) {
            return;
        }
        if (isDesktopOrFreeform()) {
            return;
        }
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.R) {
            WindowInsetsController controller = window.getInsetsController();
            if (controller != null) {
                controller.hide(WindowInsets.Type.systemBars());
                controller.setSystemBarsBehavior(
                        WindowInsetsController.BEHAVIOR_SHOW_TRANSIENT_BARS_BY_SWIPE);
            }
        } else {
            window.getDecorView().setSystemUiVisibility(
                    View.SYSTEM_UI_FLAG_IMMERSIVE_STICKY
                            | View.SYSTEM_UI_FLAG_LAYOUT_STABLE
                            | View.SYSTEM_UI_FLAG_LAYOUT_HIDE_NAVIGATION
                            | View.SYSTEM_UI_FLAG_LAYOUT_FULLSCREEN
                            | View.SYSTEM_UI_FLAG_HIDE_NAVIGATION
                            | View.SYSTEM_UI_FLAG_FULLSCREEN);
        }
    }

    private void applyEdgeToEdge() {
        Window window = getWindow();
        if (window == null) {
            return;
        }
        WindowCompat.setDecorFitsSystemWindows(window, false);
        try {
            window.setStatusBarColor(0x00000000);
            window.setNavigationBarColor(0x00000000);
        } catch (Throwable error) {
            ALogger.i(TAG, "This device does not accept transparent system bars", error);
        }
    }

    private void applyCaptionBarInsets(WindowInsets insets) {
        try {
            Window window = getWindow();
            if (window == null) {
                return;
            }
            View decor = window.getDecorView();
            View content = decor.findViewById(android.R.id.content);
            if (content == null) {
                return;
            }
            int top = 0;
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.R) {
                WindowInsets rootInsets = insets != null ? insets : decor.getRootWindowInsets();
                if (rootInsets != null) {
                    top = rootInsets.getInsets(WindowInsets.Type.captionBar()).top;
                    if (top == 0 && isDesktopOrFreeform()) {
                        top = rootInsets.getInsetsIgnoringVisibility(
                                WindowInsets.Type.captionBar() | WindowInsets.Type.statusBars()).top;
                    }
                }
            } else if (insets != null) {
                top = insets.getSystemWindowInsetTop();
            }
            if (top == captionBarPadding) {
                return;
            }
            captionBarPadding = top;
            content.setBackgroundColor(top > 0 ? (lightTheme ? 0xFFF5F5F5 : 0xFF1E1E1E) : 0x00000000);
            content.setPadding(0, top, 0, 0);
            if (content.getLayoutParams() instanceof ViewGroup.MarginLayoutParams) {
                ViewGroup.MarginLayoutParams mlp = (ViewGroup.MarginLayoutParams) content.getLayoutParams();
                if (mlp.topMargin != top) {
                    mlp.topMargin = top;
                    content.setLayoutParams(mlp);
                    content.requestLayout();
                }
            }
        } catch (Throwable error) {
            ALogger.i(TAG, "Could not inset the interface below the window's title bar", error);
        }
    }

    private void installCaptionBarInsets() {
        try {
            Window window = getWindow();
            if (window == null) {
                return;
            }
            View decor = window.getDecorView();
            decor.setOnApplyWindowInsetsListener((view, insets) -> {
                applyCaptionBarInsets(insets);
                View.OnApplyWindowInsetsListener next = chainedInsetsListener;
                return next != null ? next.onApplyWindowInsets(view, insets) : insets;
            });
            decor.requestApplyInsets();
        } catch (Throwable error) {
            ALogger.i(TAG, "Could not watch the window's title-bar insets", error);
        }
    }

    public void setBarIconAppearance(boolean lightTheme) {
        runOnUiThread(() -> {
            try {
                this.lightTheme = lightTheme;
                if (captionBarPadding > 0) {
                    View content = getWindow() != null
                            ? getWindow().getDecorView().findViewById(android.R.id.content) : null;
                    if (content != null) {
                        content.setBackgroundColor(lightTheme ? 0xFFF5F5F5 : 0xFF1E1E1E);
                    }
                }
                Window window = getWindow();
                if (window == null) {
                    return;
                }
                WindowInsetsControllerCompat insetsController =
                        WindowCompat.getInsetsController(window, window.getDecorView());
                if (insetsController != null) {
                    insetsController.setAppearanceLightStatusBars(lightTheme);
                    insetsController.setAppearanceLightNavigationBars(lightTheme);
                }
            } catch (Throwable error) {
                ALogger.e(TAG, "Could not style the system-bar icons", error);
            }
        });
    }

    private void suppressSelectionHandles() {
        try {
            View decor = getWindow() != null ? getWindow().getDecorView() : null;
            if (decor != null) {
                suppressLongClick(decor);
                decor.post(() -> suppressLongClick(decor));
            }
        } catch (Throwable error) {
            ALogger.i(TAG, "Could not suppress selection handles", error);
        }
    }

    private void suppressLongClick(View view) {
        if (view == null) return;
        view.setLongClickable(false);
        view.setOnLongClickListener(v -> v != null);
        view.setOnHoverListener(null);
        if (view instanceof ViewGroup) {
            ViewGroup group = (ViewGroup) view;
            for (int i = 0; i < group.getChildCount(); i++) {
                suppressLongClick(group.getChildAt(i));
            }
        }
    }

    private static final int SAMSUNG_PEN_DOWN = 211;
    private boolean sideButtonHeld = false;

    @Override
    public boolean dispatchTouchEvent(MotionEvent e) {
        if (e == null) return super.dispatchTouchEvent(e);
        int samsung = e.getActionMasked() - SAMSUNG_PEN_DOWN;
        sideButtonHeld = samsung >= 0 && samsung <= 3;
        if (sideButtonHeld) {
            int[] standard = {MotionEvent.ACTION_DOWN, MotionEvent.ACTION_UP, MotionEvent.ACTION_MOVE, MotionEvent.ACTION_CANCEL};
            e.setAction(standard[samsung] | (e.getAction() & MotionEvent.ACTION_POINTER_INDEX_MASK));
        }

        int action = e.getActionMasked();
        if (action == MotionEvent.ACTION_DOWN || action == MotionEvent.ACTION_POINTER_DOWN) {
            int i = e.getActionIndex();
            int tool = e.getToolType(i);
            if (tool == MotionEvent.TOOL_TYPE_STYLUS || tool == MotionEvent.TOOL_TYPE_ERASER) {
                if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.LOLLIPOP) {
                    getWindow().getDecorView().requestUnbufferedDispatch(e);
                }
            }
        }
        return super.dispatchTouchEvent(e);
    }

    @Override
    public boolean dispatchGenericMotionEvent(MotionEvent event) {
        if (event != null) {
            int tool = event.getToolType(event.getActionIndex());
            if (tool == MotionEvent.TOOL_TYPE_STYLUS || tool == MotionEvent.TOOL_TYPE_ERASER) {
                if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.LOLLIPOP) {
                    getWindow().getDecorView().requestUnbufferedDispatch(event);
                }
            }
            if (event.isFromSource(android.view.InputDevice.SOURCE_TOUCHPAD) ||
                event.isFromSource(android.view.InputDevice.SOURCE_MOUSE) ||
                event.isFromSource(android.view.InputDevice.SOURCE_STYLUS)) {
                return super.dispatchGenericMotionEvent(event);
            }
        }
        return super.dispatchGenericMotionEvent(event);
    }

    @Override
    public ActionMode onWindowStartingActionMode(ActionMode.Callback callback, int type) {
        return null;
    }

    @Override
    public ActionMode onWindowStartingActionMode(ActionMode.Callback callback) {
        return null;
    }

    @Override
    protected void onResume() {
        super.onResume();
        suppressSelectionHandles();
    }

    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);
        getWindow().getDecorView().setFilterTouchesWhenObscured(true);
        applyEdgeToEdge();
        applyImmersiveFullscreen();
        // The native surface view is attached after onCreate and can reset the window state:
        // re-apply once the first layout pass runs.
        Window window = getWindow();
        if (window != null) {
            window.setFlags(WindowManager.LayoutParams.FLAG_HARDWARE_ACCELERATED, WindowManager.LayoutParams.FLAG_HARDWARE_ACCELERATED);
        window.getDecorView().post(this::applyImmersiveFullscreen);
        }
        installCaptionBarInsets();
        suppressSelectionHandles();
        installDropTarget();
        installInputView();
        // Once, on the first launch: the settings screen that grants the app access to the device's
        // storage (the font folders the shell links included). Answered later, outside the app, so
        // the links the shell makes at startup are refreshed when the access arrives.
        requestStoragePermission();
        handleIncomingFiles(getIntent());
        // Ask GitHub whether a newer builder release exists (a few seconds in, off the main
        // thread). The shared checker is installed next to this Activity by the builder.
        com.artcraft.updater.UpdateCheck.start(this);
    }

    @Override
    protected void onNewIntent(Intent intent) {
        super.onNewIntent(intent);
        // singleTask launch mode: opening a registered file type while the app runs lands here
        // instead of onCreate, so stage it for the shell the same way.
        setIntent(intent);
        applyImmersiveFullscreen();
        handleIncomingFiles(intent);
    }

    /**
     * On a real finish, end the process instead of running NativeActivity's teardown: the game
     * glue's destroy handshake waits for the Rust thread to acknowledge the destroy, which
     * winit's Android backend doesn't do once eframe's loop has stopped -- the main thread
     * would hang there, and every later launch in this process with it, since winit's event
     * loop cannot be created twice in one process. Staged file copies get a moment to land
     * before the process goes.
     */
    @Override
    protected void onDestroy() {
        if (isFinishing()) {
            io.shutdown();
            try {
                if (!io.awaitTermination(20, TimeUnit.SECONDS)) {
                    ALogger.w(TAG, "staged copies still copying after 20 s; ending anyway");
                }
            } catch (InterruptedException e) {
                Thread.currentThread().interrupt();
            }
            ALogger.i(TAG, "finished; ending the process");
            android.os.Process.killProcess(android.os.Process.myPid());
        }
        super.onDestroy();
    }

    @Override
    public void onWindowFocusChanged(boolean hasFocus) {
        super.onWindowFocusChanged(hasFocus);
        if (hasFocus) {
            applyImmersiveFullscreen();
            suppressSelectionHandles();
            if (inputView != null && inputView.getVisibility() == View.VISIBLE) {
                if (!inputView.isFocused()) {
                    inputView.requestFocus();
                }
                inputView.post(() -> {
                    if (inputView != null && inputView.getVisibility() == View.VISIBLE) {
                        InputMethodManager imm = (InputMethodManager) getSystemService(Context.INPUT_METHOD_SERVICE);
                        if (imm != null) {
                            imm.showSoftInput(inputView, imeShowImplicitFlag ? InputMethodManager.SHOW_IMPLICIT : 0);
                        }
                    }
                });
            }
        }
    }

    @Override
    public void onConfigurationChanged(Configuration newConfig) {
        super.onConfigurationChanged(newConfig);
        applyImmersiveFullscreen();
        try {
            dispatchKeyEvent(new KeyEvent(KeyEvent.ACTION_DOWN, KeyEvent.KEYCODE_UNKNOWN));
            dispatchKeyEvent(new KeyEvent(KeyEvent.ACTION_UP, KeyEvent.KEYCODE_UNKNOWN));
        } catch (Throwable ignored) {}
    }

    /**
     * Hand the Rust shell the private path of one file the system asked us to open (or that another
     * app shared with us), or {@code null} when nothing is queued. Each staged copy is delivered
     * once and then opened exactly like a file chosen in the open picker.
     */
    public String intentPoll() {
        return intentPaths.poll();
    }

    /**
     * How many files the system (or another app's drop) handed us that the shell has not opened
     * yet. Asked without taking anything off the queue, so the frame that opens the file still
     * finds it there. The shell's watcher thread uses it to wake an idle app: egui runs a frame
     * only when something asks it to, so a file that arrives while the app sits untouched would
     * otherwise wait in the queue until the user happened to touch the screen.
     */
    public int intentPending() {
        return intentPaths.size();
    }

    /** Every {@code content://} URI the drag carries (text-only drags yield nothing). */
    private List<Uri> collectDragUris(ClipData clip) {
        List<Uri> uris = new ArrayList<>();
        if (clip == null) return uris;
        for (int i = 0; i < clip.getItemCount(); i++) {
            Uri uri = clip.getItemAt(i).getUri();
            if (uri != null && "content".equalsIgnoreCase(uri.getScheme())) {
                uris.add(uri);
            } else if (uri != null) {
                ALogger.w(TAG, "Rejected non-content drag URI: " + uri);
            }
        }
        return uris;
    }

    /**
     * Best-effort persistable grant for a dropped URI. Drag-and-drop only grants temporary
     * access, so a source that offered a persistable grant (the system file picker does) keeps
     * the copy below readable even after the drag ends; the rest are copied while the drop's
     * temporary grant still holds. Write access is asked for first, because a dropped document
     * is saved back to the place it came from (the staged copy remembers the source URI), and a
     * provider that only offered read access still gets the read grant.
     */
    private void persistDroppedPermission(Uri uri) {
        Exception failure = null;
        int[] grants = {
                Intent.FLAG_GRANT_READ_URI_PERMISSION | Intent.FLAG_GRANT_WRITE_URI_PERMISSION,
                Intent.FLAG_GRANT_READ_URI_PERMISSION,
        };
        for (int flags : grants) {
            try {
                getContentResolver().takePersistableUriPermission(uri, flags);
                return;
            } catch (Exception e) {
                failure = e;
            }
        }
        ALogger.i(TAG, "Provider did not offer a persistable grant for " + uri, failure);
    }

    /**
     * Copy dropped files into app-private staging and queue their paths for the Rust shell,
     * mirroring the shared-file path: the copy runs off the UI thread and the shell picks each
     * path up on a later {@link #intentPoll()}.
     */
    private void stageDroppedFiles(List<Uri> uris, DragAndDropPermissions permissions) {
        io.execute(() -> {
            try {
                for (Uri uri : uris) {
                    try {
                        File stage = newStageFile(displayName(uri), uri);
                        copyUriToFile(uri, stage);
                        rememberUri(stage, uri);
                        intentPaths.offer(stage.getAbsolutePath());
                        wakeNativeLoop();
                        ALogger.i(TAG, "Dropped file staged: " + stage.getAbsolutePath());
                    } catch (Exception e) {
                        ALogger.e(TAG, "Could not stage the dropped file: " + uri, e);
                    }
                }
            } finally {
                if (permissions != null && Build.VERSION.SDK_INT >= Build.VERSION_CODES.N) {
                    try {
                        permissions.release();
                    } catch (Throwable ignored) {}
                }
            }
        });
    }

    /**
     * Listen for drags on the whole window: the decor, the content frame and every child of it
     * (the native surface and the keyboard host), so the drop is caught whichever view the
     * system considers to be under the pointer. Views that don't handle a drag pass it on, so
     * the same listener on all of them never conflicts.
     */
    private void installDropTarget() {
        try {
            Window window = getWindow();
            if (window == null) return;
            View decor = window.getDecorView();
            decor.setOnDragListener(dropListener);
            View content = decor.findViewById(android.R.id.content);
            if (content == null) return;
            content.setOnDragListener(dropListener);
            if (content instanceof ViewGroup) {
                ViewGroup group = (ViewGroup) content;
                for (int i = 0; i < group.getChildCount(); i++) {
                    group.getChildAt(i).setOnDragListener(dropListener);
                }
            }
        } catch (Throwable error) {
            ALogger.e(TAG, "Could not install the drag-and-drop target", error);
        }
    }

    /** One queued picker result as JSON, or null; polled by the Rust shell every frame. */
    public String vcPollPickerResult() {
        return results.poll();
    }

    /** The font import result queue (see vcRequestFontFiles). */
    public String vcPollFonts() { return fontResults.poll(); }

    /** Pick one or more font files; the copies land in app-private custom-fonts/. */
    public void vcRequestFontFiles(long id, boolean multiple) {
    ALogger.i(TAG, "vcRequestFontFiles requested (multiple=" + multiple + ")");
        runOnUiThread(() -> {
            try {
                Intent intent = new Intent(Intent.ACTION_OPEN_DOCUMENT);
                intent.addCategory(Intent.CATEGORY_OPENABLE);
                intent.setType("*/*");
                intent.putExtra(Intent.EXTRA_ALLOW_MULTIPLE, true);
                intent.addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION);
                requestIds.put(REQ_FONT_FILES, id);
                startActivityForResult(intent, REQ_FONT_FILES);
            } catch (Exception e) {
                fontEvent(id, "error", "Could not open the font picker: " + e, null);
            }
        });
    }

    /** Pick a folder of fonts; it is walked with a bound and the fonts copied into custom-fonts/. */
    public void vcRequestFontFolder(long id) {
        runOnUiThread(() -> {
            try {
                Intent intent = new Intent(Intent.ACTION_OPEN_DOCUMENT_TREE);
                intent.addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION);
                requestIds.put(REQ_FONT_FOLDER, id);
                startActivityForResult(intent, REQ_FONT_FOLDER);
            } catch (Exception e) {
                fontEvent(id, "error", "Could not open the font folder picker: " + e, null);
            }
        });
    }

    /**
     * Launch the SAF open picker. The result (staged file paths or a cancellation) is queued for
     * {@link #vcPollPickerResult()}.
     *
     * @param id       opaque request id chosen by the caller
     * @param multiple whether several files may be picked (Place…)
     * @param mime     the MIME type to filter on, or null/"*&#47;*" for every file
     */
    public void vcRequestOpen(long id, boolean multiple, String mime) {
    ALogger.i(TAG, "vcRequestOpen requested (multiple=" + multiple + ")");
        runOnUiThread(() -> {
            try {
                Intent intent = new Intent(Intent.ACTION_OPEN_DOCUMENT);
                intent.addCategory(Intent.CATEGORY_OPENABLE);
                intent.setType(mime == null || mime.isEmpty() ? "*/*" : mime);
                intent.putExtra(Intent.EXTRA_ALLOW_MULTIPLE, true);
                intent.addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION
                        | Intent.FLAG_GRANT_WRITE_URI_PERMISSION
                        | Intent.FLAG_GRANT_PERSISTABLE_URI_PERMISSION);
                requestIds.put(REQ_OPEN, id);
                startActivityForResult(intent, REQ_OPEN);
            } catch (Exception e) {
                enqueueError(id, "open", e.toString());
            }
        });
    }

    /**
     * Launch the SAF create-document picker. The chosen document's staged path is queued; bytes
     * written to that path are copied to the chosen document by {@link #vcCommitIfMapped(String)}.
     *
     * @param id            opaque request id chosen by the caller
     * @param suggestedName the file name to suggest, including the extension
     * @param mime          the MIME type to use, or null to derive one from the name
     */
    public void vcRequestSave(long id, String suggestedName, String mime) {
        runOnUiThread(() -> {
            try {
                String name = safeName(suggestedName == null ? "Untitled.svg" : suggestedName);
                Intent intent = new Intent(Intent.ACTION_CREATE_DOCUMENT);
                intent.addCategory(Intent.CATEGORY_OPENABLE);
                String resolvedMime = (mime == null || mime.isEmpty() || "*/*".equals(mime)) ? mimeFor(name) : mime;
                intent.setType(resolvedMime);
                intent.putExtra(Intent.EXTRA_TITLE, name);
                intent.addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION
                        | Intent.FLAG_GRANT_WRITE_URI_PERMISSION
                        | Intent.FLAG_GRANT_PERSISTABLE_URI_PERMISSION);
                requestIds.put(REQ_SAVE, id);
                suggestedNames.put(id, name);
                startActivityForResult(intent, REQ_SAVE);
            } catch (Exception e) {
                enqueueError(id, "save", e.toString());
            }
        });
    }

    /**
     * Launch the SAF folder picker. Only folders on device storage ({@code primary:...} or mounted
     * storage volumes) map to a real filesystem path; other providers answer with an error.
     */
    public void vcRequestFolder(long id) {
        runOnUiThread(() -> {
            try {
                Intent intent = new Intent(Intent.ACTION_OPEN_DOCUMENT_TREE);
                intent.addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION
                        | Intent.FLAG_GRANT_WRITE_URI_PERMISSION
                        | Intent.FLAG_GRANT_PERSISTABLE_URI_PERMISSION
                        | Intent.FLAG_GRANT_PREFIX_URI_PERMISSION);
                if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
                    try {
                        File docsDir = Environment.getExternalStoragePublicDirectory(Environment.DIRECTORY_DOCUMENTS);
                        if (!docsDir.exists()) docsDir.mkdirs();
                        Uri docsTreeUri = DocumentsContract.buildTreeDocumentUri(
                                "com.android.externalstorage.documents",
                                "primary:Documents"
                        );
                        intent.putExtra(DocumentsContract.EXTRA_INITIAL_URI, docsTreeUri);
                    } catch (Exception e) {
                        ALogger.w(TAG, "Could not set initial tree URI for folder picker", e);
                    }
                }
                requestIds.put(REQ_FOLDER, id);
                startActivityForResult(intent, REQ_FOLDER);
            } catch (Exception e) {
                enqueueError(id, "folder", e.toString());
            }
        });
    }

    private String treeToPath(Uri tree) {
        try {
            String documentId = DocumentsContract.getTreeDocumentId(tree);
            if (documentId == null) return null;
            int colon = documentId.indexOf(':');
            if (colon < 0) return null;
            String volume = documentId.substring(0, colon);
            String relative = documentId.substring(colon + 1);
            File base;
            if ("primary".equalsIgnoreCase(volume)) {
                base = Environment.getExternalStorageDirectory();
            } else {
                base = new File("/storage/" + volume);
                if (!base.exists()) {
                    File[] externalDirs = getExternalFilesDirs(null);
                    if (externalDirs != null) {
                        for (File f : externalDirs) {
                            if (f != null && f.getAbsolutePath().contains(volume)) {
                                int idx = f.getAbsolutePath().indexOf(volume);
                                base = new File(f.getAbsolutePath().substring(0, idx + volume.length()));
                                break;
                            }
                        }
                    }
                }
            }
            return relative.isEmpty() ? base.getAbsolutePath() : new File(base, relative).getAbsolutePath();
        } catch (Exception e) {
            return null;
        }
    }

    @Override
    protected void onActivityResult(int requestCode, int resultCode, Intent data) {
        super.onActivityResult(requestCode, resultCode, data);
        if (requestCode == REQ_FONT_FILES || requestCode == REQ_FONT_FOLDER) {
            handleFontResult(requestCode, resultCode, data);
            return;
        }
        if (requestCode != REQ_OPEN && requestCode != REQ_SAVE && requestCode != REQ_FOLDER) {
            return;
        }
        Long boxedId = requestIds.remove(requestCode);
        if (boxedId == null) {
            return;
        }
        final long id = boxedId;
        final String kind = requestCode == REQ_OPEN ? "open" : requestCode == REQ_SAVE ? "save" : "folder";
        if (resultCode != RESULT_OK || data == null) {
            suggestedNames.remove(id);
            enqueueCancel(id, kind);
            return;
        }
        if (requestCode == REQ_FOLDER) {
            Uri tree = data.getData();
            String path = tree == null ? null : treeToPath(tree);
            if (path == null) {
                enqueueError(id, kind, "Only folders on device storage can be opened");
                return;
            }
            persistPermission(tree, data);
            enqueuePaths(id, "folder", new String[] { path });
            return;
        }
        if (requestCode == REQ_SAVE) {
            Uri uri = data.getData();
            if (uri == null) {
                enqueueCancel(id, kind);
                return;
            }
            persistPermission(uri, data);
            try {
                String name = displayName(uri);
                if (name == null || name.trim().isEmpty()) {
                    name = suggestedNames.getOrDefault(id, "Untitled.svg");
                }
                name = keepSuggestedExtension(name, suggestedNames.get(id));
                name = extensionLast(name);
                Uri target = renameDocument(uri, name);
                if (!target.equals(uri)) {
                    persistPermission(target, data);
                }
                File stage = newStageFile(name, target);
                rememberUri(stage, target, true);
                enqueuePaths(id, "save", new String[] { stage.getAbsolutePath() });
            } catch (Exception e) {
                enqueueError(id, kind, e.toString());
            } finally {
                suggestedNames.remove(id);
            }
            return;
        }

        List<Uri> uris = new ArrayList<>();
        ClipData clip = data.getClipData();
        if (clip != null) {
            for (int i = 0; i < clip.getItemCount(); i++) {
                Uri uri = clip.getItemAt(i).getUri();
                if (uri != null) {
                    uris.add(uri);
                }
            }
        } else if (data.getData() != null) {
            uris.add(data.getData());
        }
        if (uris.isEmpty()) {
            enqueueCancel(id, kind);
            return;
        }
        for (Uri uri : uris) {
            persistPermission(uri, data);
        }
        io.execute(() -> {
            try {
                JSONArray paths = new JSONArray();
                for (Uri uri : uris) {
                    File stage = newStageFile(displayName(uri), uri);
                    copyUriToFile(uri, stage);
                    rememberUri(stage, uri);
                    paths.put(stage.getAbsolutePath());
                }
                enqueuePathsArray(id, "open", paths);
            } catch (Exception e) {
                enqueueError(id, "open", e.toString());
            }
        });
    }

    /**
     * Commit an app-private staged file to its remembered SAF URI; called by the Rust shell after
     * every write. Returns {@code "NONE"} for an ordinary private path, {@code "OK"} after a
     * successful commit, or {@code "ERROR:<message>"} when the provider refused the write.
     */
    public String vcCommitIfMapped(String path) {
        try {
            String uriText = getSharedPreferences(PREFS, MODE_PRIVATE).getString("uri:" + path, null);
            if (uriText == null) uriText = uriForSibling(path);
            if (uriText == null) return "NONE";
            Uri uri = Uri.parse(uriText);
            if (!"content".equalsIgnoreCase(uri.getScheme())) {
                ALogger.e(TAG, "vcCommitIfMapped refusing non-content URI: " + uri);
                return "ERROR: Only content:// URIs are supported for SAF commit";
            }
            File srcFile = new File(path);
            if (!srcFile.isFile()) {
                return "ERROR: Staged file does not exist: " + path;
            }
            // Open staged source before truncating destination URI so missing files cannot wipe to 0B.
            try (InputStream in = new FileInputStream(srcFile)) {
                OutputStream out = openSafOutputStream(uri);
                if (out == null) return "ERROR: Android document provider did not open an output stream";
                try (OutputStream target = out) {
                    byte[] buffer = new byte[64 * 1024];
                    int count;
                    long total = 0;
                    while ((count = in.read(buffer)) != -1) {
                        target.write(buffer, 0, count);
                        total += count;
                    }
                    target.flush();
                    ALogger.i(TAG, "Committed " + total + " bytes from " + path + " to " + uri);
                }
            }
            return "OK";
        } catch (Exception e) {
            ALogger.e(TAG, "Could not write a selected document", e);
            return "ERROR: Could not write the selected document: " + e.getMessage();
        }
    }

    private OutputStream openSafOutputStream(Uri uri) throws java.io.FileNotFoundException {
        ContentResolver resolver = getContentResolver();
        // Try truncating modes first ("t" = truncate, not text) so overwriting with a smaller
        // file does not leave stale trailing bytes from the previous contents.
        String[] modes = new String[] {"wt", "rwt", "w"};
        for (int i = 0; i < modes.length; i++) {
            String mode = modes[i];
            boolean isLast = (i == modes.length - 1);
            try {
                android.content.res.AssetFileDescriptor afd = resolver.openAssetFileDescriptor(uri, mode);
                if (afd != null) {
                    java.io.FileOutputStream fos = afd.createOutputStream();
                    if (!mode.contains("t")) {
                        try {
                            fos.getChannel().truncate(0);
                        } catch (Exception ignored) { }
                    }
                    final java.io.FileDescriptor fd = fos.getFD();
                    return new java.io.FilterOutputStream(fos) {
                        @Override
                        public void write(byte[] b, int off, int len) throws java.io.IOException {
                            out.write(b, off, len);
                        }
                        @Override
                        public void close() throws java.io.IOException {
                            try {
                                out.flush();
                            } finally {
                                try {
                                    fd.sync();
                                } catch (Exception ignored) { }
                                try {
                                    out.close();
                                } finally {
                                    try { afd.close(); } catch (Exception ignored) { }
                                }
                            }
                        }
                    };
                }
            } catch (IllegalArgumentException | UnsupportedOperationException | SecurityException | java.io.IOException e) {
                if (isLast) {
                    OutputStream direct = resolver.openOutputStream(uri, mode);
                    if (direct != null) return direct;
                    if (e instanceof java.io.FileNotFoundException) {
                        throw (java.io.FileNotFoundException) e;
                    }
                    java.io.FileNotFoundException wrapped = new java.io.FileNotFoundException(e.getMessage());
                    wrapped.initCause(e);
                    throw wrapped;
                }
            }
        }
        return null;
    }

    private static String stagedStem(String path) {
        File file = new File(path);
        String name = file.getName();
        int dot = name.lastIndexOf('.');
        String stem = dot > 0 ? name.substring(0, dot) : name;
        File parent = file.getParentFile();
        return parent == null ? stem : new File(parent, stem).getAbsolutePath();
    }

    /**
     * The SAF document a write to an unmapped staged {@code path} belongs to, or {@code null}.
     * Only a document the Save picker created in the same folder qualifies (a Save target, see
     * {@link #rememberUri(File, Uri, boolean)}): first one whose whole name the write extends
     * ("Book" written as "Book.xlsx"), else the one Save target sharing its stem when the app replaced the
     * extension (several such targets leave it unresolved). Nothing is resolved while a document that
     * was opened shares the name in that folder: an opened document is only ever written back
     * from its own exact path, and a file of another type beside it (PhotoCraft's RAW Develop
     * writes {@code photo.xmp} beside an opened {@code photo.CR2}) is pushed neither into it nor
     * into an older save of the same name. A skipped write is logged.
     */
    private String uriForSibling(String path) {
        File target = new File(path);
        File targetParent = target.getParentFile();
        String targetName = target.getName();
        String stem = stagedStem(path);
        String extended = null;
        int extendedLength = -1;
        String replaced = null;
        int replacedCount = 0;
        String opened = null;
        try {
            Map<String, ?> all = getSharedPreferences(PREFS, MODE_PRIVATE).getAll();
            for (Map.Entry<String, ?> entry : all.entrySet()) {
                if (!entry.getKey().startsWith("uri:") || !(entry.getValue() instanceof String uriText)) continue;
                String staged = entry.getKey().substring("uri:".length());
                File stagedFile = new File(staged);
                File stagedParent = stagedFile.getParentFile();
                if (targetParent == null ? stagedParent != null : !targetParent.equals(stagedParent)) continue;
                boolean extendsName = targetName.startsWith(stagedFile.getName() + ".");
                if (!extendsName && !stagedStem(staged).equals(stem)) continue;
                if (!all.containsKey(SAVE_TARGET_MARKER + staged)) {
                    opened = staged;
                } else if (extendsName) {
                    if (stagedFile.getName().length() > extendedLength) {
                        extended = uriText;
                        extendedLength = stagedFile.getName().length();
                    }
                } else {
                    replaced = uriText;
                    replacedCount++;
                }
            }
        } catch (Exception e) {
            ALogger.w(TAG, "Could not look up a staged document", e);
        }
        if (extended != null && opened == null) return extended;
        if (opened != null) {
            ALogger.w(TAG, "Not writing " + path + " into a document: " + opened + " beside it was opened, not saved there");
            return null;
        }
        if (replacedCount == 1) return replaced;
        if (replacedCount > 1) ALogger.w(TAG, "Not writing " + path + " into a document: several saved documents share its name");
        return null;
    }

    private static String keepSuggestedExtension(String name, String suggested) {
        if (name == null || suggested == null) return name;
        int dot = name.lastIndexOf('.');
        int slash = Math.max(name.lastIndexOf('/'), name.lastIndexOf('\\'));
        if (dot > slash + 1 && dot < name.length() - 1) return name;
        int suggestedDot = suggested.lastIndexOf('.');
        if (suggestedDot <= 0 || suggestedDot >= suggested.length() - 1) return name;
        return name + suggested.substring(suggestedDot);
    }

    /**
     * Move a duplicate-file counter added by the Android picker after the extension (e.g.
     * {@code drawing.png (1)}) ahead of the extension ({@code drawing (1).png}) so the app keeps
     * the real extension and writes to the same staged path that maps back to the SAF document.
     */
    private static String extensionLast(String name) {
        if (name == null) return name;
        int close = name.lastIndexOf(')');
        if (close != name.length() - 1) return name;
        int open = name.lastIndexOf('(', close);
        if (open <= 0) return name;
        String counter = name.substring(open);
        String head = name.substring(0, open).trim();
        int dot = head.lastIndexOf('.');
        if (dot <= 0) return name;
        return head.substring(0, dot) + " " + counter + head.substring(dot);
    }

    /**
     * Rename the SAF document when {@link #extensionLast(String)} moved its duplicate counter,
     * falling back to the original URI if the provider refuses renaming or revokes the write grant.
     */
    private Uri renameDocument(Uri uri, String name) {
        try {
            String current = displayName(uri);
            if (current == null || current.equals(name)) return uri;
            Uri renamed = DocumentsContract.renameDocument(getContentResolver(), uri, name);
            if (renamed == null) return uri;
            try (ParcelFileDescriptor pfd = getContentResolver().openFileDescriptor(renamed, "rw")) {
                return renamed;
            } catch (Exception e) {
                try {
                    DocumentsContract.renameDocument(getContentResolver(), renamed, current);
                } catch (Exception ignored) { }
                return uri;
            }
        } catch (Exception e) {
            return uri;
        }
    }

    /**
     * The working copy of a document the user chose through SAF. It lives under {@link #appStorageDir()}
     * so a file manager or a computer finds the file the app is editing, and inside a plain
     * {@code media} directory named after the document rather than a random per-open directory, so the
     * same document always lands on the same path.
     *
     * <p>A document that is opened again reuses its staged file; a different document whose name is
     * already taken gets a {@code " (2)"}-style suffix, because the staged path is the key that maps
     * back to the picked document and two documents sharing one path would overwrite each other.
     * A name whose staged copy has since been deleted (the app prunes working copies the recent list
     * let go of) is free again: the stale {@code uri:} mapping is harmless.
     */
    private File newStageFile(String name, Uri uri) throws Exception {
        File dir = new File(appStorageDir(), "media");
        if (!dir.mkdirs() && !dir.isDirectory()) {
            throw new Exception("Could not create the media directory");
        }
        String safe = safeName(name == null ? "imported-file" : name);
        String stem = safe, extension = "";
        int dot = safe.lastIndexOf('.');
        if (dot > 0) {
            stem = safe.substring(0, dot);
            extension = safe.substring(dot);
        }
        SharedPreferences prefs = getSharedPreferences(PREFS, MODE_PRIVATE);
        String owner = uri == null ? null : uri.toString();
        for (int attempt = 1; attempt <= 10000; attempt++) {
            String candidate = attempt == 1 ? safe : stem + " (" + attempt + ")" + extension;
            File file = new File(dir, candidate);
            String mapped = prefs.getString("uri:" + file.getAbsolutePath(), null);
            if (mapped == null || mapped.equals(owner) || !file.exists()) {
                return file;
            }
        }
        throw new Exception("Could not find a free name for the selected document in " + dir);
    }

    private static String safeName(String name) {
        String clean = name.replace('\\', '/');
        int slash = clean.lastIndexOf('/');
        if (slash >= 0) {
            clean = clean.substring(slash + 1);
        }
        clean = clean.replaceAll("[^A-Za-z0-9._() -]", "_").trim();
        if (clean.isEmpty() || clean.equals(".") || clean.equals("..")) {
            return "untitled";
        }
        return clean;
    }

    private String displayName(Uri uri) {
        try (Cursor cursor = getContentResolver().query(uri, null, null, null, null)) {
            if (cursor != null && cursor.moveToFirst()) {
                int index = cursor.getColumnIndex(OpenableColumns.DISPLAY_NAME);
                if (index >= 0) {
                    String value = cursor.getString(index);
                    if (value != null && !value.trim().isEmpty()) {
                        return safeName(value);
                    }
                }
            }
        } catch (Exception ignored) {
        }
        String segment = uri.getLastPathSegment();
        return segment == null ? "imported-file" : safeName(segment);
    }

    private void persistPermission(Uri uri, Intent data) {
        try {
            int flags = data.getFlags()
                    & (Intent.FLAG_GRANT_READ_URI_PERMISSION | Intent.FLAG_GRANT_WRITE_URI_PERMISSION);
            if (flags != 0) {
                getContentResolver().takePersistableUriPermission(uri, flags);
            }
        } catch (Exception e) {
            ALogger.i(TAG, "Provider did not offer a persistable grant for " + uri, e);
        }
    }

    /** Remember the document a staged copy was opened from (see {@link #rememberUri(File, Uri, boolean)}). */
    private void rememberUri(File path, Uri uri) {
        rememberUri(path, uri, false);
    }

    /**
     * Map a staged path to its SAF document. {@code saveTarget} marks the document the Save picker
     * created, the only kind {@link #uriForSibling} may resolve a sibling write to; mapping a path
     * as opened clears the mark it may have kept from an earlier save.
     */
    private void rememberUri(File path, Uri uri, boolean saveTarget) {
        if (uri == null || !"content".equalsIgnoreCase(uri.getScheme())) {
            ALogger.w(TAG, "Refusing to remember non-content URI for path: " + path + ", uri: " + uri);
            return;
        }
        SharedPreferences.Editor edit = getSharedPreferences(PREFS, MODE_PRIVATE).edit().putString("uri:" + path.getAbsolutePath(), uri.toString());
        if (saveTarget) edit.putBoolean(SAVE_TARGET_MARKER + path.getAbsolutePath(), true);
        else edit.remove(SAVE_TARGET_MARKER + path.getAbsolutePath());
        edit.commit();
    }

    private void copyUriToFile(Uri uri, File destination) throws Exception {
        long copied = 0;
        if ("file".equalsIgnoreCase(uri.getScheme())) {
            String path = uri.getPath();
            if (path == null) throw new Exception("Android gave a file URI without a path: " + uri);
            try (InputStream in = new FileInputStream(path);
                 FileOutputStream out = new FileOutputStream(destination)) {
                copied = copyStreamBytes(in, out);
            }
        } else {
            // Some providers report no (or a stale) size on their descriptor — cloud storage,
            // browser download providers, web converters — so trust the bytes: read the
            // descriptor to end-of-file instead of the size the provider reports (#294).
            try (android.os.ParcelFileDescriptor pfd = getContentResolver().openFileDescriptor(uri, "r")) {
                if (pfd != null) {
                    try (FileInputStream in = new FileInputStream(pfd.getFileDescriptor());
                         FileOutputStream out = new FileOutputStream(destination)) {
                        copied = copyStreamBytes(in, out);
                    }
                }
            } catch (Exception ignored) { }
            if (copied == 0) {
                InputStream input = getContentResolver().openInputStream(uri);
                if (input == null) throw new Exception("Android document provider did not open the selected file");
                try (InputStream in = input; FileOutputStream out = new FileOutputStream(destination)) {
                    copied = copyStreamBytes(in, out);
                }
            }
        }
        if (copied <= 0) {
            // Never hand the app a zero-byte "document" the user picked (#294).
            destination.delete();
            throw new Exception("Android document provider returned 0 bytes for " + uri);
        }
    }

    /** Copies every byte of {@code in} to {@code out} and returns the count written. */
    private static long copyStreamBytes(InputStream in, FileOutputStream out) throws Exception {
        byte[] buffer = new byte[256 * 1024];
        long total = 0;
        int count;
        while ((count = in.read(buffer)) != -1) {
            if (count == 0) continue;
            out.write(buffer, 0, count);
            total += count;
        }
        out.flush();
        return total;
    }

    /**
     * Collect the file(s) an {@code ACTION_VIEW} / {@code ACTION_SEND} intent carries: the data URI
     * (opening a registered type), the intent's {@link ClipData} (modern shares) and the legacy
     * {@code EXTRA_STREAM} extra, de-duplicated. Anything else (in particular the launcher's MAIN
     * intent) is ignored so normal launches are untouched.
     */
    private static List<Uri> collectIncomingUris(Intent intent) {
        LinkedHashSet<Uri> uris = new LinkedHashSet<>();
        String action = intent.getAction();
        if (Intent.ACTION_VIEW.equals(action)) {
            if (intent.getData() != null) uris.add(intent.getData());
        } else if (Intent.ACTION_SEND.equals(action)) {
            Uri stream = intent.getParcelableExtra(Intent.EXTRA_STREAM);
            if (stream != null) uris.add(stream);
        } else if (Intent.ACTION_SEND_MULTIPLE.equals(action)) {
            ArrayList<Uri> streams = intent.getParcelableArrayListExtra(Intent.EXTRA_STREAM);
            if (streams != null) uris.addAll(streams);
        } else {
            return new ArrayList<>();
        }
        ClipData clip = intent.getClipData();
        if (clip != null) {
            for (int i = 0; i < clip.getItemCount(); i++) {
                Uri uri = clip.getItemAt(i).getUri();
                if (uri != null) uris.add(uri);
            }
        }
        List<Uri> validUris = new ArrayList<>();
        for (Uri uri : uris) {
            if (uri != null && ("content".equalsIgnoreCase(uri.getScheme()) || "file".equalsIgnoreCase(uri.getScheme()))) {
                validUris.add(uri);
            } else if (uri != null) {
                ALogger.w(TAG, "Rejected non-content incoming URI: " + uri);
            }
        }
        return validUris;
    }

    /**
     * Copy every file the given intent carries into app-private staging and queue its path for the
     * Rust shell. Runs off the UI thread because the copy can be large; the shell polls
     * {@link #intentPoll()} until the path appears, so a slow copy never blocks startup.
     */
    private void handleIncomingFiles(Intent intent) {
        if (intent == null) {
            return;
        }
        List<Uri> uris = collectIncomingUris(intent);
        if (uris.isEmpty()) {
            return;
        }
        for (Uri uri : uris) {
            persistPermission(uri, intent);
        }
        io.execute(() -> {
            for (Uri uri : uris) {
                try {
                    File stage = newStageFile(displayName(uri), uri);
                    copyUriToFile(uri, stage);
                    rememberUri(stage, uri);
                    intentPaths.offer(stage.getAbsolutePath());
                } catch (Exception e) {
                    ALogger.e(TAG, "Could not open the file the system handed the app: " + uri, e);
                }
            }
        });
    }

    private JSONObject base(long id, String kind, String status) throws Exception {
        JSONObject value = new JSONObject();
        value.put("id", id);
        value.put("kind", kind);
        value.put("status", status);
        return value;
    }

    private void enqueueCancel(long id, String kind) {
        try {
            results.offer(base(id, kind, "cancel").toString());
        } catch (Exception e) {
            ALogger.e(TAG, "Could not encode cancellation", e);
        }
    }

    private void enqueueError(long id, String kind, String message) {
        try {
            JSONObject value = base(id, kind, "error");
            value.put("message", message == null ? "Unknown Android file picker error" : message);
            results.offer(value.toString());
        } catch (Exception e) {
            ALogger.e(TAG, "Could not encode picker error", e);
        }
    }

    private void enqueuePaths(long id, String kind, String[] paths) {
        try {
            JSONArray array = new JSONArray();
            for (String path : paths) {
                array.put(path);
            }
            enqueuePathsArray(id, kind, array);
        } catch (Exception e) {
            if (id >= 0) {
                enqueueError(id, kind, e.toString());
            } else {
                ALogger.e(TAG, "Could not encode picker paths", e);
            }
        }
    }

    private void enqueuePathsArray(long id, String kind, JSONArray paths) {
        try {
            JSONObject value = base(id, kind, "ok");
            value.put("paths", paths);
            results.offer(value.toString());
        } catch (Exception e) {
            ALogger.e(TAG, "Could not encode picker paths", e);
        }
    }

    private static String mimeFor(String fileName) {
        String lower = fileName.toLowerCase(Locale.ROOT);
        if (lower.endsWith(".svg") || lower.endsWith(".svgz")) return "image/svg+xml";
        if (lower.endsWith(".pdf")) return "application/pdf";
        if (lower.endsWith(".png")) return "image/png";
        if (lower.endsWith(".jpg") || lower.endsWith(".jpeg")) return "image/jpeg";
        if (lower.endsWith(".webp")) return "image/webp";
        if (lower.endsWith(".gif")) return "image/gif";
        if (lower.endsWith(".tif") || lower.endsWith(".tiff")) return "image/tiff";
        if (lower.endsWith(".bmp")) return "image/bmp";
        if (lower.endsWith(".tga")) return "image/x-tga";
        if (lower.endsWith(".psd")) return "image/vnd.adobe.photoshop";
        if (lower.endsWith(".eps") || lower.endsWith(".ai") || lower.endsWith(".ait")) return "application/postscript";
        if (lower.endsWith(".dxf")) return "application/dxf";
        if (lower.endsWith(".txt")) return "text/plain";
        return "application/octet-stream";
    }

    public void setSurfacePointerIcon(final int pointerIconType) {
        if (android.os.Build.VERSION.SDK_INT < android.os.Build.VERSION_CODES.N) return;
        runOnUiThread(() -> {
            try {
                android.view.Window window = getWindow();
                if (window == null) return;
                android.view.View decor = window.getDecorView();
                if (decor == null) return;
                android.view.PointerIcon icon =
                        android.view.PointerIcon.getSystemIcon(this, pointerIconType);
                applyPointerIconRecursive(decor, icon);
            } catch (Throwable error) {
                ALogger.w(TAG, "Could not set surface pointer icon", error);
            }
        });
    }

    private static void applyPointerIconRecursive(android.view.View root, android.view.PointerIcon icon) {
        if (root == null || android.os.Build.VERSION.SDK_INT < android.os.Build.VERSION_CODES.N) {
            return;
        }
        root.setPointerIcon(icon);
        if (root instanceof android.view.ViewGroup) {
            android.view.ViewGroup group = (android.view.ViewGroup) root;
            for (int i = 0; i < group.getChildCount(); i++) {
                applyPointerIconRecursive(group.getChildAt(i), icon);
            }
        }
    }


    // ---- Font import (File > Add Font File… / Add Font Folder…) ------------------------------

    private void handleFontResult(int requestCode, int resultCode, Intent data) {
        Long boxedId = requestIds.remove(requestCode);
        if (boxedId == null) return;
        final long id = boxedId;
        if (resultCode != RESULT_OK || data == null) {
            fontEvent(id, "cancel", "Font import cancelled", null);
            return;
        }
        final File cache = new File(appStorageDir(), "custom-fonts");
        Thread worker = new Thread(() -> {
            JSONArray paths = new JSONArray();
            long[] copied = {0};
            boolean[] limit = {false};
            try {
                if (!cache.isDirectory() && !cache.mkdirs()) {
                    throw new Exception("Could not create the imported fonts folder");
                }
                if (requestCode == REQ_FONT_FOLDER) {
                    Uri tree = data.getData();
                    if (tree == null) throw new Exception("No font folder was chosen");
                    fontScanTree(tree, cache, paths, copied, limit);
                } else {
                    ClipData clip = data.getClipData();
                    if (clip != null) {
                        for (int i = 0; i < clip.getItemCount() && paths.length() < FONT_MAX_FILES; ++i) {
                            Uri uri = clip.getItemAt(i).getUri();
                            if (uri != null) fontCopyOne(uri, cache, paths, copied, limit);
                        }
                    } else if (data.getData() != null) {
                        fontCopyOne(data.getData(), cache, paths, copied, limit);
                    }
                }
                fontEvent(id, "ok", "Imported " + paths.length() + " font file(s)", paths);
            } catch (Exception e) {
                ALogger.w(TAG, "Font import failed", e);
                fontEvent(id, "error", e.toString(), paths);
            }
        }, "artcraft-font-import");
        worker.start();
    }

    private void fontScanTree(Uri tree, File cache, JSONArray paths, long[] copied, boolean[] limit) throws Exception {
        ContentResolver resolver = getContentResolver();
        ArrayDeque<String> pending = new ArrayDeque<>();
        pending.add(DocumentsContract.getTreeDocumentId(tree));
        int visited = 0;
        while (!pending.isEmpty() && visited < FONT_MAX_FOLDERS && paths.length() < FONT_MAX_FILES && copied[0] < FONT_MAX_BYTES) {
            String parentId = pending.removeFirst();
            visited++;
            Uri children = DocumentsContract.buildChildDocumentsUriUsingTree(tree, parentId);
            String[] cols = {
                DocumentsContract.Document.COLUMN_DOCUMENT_ID,
                DocumentsContract.Document.COLUMN_MIME_TYPE,
                DocumentsContract.Document.COLUMN_SIZE,
            };
            try (Cursor cursor = resolver.query(children, cols, null, null, null)) {
                if (cursor == null) continue;
                while (cursor.moveToNext()) {
                    String childId = cursor.getString(0);
                    String mime = cursor.getString(1);
                    if (DocumentsContract.Document.MIME_TYPE_DIR.equals(mime)) {
                        if (visited + pending.size() < FONT_MAX_FOLDERS) pending.addLast(childId);
                        else limit[0] = true;
                        continue;
                    }
                    if (paths.length() >= FONT_MAX_FILES) { limit[0] = true; break; }
                    Uri file = DocumentsContract.buildDocumentUriUsingTree(tree, childId);
                    fontCopyOne(file, cache, paths, copied, limit);
                }
            }
        }
        if (!pending.isEmpty() || visited >= FONT_MAX_FOLDERS || paths.length() >= FONT_MAX_FILES) limit[0] = true;
    }

    private void fontCopyOne(Uri uri, File cache, JSONArray paths, long[] copied, boolean[] limit) {
        String name = displayName(uri);
        if (name == null) return;
        String lower = name.toLowerCase(Locale.ROOT);
        String extension = lower.endsWith(".ttf") ? ".ttf"
            : lower.endsWith(".otf") ? ".otf"
            : lower.endsWith(".ttc") ? ".ttc"
            : lower.endsWith(".otc") ? ".otc" : null;
        if (extension == null) return;
        File target = new File(cache, "font-" + java.util.UUID.nameUUIDFromBytes(uri.toString().getBytes(java.nio.charset.StandardCharsets.UTF_8)) + extension);
        File staging = new File(cache, target.getName() + ".tmp");
        long total = 0;
        try (InputStream input = getContentResolver().openInputStream(uri)) {
            if (input == null) return;
            try (FileOutputStream output = new FileOutputStream(staging)) {
                byte[] buffer = new byte[64 * 1024];
                int count;
                while ((count = input.read(buffer)) != -1) {
                    if (count == 0) continue;
                    total += count;
                    if (total > FONT_MAX_ONE || total > FONT_MAX_BYTES - copied[0]) {
                        limit[0] = true;
                        throw new Exception("Font import limit exceeded");
                    }
                    output.write(buffer, 0, count);
                }
            }
            if (total < 4) { staging.delete(); return; }
            if (target.exists() && !target.delete()) throw new Exception("Old font cache file cannot be replaced");
            if (!staging.renameTo(target)) throw new Exception("Could not save the imported font");
            paths.put(target.getAbsolutePath());
            copied[0] += total;
        } catch (Exception e) {
            staging.delete();
            ALogger.w(TAG, "Skipping font " + name + ": " + e);
        }
    }

    private void fontEvent(long id, String status, String message, JSONArray paths) {
        try {
            JSONObject value = new JSONObject();
            value.put("id", id);
            value.put("kind", "font");
            value.put("status", status);
            value.put("message", message == null ? "" : message);
            value.put("paths", paths == null ? new JSONArray() : paths);
            fontResults.offer(value.toString());
        } catch (Exception e) {
            ALogger.w(TAG, "Could not send the font import result", e);
        }
    }
}
