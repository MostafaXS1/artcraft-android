#!/usr/bin/env bash
# Prepare the VS Code checkout the Android build reads: install its pnpm
# dependencies and compile the built-in extensions the app stages into
# android/app/src/main/assets/extensions.zip.
#
# Run after the upstream checkout exists (lib/source.sh) and before the
# extension-host bundle (bun port/tools/build-exthost): the bundle links
# the checkout's node_modules, and the staged extensions need their
# compiled out/ JavaScript. lib/upstream.sh calls this from build.sh and
# build-debug.sh; running it again is cheap (idempotent, see below).
#
# Compilation is best-effort per extension: a failure (typically GitHub
# rate limiting while a package postinstall fetches something) is logged
# and the loop continues. The script still fails at the end when a core
# extension has no compiled output, so a partial tree is never silently
# treated as ready. Set GITHUB_TOKEN to raise GitHub's rate limit.
#
# Idempotent:
#   - pnpm install is skipped when both node_modules trees exist and the
#     pnpm lockfile hashes match the stamp in build/upstream/deps.stamp.
#   - an extension is skipped when its compiled out/ already has files.
#   --force redoes both.
#
# Dry-run safe: --dry-run prints every command and creates nothing.
set -euo pipefail

ROOT="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)"

say() { printf '%s\n' "$*"; }
fail() { echo "ERROR: $*" >&2; exit 1; }

VSCODE_SRC_DIR="${RSCODE_VSCODE_SRC_DIR:-$ROOT/source/rscode/upstream}"
PNPM="${RSCODE_PNPM:-pnpm}"
STAMP_DIR="${RSCODE_STAMP_DIR:-$ROOT/build/upstream}"

FORCE="false"
SKIP_DEPS="false"
SKIP_EXTENSIONS="false"
COMPILE_CLIENT="false"
DRY_RUN="false"

# The built-in extensions the Android app needs at runtime: SCM, debug,
# notebooks, language features and the editor helpers that make them
# work. Each entry is <gulp task name>:<compiled output, relative to the
# checkout>. The language-feature extensions compile a client and a
# server tsconfig each, which is why one extension can be two entries.
CORE_EXTENSION_TASKS=(
    "configuration-editing:extensions/configuration-editing/out"
    "extension-editing:extensions/extension-editing/out"
    "debug-auto-launch:extensions/debug-auto-launch/out"
    "emmet:extensions/emmet/out"
    "git-base:extensions/git-base/out"
    "git:extensions/git/out"
    "github:extensions/github/out"
    "github-authentication:extensions/github-authentication/out"
    "ipynb:extensions/ipynb/out"
    "markdown-language-features:extensions/markdown-language-features/out"
    "merge-conflict:extensions/merge-conflict/out"
    "notebook-renderers:extensions/notebook-renderers/out"
    "npm:extensions/npm/out"
    "references-view:extensions/references-view/out"
    "search-result:extensions/search-result/out"
    "terminal-suggest:extensions/terminal-suggest/out"
    "css-language-features-client:extensions/css-language-features/client/out"
    "css-language-features-server:extensions/css-language-features/server/out"
    "html-language-features-client:extensions/html-language-features/client/out"
    "html-language-features-server:extensions/html-language-features/server/out"
    "json-language-features-client:extensions/json-language-features/client/out"
    "json-language-features-server:extensions/json-language-features/server/out"
)

# The webview and notebook-renderer media bundles the built-in extensions load
# in their pages (markdown preview and its editor, maths, mermaid diagrams,
# notebook renderers, PDF preview, Simple Browser): <esbuild script>|<output
# marker, relative to the checkout>. The tsc/`out/` compile does not produce
# these; without them a webview shows raw unstyled HTML with no script (404s
# on the resource host). Upstream builds them in `compile-extension-media`.
EXTENSION_MEDIA_TASKS=(
    "extensions/markdown-language-features/esbuild.webview.mts|extensions/markdown-language-features/media/index.js"
    "extensions/markdown-language-features/esbuild.notebook.mts|extensions/markdown-language-features/notebook-out/index.js"
    "extensions/markdown-language-features/esbuild.markdownEditor.mts|extensions/markdown-language-features/markdown-editor-out/editor.js"
    "extensions/markdown-math/esbuild.notebook.mts|extensions/markdown-math/notebook-out/katex.min.css"
    "extensions/mermaid-markdown-features/esbuild.webview.mts|extensions/mermaid-markdown-features/webview-out/markdown-preview.js"
    "extensions/notebook-renderers/esbuild.notebook.mts|extensions/notebook-renderers/renderer-out/index.js"
    "extensions/pdf-preview/esbuild.webview.mts|extensions/pdf-preview/preview-out/index.js"
    "extensions/simple-browser/esbuild.webview.mts|extensions/simple-browser/media/index.js"
)

usage() {
    cat <<USAGE
Usage: bash tools/prepare-upstream.sh [options]

Install the pnpm dependencies of the VS Code checkout and compile the
built-in extensions the Android app stages into its assets.

Options:
  --force              Reinstall dependencies and recompile every extension
  --skip-deps          Do not run pnpm install
  --skip-extensions    Do not compile built-in extensions
  --compile-client     Also run 'pnpm run compile-client' (best-effort;
                       the Android app does not use upstream's out/)
  --dry-run            Print every command; run nothing
  -h, --help           Show this help

Environment:
  RSCODE_VSCODE_SRC_DIR  VS Code checkout (default: source/rscode/upstream)
  RSCODE_PNPM            pnpm executable (default: pnpm)
  RSCODE_STAMP_DIR       Dependency stamp dir (default: build/upstream)
  GITHUB_TOKEN           Passed through to pnpm/extension builds to avoid
                         GitHub rate limiting
USAGE
}

while [[ $# -gt 0 ]]; do
    case "$1" in
        -h|--help) usage; exit 0 ;;
        --force) FORCE="true" ;;
        --skip-deps) SKIP_DEPS="true" ;;
        --skip-extensions) SKIP_EXTENSIONS="true" ;;
        --compile-client) COMPILE_CLIENT="true" ;;
        --dry-run) DRY_RUN="true" ;;
        *) echo "ERROR: unknown argument: $1" >&2; usage >&2; exit 2 ;;
    esac
    shift
done

# Print a command in dry-run, run it (loudly) otherwise.
sha256_of() {
    local file="$1"
    if command -v sha256sum >/dev/null 2>&1; then
        sha256sum "$file" | awk '{print $1}'
    elif command -v python3 >/dev/null 2>&1; then
        python3 -c 'import hashlib,sys; print(hashlib.sha256(open(sys.argv[1],"rb").read()).hexdigest())' "$file"
    else
        printf 'unhashed:%s' "$(stat -c %Y "$file" 2>/dev/null || echo unknown)"
    fi
}

# Fingerprint of the lockfiles; pnpm install is skipped only when it
# matches the stamp written by a previous successful install.
deps_stamp_value() {
    local f value=""
    for f in "$VSCODE_SRC_DIR/pnpm-lock.yaml" "$VSCODE_SRC_DIR/build/pnpm-lock.yaml"; do
        [[ -f "$f" ]] && value+="$(sha256_of "$f") "
    done
    printf '%s' "$value"
}

deps_ready() {
    [[ -f "$STAMP_DIR/deps.stamp" ]] || return 1
    [[ -f "$VSCODE_SRC_DIR/node_modules/.modules.yaml" ]] || return 1
    [[ -f "$VSCODE_SRC_DIR/build/node_modules/.modules.yaml" ]] || return 1
    [[ "$(cat "$STAMP_DIR/deps.stamp")" == "$(deps_stamp_value)" ]]
}

install_deps() {
    if [[ "$FORCE" != "true" ]] && deps_ready; then
        say "==> Dependencies: lockfiles unchanged and node_modules present; skipping pnpm install"
        return 0
    fi
    say "==> Dependencies: pnpm install in $VSCODE_SRC_DIR"
    if [[ "$DRY_RUN" == "true" ]]; then
        printf '+ (cd %s && %s install --ignore-scripts --config.node-linker=hoisted --config.symlink=false)\n' "$VSCODE_SRC_DIR" "$PNPM"
        printf '+ (cd %s/build && %s install)\n' "$VSCODE_SRC_DIR" "$PNPM"
        return 0
    fi
    # --ignore-scripts: nothing here runs a package's native build steps;
    #   staged extensions are plain JS.
    # hoisted + symlink=false: the staged node_modules is zipped and copied
    #   into the APK, where pnpm's symlink farm would dangle.
    (cd "$VSCODE_SRC_DIR" && "$PNPM" install --ignore-scripts \
        --config.node-linker=hoisted --config.symlink=false) \
        || fail "pnpm install failed in $VSCODE_SRC_DIR. If this is GitHub rate limiting, set GITHUB_TOKEN and retry."
    # build/ is its own pnpm workspace (gulp and its plugins), with scripts.
    (cd "$VSCODE_SRC_DIR/build" && "$PNPM" install) \
        || fail "pnpm install failed in $VSCODE_SRC_DIR/build (gulp dependencies). If this is GitHub rate limiting, set GITHUB_TOKEN and retry."
    mkdir -p "$STAMP_DIR"
    deps_stamp_value > "$STAMP_DIR/deps.stamp"
}

extension_compiled() {
    local out="$1"
    [[ -d "$out" ]] || return 1
    [[ -n "$(find "$out" -type f -print -quit 2>/dev/null)" ]]
}

compile_extensions() {
    local entry name out rc
    local failed=() missing=()
    say "==> Built-in extensions: ${#CORE_EXTENSION_TASKS[@]} core compile tasks"

    for entry in "${CORE_EXTENSION_TASKS[@]}"; do
        name="${entry%%:*}"
        out="$VSCODE_SRC_DIR/${entry#*:}"
        if [[ "$FORCE" != "true" ]] && extension_compiled "$out"; then
            say "  already compiled: $name"
            continue
        fi
        if [[ "$DRY_RUN" == "true" ]]; then
            printf '+ (cd %s && %s run gulp compile-extension:%s)\n' "$VSCODE_SRC_DIR" "$PNPM" "$name"
            continue
        fi
        say "  compiling: $name"
        if (cd "$VSCODE_SRC_DIR" && "$PNPM" run gulp "compile-extension:$name"); then
            :
        else
            rc=$?
            failed+=("$name")
            say "  WARNING: compile-extension:$name failed (exit $rc); continuing (best-effort)"
        fi
    done

    [[ "$DRY_RUN" == "true" ]] && return 0

    for entry in "${CORE_EXTENSION_TASKS[@]}"; do
        name="${entry%%:*}"
        out="$VSCODE_SRC_DIR/${entry#*:}"
        extension_compiled "$out" || missing+=("$name")
    done
    if (( ${#missing[@]} > 0 )); then
        fail "core built-in extensions have no compiled output: ${missing[*]}. Re-run this script (set GITHUB_TOKEN to avoid GitHub rate limits) or compile them with: cd $VSCODE_SRC_DIR && $PNPM run gulp compile-extension:<name>"
    fi
    if (( ${#failed[@]} > 0 )); then
        say "  note: ${#failed[@]} compile task(s) failed but their output exists: ${failed[*]}"
    fi
    say "  all ${#CORE_EXTENSION_TASKS[@]} core compile outputs present"
}

media_compiled() {
    [[ -s "$1" ]]
}

compile_extension_media() {
    local entry script marker rc failed=() missing=()
    say "==> Built-in extension media: ${#EXTENSION_MEDIA_TASKS[@]} esbuild bundles"

    for entry in "${EXTENSION_MEDIA_TASKS[@]}"; do
        script="$VSCODE_SRC_DIR/${entry%%|*}"
        marker="$VSCODE_SRC_DIR/${entry#*|}"
        if [[ "$FORCE" != "true" ]] && media_compiled "$marker"; then
            say "  already built: ${script#"$VSCODE_SRC_DIR"/}"
            continue
        fi
        if [[ "$DRY_RUN" == "true" ]]; then
            printf '+ (cd %s && node ./%s)\n' "$(dirname "$script")" "$(basename "$script")"
            continue
        fi
        say "  building: ${script#"$VSCODE_SRC_DIR"/}"
        if (cd "$(dirname "$script")" && node "./$(basename "$script")"); then
            :
        else
            rc=$?
            failed+=("${script#"$VSCODE_SRC_DIR"/}")
            say "  WARNING: extension media build ${script#"$VSCODE_SRC_DIR"/} failed (exit $rc); continuing (best-effort)"
        fi
    done

    [[ "$DRY_RUN" == "true" ]] && return 0

    for entry in "${EXTENSION_MEDIA_TASKS[@]}"; do
        script="${entry%%|*}"
        marker="$VSCODE_SRC_DIR/${entry#*|}"
        media_compiled "$marker" || missing+=("${script#"$VSCODE_SRC_DIR"/}")
    done
    if (( ${#missing[@]} > 0 )); then
        fail "built-in extension media bundles missing: ${missing[*]}. Re-run this script (or set GITHUB_TOKEN) to build the extension media."
    fi
    if (( ${#failed[@]} > 0 )); then
        say "  note: ${#failed[@]} media build(s) failed but their output exists: ${failed[*]}"
    fi
    say "  all ${#EXTENSION_MEDIA_TASKS[@]} extension media bundles present"
}

compile_client() {
    say "==> Client compile (optional; the Android app bundles the exthost from src/ and does not use upstream/out)"
    if [[ "$DRY_RUN" == "true" ]]; then
        printf '+ (cd %s && %s run compile-client)\n' "$VSCODE_SRC_DIR" "$PNPM"
        return 0
    fi
    if (cd "$VSCODE_SRC_DIR" && "$PNPM" run compile-client); then
        say "  client compiled"
    else
        say "  WARNING: compile-client failed; continuing (not needed for the Android APK)"
    fi
}

if [[ "$DRY_RUN" == "true" ]]; then
    say "DRY RUN: printing the commands only; nothing will be installed or compiled."
fi
if [[ ! -d "$VSCODE_SRC_DIR" ]]; then
    if [[ "$DRY_RUN" == "true" ]]; then
        say "  NOTE: $VSCODE_SRC_DIR does not exist yet (a real run would fail here; build.sh clones it first)"
    else
        fail "VS Code checkout not found at $VSCODE_SRC_DIR. Run build.sh once (it clones the source) or set RSCODE_VSCODE_SRC_DIR."
    fi
fi

[[ "$SKIP_DEPS" == "true" ]] || install_deps
if [[ "$SKIP_EXTENSIONS" != "true" ]]; then
    compile_extensions
    compile_extension_media
fi
[[ "$COMPILE_CLIENT" == "true" ]] && compile_client

if [[ "$DRY_RUN" == "true" ]]; then
    say "Dry run complete; nothing was installed or compiled."
else
    say "Upstream checkout ready: dependencies installed, core built-in extensions compiled."
fi
