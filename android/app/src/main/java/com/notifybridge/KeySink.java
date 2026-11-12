package com.notifybridge;

import android.content.Context;
import android.text.InputType;
import android.view.KeyEvent;
import android.view.View;
import android.view.inputmethod.BaseInputConnection;
import android.view.inputmethod.EditorInfo;
import android.view.inputmethod.InputConnection;
import android.view.inputmethod.InputMethodManager;

/**
 * An invisible text field: whatever the phone's keyboard types goes straight
 * to the computer. Nothing is kept here, so Backspace always reaches the
 * computer too. Keyboards that build up a word before committing it (swipe,
 * suggestions) are followed by typing only what changed.
 */
final class KeySink extends View {

    private final RemoteControl rc;
    private String composing = "";

    KeySink(Context c, RemoteControl rc) {
        super(c);
        this.rc = rc;
        setFocusable(true);
        setFocusableInTouchMode(true);
    }

    void show() {
        requestFocus();
        InputMethodManager imm = getContext().getSystemService(InputMethodManager.class);
        if (imm != null) imm.showSoftInput(this, InputMethodManager.SHOW_IMPLICIT);
    }

    void hide() {
        InputMethodManager imm = getContext().getSystemService(InputMethodManager.class);
        if (imm != null) imm.hideSoftInputFromWindow(getWindowToken(), 0);
        composing = "";
    }

    @Override
    public boolean onCheckIsTextEditor() {
        return true;
    }

    @Override
    public InputConnection onCreateInputConnection(EditorInfo info) {
        info.inputType = InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_FLAG_NO_SUGGESTIONS
                | InputType.TYPE_TEXT_VARIATION_VISIBLE_PASSWORD;
        info.imeOptions = EditorInfo.IME_FLAG_NO_EXTRACT_UI | EditorInfo.IME_FLAG_NO_FULLSCREEN
                | EditorInfo.IME_ACTION_NONE;
        composing = "";
        return new BaseInputConnection(this, false) {
            @Override
            public boolean commitText(CharSequence text, int pos) {
                replaceComposing(text.toString());
                composing = "";
                return true;
            }

            @Override
            public boolean setComposingText(CharSequence text, int pos) {
                replaceComposing(text.toString());
                composing = text.toString();
                return true;
            }

            @Override
            public boolean finishComposingText() {
                composing = "";
                return true;
            }

            @Override
            public boolean deleteSurroundingText(int before, int after) {
                for (int i = 0; i < Math.min(before, 200); i++) rc.key("BackSpace");
                for (int i = 0; i < Math.min(after, 200); i++) rc.key("Delete");
                return true;
            }

            @Override
            public boolean performEditorAction(int action) {
                rc.key("Return");
                return true;
            }

            @Override
            public boolean sendKeyEvent(KeyEvent e) {
                if (e.getAction() == KeyEvent.ACTION_DOWN) onKey(e);
                return true;
            }
        };
    }

    @Override
    public boolean onKeyDown(int code, KeyEvent e) {
        return onKey(e) || super.onKeyDown(code, e);
    }

    /** Hardware or soft-keyboard key events. */
    private boolean onKey(KeyEvent e) {
        String name;
        switch (e.getKeyCode()) {
            case KeyEvent.KEYCODE_DEL: name = "BackSpace"; break;
            case KeyEvent.KEYCODE_FORWARD_DEL: name = "Delete"; break;
            case KeyEvent.KEYCODE_ENTER:
            case KeyEvent.KEYCODE_NUMPAD_ENTER: name = "Return"; break;
            case KeyEvent.KEYCODE_TAB: name = "Tab"; break;
            case KeyEvent.KEYCODE_ESCAPE: name = "Escape"; break;
            case KeyEvent.KEYCODE_DPAD_LEFT: name = "Left"; break;
            case KeyEvent.KEYCODE_DPAD_RIGHT: name = "Right"; break;
            case KeyEvent.KEYCODE_DPAD_UP: name = "Up"; break;
            case KeyEvent.KEYCODE_DPAD_DOWN: name = "Down"; break;
            case KeyEvent.KEYCODE_MOVE_HOME: name = "Home"; break;
            case KeyEvent.KEYCODE_MOVE_END: name = "End"; break;
            default:
                int ch = e.getUnicodeChar();
                if (ch == 0) return false;
                rc.text(new String(Character.toChars(ch)));
                return true;
        }
        rc.key(name);
        return true;
    }

    /** The keyboard changed the word it's building: erase the part that differs, type the rest. */
    private void replaceComposing(String now) {
        int same = 0;
        int max = Math.min(composing.length(), now.length());
        while (same < max && composing.charAt(same) == now.charAt(same)) same++;
        for (int i = same; i < composing.length(); i++) rc.key("BackSpace");
        if (same < now.length()) rc.text(now.substring(same));
    }
}
