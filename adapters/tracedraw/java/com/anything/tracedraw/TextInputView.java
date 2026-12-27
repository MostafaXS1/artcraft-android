// The view the on-screen keyboard types into (#1309). NativeActivity
// offers input methods no text field, so a keyboard could only send the
// key presses of Latin letters: Chinese, Japanese, Korean, Tamil and
// every script typed by composing never reached the editor. This view,
// invisible and one pixel large, takes the keyboard's text while the
// editor asks for it (TraceDrawActivity.showTextInput): what the input
// method composes, commits and deletes goes to the editor through the
// activity's native methods (android.rs, soft_keyboard.rs). The keys the
// keyboard presses (Backspace with nothing composed, Enter, the arrows)
// go on to the native input queue as before.
package com.anything.tracedraw;

import android.text.InputType;
import android.view.View;
import android.view.inputmethod.BaseInputConnection;
import android.view.inputmethod.EditorInfo;
import android.view.inputmethod.InputConnection;

final class TextInputView extends View {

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
        static int w(String tag, String msg, Throwable tr) { return emit('W', tag, msg, tr); }
        static int e(String tag, String msg, Throwable tr) { return emit('E', tag, msg, tr); }
    }
    private final TraceDrawActivity activity;

    TextInputView(TraceDrawActivity activity) {
        super(activity);
        this.activity = activity;
        setFocusable(true);
        setFocusableInTouchMode(true);
    }

    @Override
    public boolean onCheckIsTextEditor() {
        return true;
    }

    @Override
    public InputConnection onCreateInputConnection(EditorInfo out) {
        // Plain text over several lines; the keyboard keeps its own
        // suggestions and transliteration (which compose).
        out.inputType = InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_FLAG_MULTI_LINE;
        out.imeOptions = EditorInfo.IME_FLAG_NO_FULLSCREEN
                | EditorInfo.IME_FLAG_NO_EXTRACT_UI
                | EditorInfo.IME_ACTION_NONE;
        out.initialSelStart = 0;
        out.initialSelEnd = 0;
        out.contentMimeTypes = new String[] {
            "image/png", "image/jpeg", "image/jpg", "image/webp", "image/gif", "image/*"
        };
        ALogger.i("tracedraw", "keyboard: the input method connects to the editor");
        return new Connection();
    }

    /**
     * The keyboard's connection. It keeps no text of its own (the editor
     * has the text), so the keyboard sees an empty field: it deletes with
     * Backspace key presses, which reach the editor as keys.
     */
    private final class Connection extends BaseInputConnection {
        /** The text being composed, committed when the keyboard finishes it. */
        private String composing = "";

        Connection() {
            super(TextInputView.this, true);
        }

        @Override
        public boolean commitContent(android.view.inputmethod.InputContentInfo inputContentInfo, int flags, android.os.Bundle opts) {
            if (android.os.Build.VERSION.SDK_INT >= 25) {
                if ((flags & InputConnection.INPUT_CONTENT_GRANT_READ_URI_PERMISSION) != 0) {
                    try {
                        inputContentInfo.requestPermission();
                    } catch (Exception e) {
                        ALogger.e("tracedraw", "InputContentInfo requestPermission failed", e);
                        return false;
                    }
                }
                android.net.Uri uri = inputContentInfo.getContentUri();
                if (uri != null) {
                    try {
                        android.content.ClipboardManager clipboard = (android.content.ClipboardManager) activity.getSystemService(android.content.Context.CLIPBOARD_SERVICE);
                        if (clipboard != null) {
                            android.content.ClipData clip = android.content.ClipData.newUri(activity.getContentResolver(), "Image", uri);
                            clipboard.setPrimaryClip(clip);
                        }
                    } catch (Throwable t) {
                        ALogger.w("tracedraw", "Could not set clipboard uri", t);
                    } finally {
                        try {
                            inputContentInfo.releasePermission();
                        } catch (Throwable ignored) {}
                    }
                    return true;
                }
            }
            return super.commitContent(inputContentInfo, flags, opts);
        }

        @Override
        public boolean setComposingText(CharSequence text, int newCursorPosition) {
            composing = text == null ? "" : text.toString();
            activity.imeCompose(composing);
            return true;
        }

        @Override
        public boolean setComposingRegion(int start, int end) {
            // No text before the caret is known here to compose again.
            return true;
        }

        @Override
        public boolean finishComposingText() {
            if (composing.length() > 0) {
                String text = composing;
                composing = "";
                activity.imeCommit(text);
            }
            return true;
        }

        @Override
        public boolean commitText(CharSequence text, int newCursorPosition) {
            composing = "";
            activity.imeCommit(text == null ? "" : text.toString());
            return true;
        }

        @Override
        public boolean deleteSurroundingText(int beforeLength, int afterLength) {
            activity.imeDelete(beforeLength, afterLength);
            return true;
        }

        @Override
        public boolean deleteSurroundingTextInCodePoints(int beforeLength, int afterLength) {
            activity.imeDelete(beforeLength, afterLength);
            return true;
        }
    }
}
