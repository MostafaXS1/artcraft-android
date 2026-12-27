#!/usr/bin/env bash
set -Eeuo pipefail
APP="${1:-fieldcraft}"
TITLE="${2:-FieldCraft}"
SRC="${3:-source/fieldcraft}"
ROOT="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../.." && pwd)"
SRC_ABS="$ROOT/$SRC"
ADAPTER="$ROOT/adapters/fieldcraft"
DEST="$SRC_ABS/apps/$APP-android"

# FieldCraft uses SolidCraft's UI kit and vendored egui stack (egui 0.37 with FrameCompositor)
if [[ -f "$ADAPTER/vendor/egui.tar.gz" ]]; then
    echo "Extracting vendored egui stack into FieldCraft..."
    rm -rf "$SRC_ABS/vendor/egui"
    mkdir -p "$SRC_ABS/vendor/egui"
    tar -xzf "$ADAPTER/vendor/egui.tar.gz" -C "$SRC_ABS/vendor/egui"
elif [[ -d "$ROOT/source/solidcraft/vendor/egui" ]]; then
    echo "Copying SolidCraft vendored egui stack into FieldCraft..."
    rm -rf "$SRC_ABS/vendor/egui"
    cp -a "$ROOT/source/solidcraft/vendor/egui" "$SRC_ABS/vendor/egui"
fi

# Inject Android activity, IME bridge, and dependencies into vendored egui-winit
cat > "$SRC_ABS/vendor/egui/crates/egui-winit/src/android_activity.rs" <<'EOF'
//! Shared Android JNI plumbing for the `egui-winit` Android integrations.

#![cfg(target_os = "android")]

static ACTIVITY: std::sync::OnceLock<usize> = std::sync::OnceLock::new();
static VM: std::sync::OnceLock<usize> = std::sync::OnceLock::new();

pub fn set_activity(activity_as_ptr: *mut std::ffi::c_void) {
    let _ = ACTIVITY.set(activity_as_ptr as usize);
}

pub fn set_vm(vm_as_ptr: *mut std::ffi::c_void) {
    let _ = VM.set(vm_as_ptr as usize);
}

pub fn activity_raw() -> Option<jni::sys::jobject> {
    ACTIVITY.get().copied().map(|ptr| ptr as jni::sys::jobject)
}

pub fn vm_raw() -> Option<*mut jni::sys::JavaVM> {
    VM.get().copied().map(|ptr| ptr as *mut jni::sys::JavaVM)
}
EOF

cat > "$SRC_ABS/vendor/egui/crates/egui-winit/src/ime.rs" <<'EOF'
//! High-performance native Android IME text bridge.

#[cfg(target_os = "android")]
pub mod android {
    use jni::{jni_sig, jni_str, objects::{JObject, JString}, JavaVM};

    #[expect(unsafe_code)]
    pub fn poll_all_ime_events() -> Vec<String> {
        let activity_raw = crate::android_activity::activity_raw();
        let vm_ptr: Option<*mut jni::sys::JavaVM> = crate::android_activity::vm_raw().or_else(|| {
            let ctx = ndk_context::android_context();
            let p: *mut jni::sys::JavaVM = ctx.vm().cast();
            if p.is_null() {
                None
            } else {
                Some(p)
            }
        });
        let Some(vm_ptr) = vm_ptr else {
            return Vec::new();
        };
        let Some(activity_raw) = activity_raw else {
            return Vec::new();
        };
        if activity_raw.is_null() {
            return Vec::new();
        }
        let vm = unsafe { JavaVM::from_raw(vm_ptr) };
        let res = vm.attach_current_thread(|env| -> jni::errors::Result<Vec<String>> {
            let activity = unsafe { env.as_cast_raw::<JObject<'_>>(&activity_raw)? };
            let mut list = Vec::new();
            while let Ok(val) = env.call_method(
                &*activity,
                jni_str!("pollIme"),
                jni_sig!("()Ljava/lang/String;"),
                &[],
            ) {
                let obj = val.l()?;
                if obj.is_null() {
                    break;
                }
                let jstr = JString::cast_local(env, obj)?;
                list.push(jstr.try_to_string(env)?);
            }
            Ok(list)
        });
        res.unwrap_or_default()
    }
}
EOF

python3 - "$SRC_ABS" <<'PY'
import sys
from pathlib import Path
src = Path(sys.argv[1])

# Patch vendor/egui/crates/egui-winit/Cargo.toml
egui_winit_toml = src / "vendor/egui/crates/egui-winit/Cargo.toml"
if egui_winit_toml.is_file():
    txt = egui_winit_toml.read_text()
    if "target.'cfg(target_os = \"android\")'.dependencies" not in txt:
        txt = txt.rstrip() + "\n\n[target.'cfg(target_os = \"android\")'.dependencies]\njni = { version = \"0.22\", default-features = false }\nndk-context = { version = \"0.1\", default-features = false }\n"
        egui_winit_toml.write_text(txt)

# Patch vendor/egui/crates/egui-winit/src/lib.rs
lib_rs = src / "vendor/egui/crates/egui-winit/src/lib.rs"
if lib_rs.is_file():
    txt = lib_rs.read_text()
    if "pub mod android_activity;" not in txt:
        target = "mod window_settings;\n"
        replacement = target + "#[cfg(target_os = \"android\")]\npub mod android_activity;\n#[cfg(target_os = \"android\")]\npub mod ime;\n"
        if target in txt:
            txt = txt.replace(target, replacement, 1)

    ime_poll = """        #[cfg(target_os = "android")]
        {
            // Frames are driven by the wake-based IME bridge (ArtCraftIme.wake()
            // in the Activity, synthetic-key fallback when the native wake is
            // unavailable): each queued commit wakes the loop and this drain
            // runs on that frame. Do not add a repaint-after poll here — it
            // forced a continuous 60 fps loop for as long as IME was allowed.
            for ev in crate::ime::android::poll_all_ime_events() {
                if ev == "\\x08" {
                    self.egui_input.events.push(egui::Event::Key {
                        key: egui::Key::Backspace,
                        physical_key: Some(egui::Key::Backspace),
                        pressed: true,
                        repeat: false,
                        modifiers: self.modifiers,
                    });
                    self.egui_input.events.push(egui::Event::Key {
                        key: egui::Key::Backspace,
                        physical_key: Some(egui::Key::Backspace),
                        pressed: false,
                        repeat: false,
                        modifiers: self.modifiers,
                    });
                } else if ev == "\\n" {
                    self.egui_input.events.push(egui::Event::Key {
                        key: egui::Key::Enter,
                        physical_key: Some(egui::Key::Enter),
                        pressed: true,
                        repeat: false,
                        modifiers: self.modifiers,
                    });
                    self.egui_input.events.push(egui::Event::Key {
                        key: egui::Key::Enter,
                        physical_key: Some(egui::Key::Enter),
                        pressed: false,
                        repeat: false,
                        modifiers: self.modifiers,
                    });
                    self.egui_input.events.push(egui::Event::Text("\\n".to_string()));
                } else {
                    self.egui_input.events.push(egui::Event::Text(ev));
                }
            }
        }
"""
    time_stmt = "self.egui_input.time = Some(self.start_time.elapsed().as_secs_f64());\n"
    if ime_poll.strip() not in txt and time_stmt in txt:
        txt = txt.replace(time_stmt, time_stmt + "\n" + ime_poll, 1)

    txt = txt.replace("if !is_toggling_ime && ime.should_interrupt_composition {", "if !cfg!(target_os = \"android\") && !is_toggling_ime && ime.should_interrupt_composition {")

    # SolidCraft's egui-winit calls its forked winit's WindowAttributes::with_owned_by for
    # child viewports; the builder's shared winit fork has no such method. Android uses one
    # native window, so ignore the owner instead of failing to compile.
    owned = """    let window_attributes = match owner {
        Some(owner) => window_attributes.with_owned_by(Arc::clone(owner)),
        None => window_attributes,
    };"""
    if owned in txt:
        txt = txt.replace(owned, "    let _ = owner; // Builder winit has no owned_by (single Android window).\n", 1)

    lib_rs.write_text(txt)

# Patch vendor/egui/crates/egui-wgpu/src/winit.rs
wgpu_winit = src / "vendor/egui/crates/egui-wgpu/src/winit.rs"
if not wgpu_winit.is_file():
    wgpu_winit = src / "vendor/egui-wgpu/src/winit.rs"
if wgpu_winit.is_file():
    txt = wgpu_winit.read_text()
    if 'cfg!(target_os = "android")' not in txt:
        target = "let Some(old_state) = self.surfaces.remove(&viewport_id) else {\n            return Ok(());\n        };\n"
        replacement = target + """
        if cfg!(target_os = "android") {
            log::info!("egui-wgpu: dropping the lost surface of {viewport_id:?} (Android)");
            return Ok(());
        }
"""
        if target in txt:
            txt = txt.replace(target, replacement, 1)
            wgpu_winit.write_text(txt)
    else:
        # Clean up any earlier buggy patch that unpacked requested/retry before checking Android
        buggy = """        let (requested, resizing, mut retry) = (old_state.requested, old_state.resizing, old_state.retry);

        if cfg!(target_os = "android") {
            log::info!("egui-wgpu: dropping the lost surface of {viewport_id:?} (Android)");
            return Ok(());
        }

        self.instance.poll_all(true);

        drop(old_state);"""
        clean = """        if cfg!(target_os = "android") {
            log::info!("egui-wgpu: dropping the lost surface of {viewport_id:?} (Android)");
            return Ok(());
        }"""
        if buggy in txt:
            txt = txt.replace(buggy, clean)
        if "let mut retry = old_state.retry" not in txt and "retry.recreated();" in txt:
            txt = txt.replace("retry.recreated();", "let mut retry = old_state.retry;\n        retry.recreated();", 1)
        if "requested.0" in txt:
            txt = txt.replace("requested.0,\n            requested.1,\n            resizing,\n            retry,", "old_state.requested.0,\n            old_state.requested.1,\n            old_state.resizing,\n            retry,")
        wgpu_winit.write_text(txt)
PY

python3 "$ROOT/lib/patch_egui_winit_safe_area.py" "$SRC_ABS/vendor/egui/crates/egui-winit" "$ROOT"

# async-hid has no Android backend: its generated backend enums are empty there and the
# crate does not compile. Vendor it with a stub backend for unsupported platforms
# (enumeration finds no devices, so the 3D-mouse feature stays silently absent).
rm -rf "$SRC_ABS/vendor/async-hid"
cp -a "$ROOT/vendor/async-hid" "$SRC_ABS/vendor/async-hid"

python3 - "$SRC_ABS/Cargo.toml" <<'PY'
from pathlib import Path
import sys, re, tomllib
p = Path(sys.argv[1])
s = p.read_text()

# Update [workspace.dependencies] egui-winit if needed
s = re.sub(r'egui-winit\s*=\s*\{.*?path\s*=\s*"[^"]+".*?\}', 'egui-winit = { path = "vendor/egui/crates/egui-winit" }', s)

# Ensure exclude = ["vendor"] is in [workspace] so vendor/egui is treated as its own workspace root
if 'exclude' not in s:
    s = re.sub(r'(members\s*=\s*\[[^\]]+\])', r'\1\nexclude = ["vendor"]', s, count=1)

header = "[patch.crates-io]"
egui_patches = """
ecolor = { path = "vendor/egui/crates/ecolor" }
eframe = { path = "vendor/egui/crates/eframe" }
egui = { path = "vendor/egui/crates/egui" }
egui-wgpu = { path = "vendor/egui/crates/egui-wgpu" }
egui-winit = { path = "vendor/egui/crates/egui-winit" }
async-hid = { path = "vendor/async-hid" }
"""

if header in s:
    parts = s.split(header, 1)
    next_sec = re.search(r'\n\[', parts[1])
    patch_sec = parts[1][:next_sec.start()] if next_sec else parts[1]
    rest = parts[1][next_sec.start():] if next_sec else ""
    for crate in ("egui", "eframe", "epaint", "ecolor", "emath", "egui-wgpu", "egui-winit", "async-hid"):
        patch_sec = re.sub(rf'^\s*{crate}\s*=\s*\{{.*?\}}.*?\n?', '', patch_sec, flags=re.M)
    s = parts[0] + header + egui_patches + patch_sec.lstrip('\n') + rest
else:
    s = s.rstrip() + "\n\n" + header + egui_patches + "\n"

# Remove any [patch."https://github.com/storytold/egui.git"] section
git_header = '[patch."https://github.com/storytold/egui.git"]'
if git_header in s:
    parts = s.split(git_header)
    before = parts[0]
    after = parts[1]
    next_section = re.search(r'\n\[', after)
    after = after[next_section.start():] if next_section else ''
    s = before + after

tomllib.loads(s)
p.write_text(s)
print("workspace: configured SolidCraft vendored egui patches in FieldCraft Cargo.toml")
PY

mkdir -p "$DEST"
cp -a "$ADAPTER/." "$DEST/"
rm -f "$DEST/prepare.sh" "$DEST/README.md"
cp -f "$ROOT/templates/android/system_fonts.rs" "$DEST/src/system_fonts.rs"
cp -f "$ROOT/templates/android/mobile_text_bar.rs" "$DEST/src/mobile_text_bar.rs"
cp -f "$ROOT/templates/android/touch_gestures.rs" "$DEST/src/touch_gestures.rs"

python3 "$ROOT/lib/app_icons.py" --src "$SRC_ABS" --app "$APP" --dest "$DEST/res" || true
printf 'Generated by artcraft-android-builder; custom adapter sourced from adapters/fieldcraft.\n' > "$DEST/.artcraft-android-builder-generated"

python3 - "$DEST/Cargo.toml" "$ROOT" "$APP" <<'PY'
from pathlib import Path
import sys, tomllib
path, root, app = Path(sys.argv[1]), Path(sys.argv[2]), sys.argv[3]
sys.path.insert(0, str(root / "lib"))
import file_associations
file_associations.patch_cargo_toml(path, app)
tomllib.loads(path.read_text())
PY

echo "FieldCraft prepare.sh complete"
