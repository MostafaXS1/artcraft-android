#!/usr/bin/env bash
set -Eeuo pipefail
APP="${1:-rustytex}"
TITLE="${2:-rustyteX}"
SRC="${3:-source/rustytex}"
ROOT="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../.." && pwd)"
SRC_ABS="$ROOT/$SRC"
ADAPTER="$ROOT/adapters/rustytex"
DEST="$SRC_ABS/apps/$APP-android"

# Remove rust-toolchain.toml if present so the builder's Rust toolchain is used
rm -f "$SRC_ABS/rust-toolchain" "$SRC_ABS/rust-toolchain.toml"

# Ensure root manifest is a workspace, strips desktop X11/Wayland eframe features, and defines [lib]
python3 - "$SRC_ABS/Cargo.toml" <<'PY'
from pathlib import Path
import re, sys

p = Path(sys.argv[1])
s = p.read_text()

# Remove desktop-only windowing features from eframe; Cargo unifies android-native-activity
# from apps/rustytex-android/Cargo.toml.
def strip_eframe_desktop_features(match):
    line = match.group(0)
    line = re.sub(r'"x11"\s*,\s*', "", line)
    line = re.sub(r'"wayland"\s*,\s*', "", line)
    line = re.sub(r',\s*"x11"', "", line)
    line = re.sub(r',\s*"wayland"', "", line)
    return line

s = re.sub(r'(?m)^eframe\s*=\s*\{[^\n]*\}', strip_eframe_desktop_features, s)

if "[workspace]" not in s:
    s = '[workspace]\nmembers = [".", "apps/rustytex-android"]\n\n' + s
else:
    m = re.search(r'(?ms)^members\s*=\s*\[(.*?)\]', s)
    if m:
        inner = m.group(1)
        if '"apps/rustytex-android"' not in inner:
            new_inner = inner.rstrip()
            if not new_inner.endswith(","):
                new_inner += ","
            new_inner += ' "apps/rustytex-android"'
            s = s[:m.start(1)] + new_inner + s[m.end(1):]

if "[lib]" not in s:
    s = s.rstrip() + '\n\n[lib]\nname = "rustytex"\npath = "src/lib.rs"\n'

p.write_text(s)
PY

# Generate src/lib.rs from src/main.rs so rustytex-android can embed the App directly
# without duplicating module declarations or crate-root helper functions like read_text().
python3 - "$SRC_ABS/src/main.rs" "$SRC_ABS/src/lib.rs" <<'PY'
from pathlib import Path
import re, sys

main_rs = Path(sys.argv[1]).read_text()
lib_rs_path = Path(sys.argv[2])

# Strip desktop-only windows_subsystem attribute
text = re.sub(r'(?m)^#!\[cfg_attr\([^\n]*windows_subsystem[^\n]*\)\]\s*\n', "", main_rs)

# Cut off fn main() and tests so the library target stays clean
cut = re.search(r'(?m)^fn main\(\)\s*\{', text)
if not cut:
    raise SystemExit("Could not locate `fn main()` in src/main.rs")
text = text[:cut.start()].rstrip() + "\n"

# Expose modules needed by the Android shell
for mod in ("lang", "app", "project"):
    text = re.sub(rf'(?m)^mod {mod};$', f'pub mod {mod};', text, count=1)

# Silence unused-item warnings in lib mode for desktop-only helpers like no_window
text = text.replace("fn no_window(", "#[allow(dead_code)]\nfn no_window(", 1)

# Avoid E0252 duplicate imports when re-exporting load_config and Config publicly
text = re.sub(
    r'(?m)^use project::\{([^}]*)\};',
    lambda m: "use project::{" + ", ".join(
        item.strip() for item in m.group(1).split(",")
        if item.strip() and item.strip() not in ("load_config", "Config")
    ) + "};",
    text,
    count=1,
)

text += "\npub use app::App;\npub use project::{load_config, Config};\n"
lib_rs_path.write_text(text)
PY

# Patch src/compile/tex.rs and src/compile.rs to use the bundled Tectonic engine when
# RUSTYTEX_TECTONIC is set (mirrors how AniCraft bundles ffmpeg as a .so under extra-jniLibs).
python3 - "$SRC_ABS/src/compile/tex.rs" "$SRC_ABS/src/compile.rs" <<'PY'
from pathlib import Path
import sys

tex_path = Path(sys.argv[1])
compile_path = Path(sys.argv[2])

tex = tex_path.read_text()
if "fn bundled_tectonic(" not in tex:
    helper = '''
/// Bundled Tectonic executable (Android), provided via RUSTYTEX_TECTONIC.
pub fn bundled_tectonic() -> Option<PathBuf> {
    let path = PathBuf::from(std::env::var_os("RUSTYTEX_TECTONIC")?);
    path.is_file().then_some(path)
}
'''
    anchor = "pub fn find_texbin() -> Option<PathBuf> {"
    if anchor not in tex:
        raise SystemExit("Could not find find_texbin() in src/compile/tex.rs")
    tex = tex.replace(
        anchor,
        helper + "\n" + anchor + "\n    if let Some(t) = bundled_tectonic() {\n        if let Some(dir) = t.parent() {\n            return Some(dir.to_path_buf());\n        }\n    }",
        1,
    )
    ver_anchor = "pub fn tex_version(bin: &Path) -> String {"
    if ver_anchor not in tex:
        raise SystemExit("Could not find tex_version() in src/compile/tex.rs")
    tex = tex.replace(
        ver_anchor,
        ver_anchor + '''
    if let Some(t) = bundled_tectonic() {
        if t.parent() == Some(bin) {
            return quiet_command(&t)
                .arg("--version")
                .output()
                .ok()
                .map(|o| String::from_utf8_lossy(&o.stdout).lines().next().unwrap_or("").to_string())
                .unwrap_or_default();
        }
    }''',
        1,
    )
    tex_path.write_text(tex)

comp = compile_path.read_text()
if "fn compile_tectonic(" not in comp:
    tectonic_fn = '''
fn compile_tectonic(folder: &mut BuildFolder, project: &Path, root: &Path, tectonic: &Path, stop: &Stop) -> CompileResult {
    let started = Instant::now();
    let out_dir = &folder.path;
    let fail = |status: i32, log: String| CompileResult {
        ok: false,
        status,
        passes: 0,
        log,
        pdf: None,
        sync: None,
        elapsed_ms: started.elapsed().as_millis(),
    };
    if let Err(e) = fs::create_dir_all(out_dir) {
        return fail(-1, cannot_save(&e));
    }
    let log_path = out_dir.join("__run.log");
    let job = root.file_stem().unwrap_or_default().to_string_lossy().into_owned();
    let start = || {
        let out = File::create(&log_path)?;
        let err = out.try_clone()?;
        let mut cmd = quiet_command(tectonic);
        cmd.args(["-X", "compile"]).arg(root);
        if let Some(bundle) = std::env::var_os("RUSTYTEX_TECTONIC_BUNDLE") {
            cmd.arg("-b").arg(bundle);
        }
        cmd.args(["--keep-logs", "--outdir"])
            .arg(out_dir)
            .current_dir(project)
            .stdin(Stdio::null())
            .stdout(out)
            .stderr(err)
            .spawn()
    };
    let mut child = match start() {
        Ok(c) => c,
        Err(e) => return fail(-1, not_started("Tectonic", &e)),
    };
    let (code, timed_out) = wait_or_stop(&mut child, Some(out_dir), stop);
    let mut log = read_lossy(&log_path);
    let job_log = out_dir.join(format!("{job}.log"));
    if job_log.is_file() {
        let detail = read_lossy(&job_log);
        if !detail.is_empty() {
            log.push_str("\\n");
            log.push_str(&detail);
        }
    }
    if timed_out {
        log.push_str("\\nTectonic timed out.\\n");
    }
    if stop.requested() {
        log.push_str("\\nCompilation stopped.\\n");
        return fail(-1, log);
    }
    let ok = code == Some(0) && !timed_out;
    let pdf_sync = if ok { result_files(out_dir, &job, project) } else { None };
    let (pdf, sync) = pdf_sync.map_or((None, None), |(p, s)| (Some(p), s));
    CompileResult {
        ok: ok && pdf.is_some(),
        status: code.unwrap_or(-1),
        passes: 1,
        log,
        pdf,
        sync,
        elapsed_ms: started.elapsed().as_millis(),
    }
}
'''
    call_anchor = "    if crate::project::is_typst(&root.to_string_lossy()) {\n        return typst::compile_typst(folder, project, root, stop);\n    }"
    if call_anchor not in comp:
        raise SystemExit("Could not find typst dispatch anchor in src/compile.rs")
    comp = comp.replace(
        call_anchor,
        call_anchor + "\n    if let Some(tectonic) = bundled_tectonic() {\n        return compile_tectonic(folder, project, root, &tectonic, stop);\n    }",
        1,
    )
    comp = comp + "\n" + tectonic_fn
    compile_path.write_text(comp)
PY

mkdir -p "$DEST"
cp -a "$ADAPTER/." "$DEST/"
rm -f "$DEST/prepare.sh" "$DEST/README.md"
cp -f "$ROOT/templates/android/system_fonts.rs" "$DEST/src/system_fonts.rs"
cp -f "$ROOT/templates/android/mobile_text_bar.rs" "$DEST/src/mobile_text_bar.rs"
cp -f "$ROOT/templates/android/touch_gestures.rs" "$DEST/src/touch_gestures.rs"
[[ -f "$ADAPTER/src/mcp_http.rs" ]] || cp -f "$ROOT/templates/android/mcp_http.rs" "$DEST/src/mcp_http.rs"

# Bundle the static musl Tectonic executable next to librustytex_android.so (like AniCraft ffmpeg).
echo "Bundling Tectonic for LaTeX compilation..."
TECTONIC_BUNDLE_NAME="librustytex_tectonic.so"
ABIS_RAW="${ARTCRAFT_ABIS:-arm64-v8a}"
for abi in ${ABIS_RAW//,/ }; do
    case "$abi" in
        arm64-v8a|x86_64) ;;
        *) echo "ERROR: unsupported Android ABI: $abi" >&2; exit 1 ;;
    esac
    TEC_DIR="$DEST/extra-jniLibs/$abi"
    mkdir -p "$TEC_DIR"
    TECTONIC_ANDROID_ABI="$abi" bash "$ROOT/lib/tectonic_android.sh" "$TEC_DIR" "$TECTONIC_BUNDLE_NAME"
done

# Keep an icon copy under ADAPTER/assets/app-icon if upstream lacks one in assets/
if [[ -f "$SRC_ABS/packaging/rustytex.png" && ! -f "$ADAPTER/assets/app-icon/rustytex.png" ]]; then
    mkdir -p "$ADAPTER/assets/app-icon"
    cp -f "$SRC_ABS/packaging/rustytex.png" "$ADAPTER/assets/app-icon/rustytex.png"
fi

if [[ -f "$ADAPTER/assets/app-icon/rustytex.png" ]]; then
    python3 "$ROOT/lib/app_icons.py" --src "$SRC_ABS" --app "$APP" --dest "$DEST/res" --appicon "$ADAPTER/assets/app-icon/rustytex.png" || true
else
    python3 "$ROOT/lib/app_icons.py" --src "$SRC_ABS" --app "$APP" --dest "$DEST/res" || true
fi
printf 'Generated by artcraft-android-builder; custom adapter sourced from adapters/rustytex.\n' > "$DEST/.artcraft-android-builder-generated"

python3 - "$DEST/Cargo.toml" "$ROOT" "$APP" <<'PY'
from pathlib import Path
import sys, tomllib

path, root, app = Path(sys.argv[1]), Path(sys.argv[2]), sys.argv[3]
sys.path.insert(0, str(root / "lib"))
import file_associations
file_associations.patch_cargo_toml(path, app)
tomllib.loads(path.read_text())
PY
echo "Installed rustyteX adapter in $DEST"
