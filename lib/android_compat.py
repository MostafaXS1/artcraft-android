#!/usr/bin/env python3
"""Stamp shared Android package-migration and keyboard-redraw hooks into an app's Java tree.

Every launcher carries the shared helper classes (com.anything.migration.LegacyPackageMigration,
com.anything.migration.LegacyConflictActivity and com.anything.android.KeyboardRedraw). The
transparent LegacyConflictActivity is declared as the launcher entry point in the generated
manifest, so it can show the old-package conflict dialog before the real app activity loads.
Custom adapters keep their own Activity snapshots, so the keyboard hooks are applied after the
adapter / generator has staged the Android project and after fullscreen_toggle.sh has wired the
fullscreen helpers.
"""

from pathlib import Path
import re
import shutil
import sys

ROOT = Path(__file__).resolve().parent.parent

MIGRATION_CALL = "        com.anything.migration.LegacyPackageMigration.migrate(this);"
WIRE = "com.anything.android.KeyboardRedraw"
MIGRATION_CLASS = "com.anything.migration.LegacyPackageMigration"


def _find_method_body(text: str, signature: str):
    """Return (start, body_start, end) of a method, matching braces safely enough for Java."""
    idx = text.find(signature)
    if idx < 0:
        return None
    brace = text.find("{", idx)
    if brace < 0:
        return None
    depth = 0
    i = brace
    in_str = False
    in_char = False
    in_line = False
    in_block = False
    escape = False
    while i < len(text):
        ch = text[i]
        nxt = text[i + 1] if i + 1 < len(text) else ""
        if in_line:
            if ch == "\n":
                in_line = False
        elif in_block:
            if ch == "*" and nxt == "/":
                in_block = False
                i += 1
        elif in_str:
            if escape:
                escape = False
            elif ch == "\\":
                escape = True
            elif ch == '"':
                in_str = False
        elif in_char:
            if escape:
                escape = False
            elif ch == "\\":
                escape = True
            elif ch == "'":
                in_char = False
        else:
            if ch == "/" and nxt == "/":
                in_line = True
                i += 1
            elif ch == "/" and nxt == "*":
                in_block = True
                i += 1
            elif ch == '"':
                in_str = True
            elif ch == "'":
                in_char = True
            elif ch == "{":
                depth += 1
            elif ch == "}":
                depth -= 1
                if depth == 0:
                    return brace + 1, i
        i += 1
    return None


def _insert_after_super(text: str, calls) -> str:
    if isinstance(calls, str):
        calls = [calls]
    missing = [call for call in calls if call.strip() not in text]
    if not missing:
        return text
    m = re.search(r"(?:protected|public)\s+void\s+onCreate\s*\(\s*(?:android\.os\.)?Bundle\b[^)]*\)\s*\{", text)
    if not m:
        return text
    super_m = re.search(r"(?m)^([ \t]*)super\.onCreate\([^;]*\);[^\n]*\n", text[m.end():])
    if not super_m:
        return text
    pos = m.end() + super_m.end()
    return text[:pos] + "".join(call + "\n" for call in missing) + text[pos:]


def _inject_caption_update(text: str) -> str:
    if f"{WIRE}.updateIme(" in text:
        return text
    bounds = _find_method_body(text, "void applyCaptionBarInsets(WindowInsets insets)")
    if not bounds:
        return text
    body_start, body_end = bounds
    body = text[body_start:body_end]
    # Insert after the content view guard (or after decor is declared) so every dispatch is seen.
    anchors = [
        "            View content = decor.findViewById(android.R.id.content);",
        "            View decor = window.getDecorView();",
    ]
    insert_at = None
    for anchor in anchors:
        idx = body.find(anchor)
        if idx >= 0:
            end_line = body.find("\n", idx)
            if end_line >= 0:
                insert_at = body_start + end_line + 1
                break
    if insert_at is None:
        return text
    line = (
        "            com.anything.android.KeyboardRedraw.updateIme(\n"
        "                    this, insets != null ? insets : decor.getRootWindowInsets());\n"
    )
    return text[:insert_at] + line + text[insert_at:]


def _inject_tracedraw_insets(text: str) -> str:
    if "private void readScreenInsets(View decor)" not in text:
        return text
    if f"{WIRE}.updateIme(" not in text:
        old = "        WindowInsets insets = decor.getRootWindowInsets();\n        if (insets == null) {\n            return;\n        }\n"
        new = (
            "        WindowInsets insets = decor.getRootWindowInsets();\n"
            "        com.anything.android.KeyboardRedraw.updateIme(this, insets);\n"
            "        if (insets == null) {\n"
            "            return;\n"
            "        }\n"
        )
        if old in text:
            text = text.replace(old, new, 1)
    marker = "        screenInsets = top + \" \" + bottom"
    if marker in text and f"{WIRE}.imeInset(this)" not in text:
        text = text.replace(
            marker,
            '        bottom = Math.max(bottom, com.anything.android.KeyboardRedraw.imeInset(this));\n' + marker,
            1,
        )
    return text


def _patch_safe_bottom(text: str) -> str:
    if f"{WIRE}.effectiveSafeBottom(this" in text or "safeInsetBottom" not in text:
        return text
    bounds = _find_method_body(text, "public int getSafeInsetBottom()")
    if not bounds:
        return text
    body_start, body_end = bounds
    replacement = "        return com.anything.android.KeyboardRedraw.effectiveSafeBottom(this, safeInsetBottom);"
    return text[:body_start] + replacement + text[body_end:]


def _ensure_keyboard_methods(text: str) -> str:
    methods = []
    if "public boolean isKeyboardRedrawEnabled()" not in text:
        methods.append(
            "    /** On-by-default toggle: redraw/layout for the soft keyboard when it opens. */\n"
            "    public boolean isKeyboardRedrawEnabled() {\n"
            "        return com.anything.android.KeyboardRedraw.isEnabled(this);\n"
            "    }"
        )
    if "public void setKeyboardRedrawEnabled(" not in text:
        methods.append(
            "    public void setKeyboardRedrawEnabled(final boolean enabled) {\n"
            "        com.anything.android.KeyboardRedraw.setEnabled(this, enabled);\n"
            "    }"
        )
    if "public int getImeInsetBottom()" not in text:
        methods.append(
            "    /** IME inset in physical pixels, gated by the keyboard-redraw setting. */\n"
            "    public int getImeInsetBottom() {\n"
            "        return com.anything.android.KeyboardRedraw.imeInset(this);\n"
            "    }"
        )
    if "public int imeInsetBottom()" not in text:
        methods.append(
            "    public int imeInsetBottom() {\n"
            "        return getImeInsetBottom();\n"
            "    }"
        )
    if not methods:
        return text
    close = text.rfind("\n}")
    if close < 0:
        return text
    block = "\n\n" + "\n\n".join(methods) + "\n"
    return text[:close] + block + text[close:]


def _install_helpers(java_root: Path) -> None:
    for rel, sub in (
        ("LegacyPackageMigration.java", "migration"),
        ("LegacyConflictActivity.java", "migration"),
        ("KeyboardRedraw.java", "android"),
    ):
        src = ROOT / "templates" / "android" / rel
        dst = java_root / "com" / "anything" / sub / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, dst)


def patch_android_dir(android_dir: Path, app: str) -> list[Path]:
    java_root = android_dir / "java"
    if not java_root.is_dir():
        return []
    _install_helpers(java_root)
    changed = []
    install_call = f"        {WIRE}.install(this{', true' if app == 'coiman-mobile' else ''});"
    for java_file in sorted(java_root.rglob("*Activity.java")):
        # The shared conflict trampoline and helper classes are not app activities.
        if java_file.name == "LegacyConflictActivity.java":
            continue
        text = java_file.read_text(encoding="utf-8")
        original = text
        text = _insert_after_super(text, [install_call])
        if app == "tracedraw":
            text = _inject_tracedraw_insets(text)
        else:
            text = _inject_caption_update(text)
        text = _patch_safe_bottom(text)
        text = _ensure_keyboard_methods(text)
        if text != original:
            java_file.write_text(text, encoding="utf-8")
            changed.append(java_file)
    return changed


def main(argv) -> int:
    if len(argv) != 3:
        raise SystemExit("usage: android_compat.py ANDROID_DIR APP")
    android_dir, app = Path(argv[1]), argv[2]
    changed = patch_android_dir(android_dir, app)
    print(f"  -> Android package-migration + keyboard-redraw hooks: {len(changed)} Activity file(s)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
