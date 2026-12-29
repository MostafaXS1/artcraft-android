#!/usr/bin/env python3
"""Generate the Android-Anything F-Droid repository from GitHub Release APKs.

The repository keeps only metadata, icons and a signed index-v1.jar in the published
fdroid-repo branch. Each APK download URL in the index points straight at the existing
GitHub Release asset, so the ~10 GB of release APKs are never copied into the repository.

Requires Android build-tools (aapt2, apksigner), a JDK (jarsigner/keytool) and Python 3.10+.
"""

from __future__ import annotations

import argparse
import datetime as _dt
import fnmatch
import hashlib
import html
import json
import os
import re
import shutil
import subprocess  # nosec B404 - trusted tool invocations with argv lists, no shell
import sys
import tempfile
import time
import urllib.error
import urllib.request
import zipfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_GITHUB_REPO = "MostafaXS1/artcraft-android"
DEFAULT_REPO_URL = "https://raw.githubusercontent.com/MostafaXS1/artcraft-android/fdroid-repo"
DEFAULT_CATALOG = ROOT / "fdroid" / "catalog.json"
DEFAULT_ABOUT = ROOT / "fdroid" / "about.json"
DEFAULT_ICONS = ROOT / "fdroid" / "icons"
USER_AGENT = "Android-Anything-F-Droid-Repo-Generator/1.0"
PACKAGE_RE = re.compile(
    r"package:\s+name='([^']+)'\s+versionCode='([^']+)'\s+versionName='([^']*)'"
)
SDK_RE = re.compile(r"^(?:minSdkVersion|sdkVersion):'(\d+)'")
TARGET_SDK_RE = re.compile(r"^targetSdkVersion:'(\d+)'")
MAX_SDK_RE = re.compile(r"^maxSdkVersion:'(\d+)'")
NATIVE_CODE_RE = re.compile(r"^native-code:\s*(.*)$")
PERMISSION_RE = re.compile(
    r"^uses-permission(?:-sdk-23)?:\s+name='([^']+)'(?:\s+maxSdkVersion='(\d+)')?"
)
CERT_SHA256_RE = re.compile(r"SHA-256 digest:\s*([0-9a-fA-F:]+)")
KEYTOOL_SHA256_RE = re.compile(r"SHA256:\s*([0-9A-Fa-f:]+)")


@dataclass
class ApkInfo:
    package_name: str
    version_name: str
    version_code: int
    min_sdk: int
    target_sdk: int
    max_sdk: int
    native_code: list[str]
    permissions: list[list[Any]]
    signer: str


def log(message: str) -> None:
    print(message, flush=True)


def parse_badging(text: str) -> dict[str, Any]:
    """Parse the small subset of `aapt2 dump badging` needed for index-v1."""
    package_name = ""
    version_name = ""
    version_code = 0
    min_sdk = 0
    target_sdk = 0
    max_sdk = 0
    native_code: list[str] = []
    permissions: list[list[Any]] = []
    for line in text.splitlines():
        line = line.strip()
        match = PACKAGE_RE.match(line)
        if match:
            package_name = match.group(1)
            version_code = int(match.group(2))
            version_name = match.group(3)
            continue
        match = SDK_RE.match(line)
        if match:
            min_sdk = int(match.group(1))
            continue
        match = TARGET_SDK_RE.match(line)
        if match:
            target_sdk = int(match.group(1))
            continue
        match = MAX_SDK_RE.match(line)
        if match:
            max_sdk = int(match.group(1))
            continue
        match = NATIVE_CODE_RE.match(line)
        if match:
            native_code = re.findall(r"'([^']+)'", match.group(1))
            continue
        match = PERMISSION_RE.match(line)
        if match:
            permission = match.group(1)
            max_permission_sdk = int(match.group(2)) if match.group(2) else None
            permissions.append([permission, max_permission_sdk])
    if not package_name:
        raise ValueError("aapt2 badging did not contain a package line")
    return {
        "package_name": package_name,
        "version_name": version_name,
        "version_code": version_code,
        "min_sdk": min_sdk,
        "target_sdk": target_sdk,
        "max_sdk": max_sdk,
        "native_code": native_code,
        "permissions": permissions,
    }


def parse_apksigner_cert(text: str) -> str:
    match = CERT_SHA256_RE.search(text)
    if not match:
        raise ValueError("apksigner output did not contain a Signer SHA-256 digest")
    return match.group(1).replace(":", "").lower()


def parse_keytool_fingerprint(text: str) -> str:
    match = KEYTOOL_SHA256_RE.search(text)
    if not match:
        raise ValueError("keytool output did not contain a SHA256 fingerprint")
    fingerprint = match.group(1).replace(":", "").upper()
    if len(fingerprint) != 64:
        raise ValueError(f"unexpected SHA-256 fingerprint length: {len(fingerprint)}")
    return fingerprint


def find_android_tool(name: str, explicit: str | None = None) -> str:
    if explicit:
        candidate = Path(explicit)
        if candidate.is_file():
            return str(candidate)
        found = shutil.which(explicit)
        if found:
            return found
        raise FileNotFoundError(f"{name} not found at {explicit}")
    env_specific = os.environ.get(f"ARTCRAFT_{name.upper()}")
    if env_specific and Path(env_specific).is_file():
        return env_specific
    found = shutil.which(name)
    if found:
        return found
    roots = [
        os.environ.get("ANDROID_HOME"),
        os.environ.get("ANDROID_SDK_ROOT"),
        "/usr/local/lib/android/sdk",
        str(Path.home() / "Android" / "Sdk"),
    ]
    versions: list[Path] = []
    for root in roots:
        if not root:
            continue
        build_tools = Path(root) / "build-tools"
        if build_tools.is_dir():
            for directory in build_tools.iterdir():
                tool = directory / name
                if tool.is_file():
                    versions.append(tool)
    if versions:
        def sort_key(path: Path) -> tuple[int, ...]:
            try:
                return tuple(int(part) for part in path.parent.name.split("."))
            except ValueError:
                return (0,)
        return str(sorted(versions, key=sort_key)[-1])
    raise FileNotFoundError(f"Could not find Android build tool {name!r}")


def find_tool(name: str) -> str:
    found = shutil.which(name)
    if found:
        return found
    java_home = os.environ.get("JAVA_HOME")
    if java_home:
        candidate = Path(java_home) / "bin" / name
        if candidate.is_file():
            return str(candidate)
    raise FileNotFoundError(f"Could not find {name!r} on PATH or JAVA_HOME")


def run_tool(argv: list[str], *, input_text: str | None = None) -> str:
    result = subprocess.run(  # nosec B603 - argv list, shell=False, trusted local tools
        argv,
        input=input_text,
        text=True,
        capture_output=True,
        shell=False,
        check=False,
    )
    if result.returncode != 0:
        raise RuntimeError(
            f"Command failed ({result.returncode}): {' '.join(argv[:2])}\n"
            f"{result.stdout}\n{result.stderr}"
        )
    return result.stdout


def inspect_apk(apk: Path, aapt2: str, apksigner: str) -> ApkInfo:
    badging = run_tool([aapt2, "dump", "badging", str(apk)])
    parsed = parse_badging(badging)
    certificates = run_tool([apksigner, "verify", "--print-certs", str(apk)])
    signer = parse_apksigner_cert(certificates)
    return ApkInfo(
        package_name=parsed["package_name"],
        version_name=parsed["version_name"],
        version_code=parsed["version_code"],
        min_sdk=parsed["min_sdk"],
        target_sdk=parsed["target_sdk"],
        max_sdk=parsed["max_sdk"],
        native_code=parsed["native_code"],
        permissions=parsed["permissions"],
        signer=signer,
    )


def load_catalog(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def load_about(path: Path) -> dict[str, dict[str, Any]]:
    if not path.is_file():
        return {}
    data = json.loads(path.read_text(encoding="utf-8"))
    return {entry["id"]: entry for entry in data.get("about", []) if "id" in entry}


def is_launcher_asset(filename: str) -> bool:
    """True for self-updated launcher APKs that should not be indexed in the app catalog."""
    return filename.lower() in ("android-anything-launcher.apk", "artcraft-launcher.apk")


def catalog_meta_for_asset(catalog: dict[str, Any], filename: str) -> tuple[str, dict[str, Any]] | None:
    """Map a release APK filename to the preserved catalog entry."""
    if is_launcher_asset(filename):
        return None
    entries: list[tuple[str, dict[str, Any]]] = []
    for section in ("official_apps", "community_apps"):
        for app in catalog.get(section, []):
            entries.append((app["id"], app))
    entries.sort(key=lambda item: len(item[0]), reverse=True)
    stem = filename[:-4] if filename.lower().endswith(".apk") else filename
    for app_id, app in entries:
        if stem == app_id or stem.startswith(app_id + "-"):
            return app_id, app
    return None


def external_release_specs(
    catalog: dict[str, Any],
    already_matched_ids: set[str],
) -> list[tuple[str, dict[str, Any], str, str]]:
    """Return catalog entries that publish APKs from their own GitHub Releases.

    Entries already matched from the primary release (for example RustGIS when built in
    this repository) are skipped so they are not duplicated or overwritten.
    """
    specs: list[tuple[str, dict[str, Any], str, str]] = []
    for section in ("official_apps", "community_apps"):
        for app in catalog.get(section, []):
            app_id = app.get("id")
            rel = app.get("release")
            if not app_id or app_id in already_matched_ids or not isinstance(rel, dict):
                continue
            rel_repo = (rel.get("repo") or "").strip()
            asset_glob = (rel.get("asset") or "").strip()
            if rel_repo and asset_glob:
                specs.append((app_id, app | {"_section": "official" if section == "official_apps" else "community"}, rel_repo, asset_glob))
    return specs


def load_release(github_repo: str, tag: str | None, token: str | None) -> dict[str, Any]:
    headers = {"User-Agent": USER_AGENT, "Accept": "application/vnd.github+json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    if tag:
        url = f"https://api.github.com/repos/{github_repo}/releases/tags/{tag}"
    else:
        url = f"https://api.github.com/repos/{github_repo}/releases/latest"
    request = urllib.request.Request(url, headers=headers)
    with urllib.request.urlopen(request, timeout=60) as response:
        return json.load(response)


def download_asset(
    url: str,
    target: Path,
    expected_size: int | None = None,
    attempts: int = 5,
) -> None:
    """Download a Release asset with resume support, one file at a time."""
    last_error: Exception | None = None
    for attempt in range(1, attempts + 1):
        try:
            existing = target.stat().st_size if target.exists() else 0
            if expected_size is not None and existing > expected_size:
                target.unlink()
                existing = 0
            headers = {"User-Agent": USER_AGENT}
            if existing:
                headers["Range"] = f"bytes={existing}-"
            request = urllib.request.Request(url, headers=headers)
            with urllib.request.urlopen(request, timeout=120) as response:
                status = getattr(response, "status", 200)
                mode = "ab" if existing and status == 206 else "wb"
                if mode == "wb":
                    existing = 0
                with target.open(mode) as output:
                    while True:
                        chunk = response.read(1024 * 1024)
                        if not chunk:
                            break
                        output.write(chunk)
            size = target.stat().st_size
            if expected_size is not None and size != expected_size:
                raise IOError(f"size mismatch after download: {size} != {expected_size}")
            return
        except Exception as exc:  # network failures are retried with resume
            last_error = exc
            log(f"  download attempt {attempt}/{attempts} failed: {exc}")
            if attempt < attempts:
                time.sleep(min(2 * attempt, 10))
    raise IOError(f"Failed to download {url}: {last_error}")


def sha256_file(path: Path) -> tuple[str, int]:
    digest = hashlib.sha256()
    size = 0
    with path.open("rb") as stream:
        while True:
            chunk = stream.read(1024 * 1024)
            if not chunk:
                break
            digest.update(chunk)
            size += len(chunk)
    return digest.hexdigest(), size


def parse_iso_timestamp(value: str | None) -> int:
    if not value:
        return int(time.time() * 1000)
    try:
        parsed = _dt.datetime.fromisoformat(value.replace("Z", "+00:00"))
        return int(parsed.timestamp() * 1000)
    except ValueError:
        return int(time.time() * 1000)


def app_description(app: dict[str, Any], about: dict[str, Any] | None) -> str:
    if about:
        text = (about.get("about") or "").strip()
        features = about.get("features") or []
        feature_lines = []
        for feature in features:
            title = (feature.get("title") or "").strip()
            body = (feature.get("text") or "").strip()
            if title and body:
                feature_lines.append(f"• {title}: {body}")
            elif title or body:
                feature_lines.append(f"• {title or body}")
        if feature_lines:
            text = (text + "\n\n" if text else "") + "\n".join(feature_lines)
        if text:
            return text
    tagline = (app.get("tagline") or app.get("name") or "").strip()
    return tagline


def safe_filename(value: str) -> str:
    return re.sub(r"[^A-Za-z0-9._-]+", "-", value).strip("-") or "icon"


ABI_SORT_ORDER = {"arm64-v8a": 0, "x86_64": 1}


def group_entries_by_package(entries: list[dict[str, Any]]) -> dict[str, list[dict[str, Any]]]:
    """Group split ABI/version APK entries under one package, newest first."""
    grouped: dict[str, list[dict[str, Any]]] = {}
    for entry in entries:
        grouped.setdefault(entry["apk"].package_name, []).append(entry)
    for group in grouped.values():
        group.sort(
            key=lambda entry: (
                -entry["apk"].version_code,
                min((ABI_SORT_ORDER.get(abi, 99) for abi in entry["apk"].native_code), default=99),
                (entry.get("asset") or {}).get("name") or "",
            )
        )
    return grouped


def build_index_data(
    *,
    tag: str,
    repo_url: str,
    github_repo: str,
    release: dict[str, Any],
    entries: list[dict[str, Any]],
    timestamp_ms: int | None = None,
) -> dict[str, Any]:
    """Build an F-Droid index-v1 document from already-inspected release entries.

    Multiple APK assets for one package (for example separate arm64-v8a and x86_64
    builds of the same version) share one app record while each APK keeps its own
    release record with its nativecode list, hash, size and download URL.
    """
    timestamp_ms = timestamp_ms or int(time.time() * 1000)
    apps: list[dict[str, Any]] = []
    packages: dict[str, list[dict[str, Any]]] = {}
    release_body = (release.get("body") or "").strip()
    whats_new = release_body or f"Android-Anything release {tag}"
    published_at = parse_iso_timestamp(release.get("published_at"))
    for package_name, group in group_entries_by_package(entries).items():
        primary = group[0]
        app: dict[str, Any] = primary["metadata"]
        apk: ApkInfo = primary["apk"]
        asset: dict[str, Any] = primary["asset"]
        app_id: str = primary["id"]
        entry_repo = primary.get("source_repo") or github_repo
        entry_tag = primary.get("source_tag") or tag
        entry_release = primary.get("source_release") or release
        entry_published_at = parse_iso_timestamp(entry_release.get("published_at")) or published_at
        entry_body = (entry_release.get("body") or "").strip()
        entry_whats_new = entry_body or (
            whats_new if entry_repo == github_repo else f"{app.get('name') or app_id} release {entry_tag}"
        )
        builder = app.get("builder") or app.get("publisher") or ""
        upstream = app.get("upstream") or f"https://github.com/{app.get('repo', '')}"
        categories = list(app.get("categories") or [])
        if not categories:
            categories = ["Official" if "official" in str(primary.get("section", "")) else "Community"]
        added_ms = parse_iso_timestamp(asset.get("updated_at") or asset.get("created_at")) or entry_published_at
        updated_ms = max(added_ms, entry_published_at or added_ms)
        description = app_description(app, primary.get("about"))
        icon_name = primary.get("icon_name") or f"{safe_filename(app_id)}.png"
        app_record = {
            "packageName": package_name,
            "name": app.get("name") or package_name,
            "summary": app.get("tagline") or "",
            "description": description,
            "authorName": builder,
            "authorEmail": "",
            "authorWebSite": upstream,
            "sourceCode": upstream,
            "issueTracker": (upstream.rstrip("/") + "/issues") if upstream else "",
            "license": app.get("license") or "Other",
            "categories": categories,
            "suggestedVersionCode": str(apk.version_code),
            "suggestedVersionName": apk.version_name,
            "added": added_ms,
            "lastUpdated": updated_ms,
            "releaseTag": entry_tag,
            "localized": {
                "en-US": {
                    "name": app.get("name") or package_name,
                    "summary": app.get("tagline") or "",
                    "description": description,
                    "whatsNew": entry_whats_new,
                    "icon": icon_name,
                }
            },
        }
        apps.append(app_record)
        package_releases = packages.setdefault(package_name, [])
        for entry in group:
            entry_apk: ApkInfo = entry["apk"]
            entry_asset: dict[str, Any] = entry["asset"]
            rel_repo = entry.get("source_repo") or github_repo
            rel_tag = entry.get("source_tag") or tag
            release_record: dict[str, Any] = {
                "added": added_ms,
                # Android-Anything handles absolute apkName URLs and fetches straight from the
                # existing GitHub Release asset; the repo itself stores no APK files.
                "apkName": entry_asset.get("browser_download_url") or entry_asset.get("url") or "",
                "hash": entry["sha256"],
                "hashType": "sha256",
                "minSdkVersion": entry_apk.min_sdk,
                "packageName": package_name,
                "signer": entry_apk.signer,
                "size": entry["size"],
                "srcname": f"{rel_repo}@{rel_tag}",
                "versionCode": entry_apk.version_code,
                "versionName": entry_apk.version_name,
            }
            if entry_apk.target_sdk:
                release_record["targetSdkVersion"] = entry_apk.target_sdk
            if entry_apk.max_sdk:
                release_record["maxSdkVersion"] = entry_apk.max_sdk
            if entry_apk.native_code:
                release_record["nativecode"] = list(entry_apk.native_code)
            if entry_apk.permissions:
                release_record["uses-permission"] = entry_apk.permissions
            package_releases.append(release_record)

    repo = {
        "timestamp": timestamp_ms,
        "version": 20002,
        "maxage": 14,
        "name": "Android-Anything",
        "icon": "icon.png",
        "address": repo_url.rstrip("/"),
        "webBaseUrl": f"https://github.com/{github_repo}/releases",
        "description": (
            "Android-Anything — the official Storytold suite and community ports. "
            "Metadata and indexes are served here; APK downloads come directly from GitHub Releases."
        ),
        "mirrors": [],
    }
    return {
        "repo": repo,
        "requests": {"install": [], "uninstall": []},
        "apps": apps,
        "packages": packages,
    }

def write_index_jar(index_data: dict[str, Any], output_dir: Path, *, keystore: str | None,
                    storepass: str | None, keypass: str | None, alias: str | None,
                    allow_unsigned: bool) -> Path:
    output_dir.mkdir(parents=True, exist_ok=True)
    index_bytes = json.dumps(index_data, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    (output_dir / "index-v1.json").write_bytes(index_bytes)
    unsigned_jar = output_dir / "index-v1-unsigned.jar"
    # Fixed ZIP metadata keeps the index deterministic between builds.
    with zipfile.ZipFile(unsigned_jar, "w", compression=zipfile.ZIP_DEFLATED) as jar:
        info = zipfile.ZipInfo("index-v1.json", date_time=(2026, 1, 1, 0, 0, 0))
        info.compress_type = zipfile.ZIP_DEFLATED
        info.external_attr = 0o644 << 16
        jar.writestr(info, index_bytes)
    if allow_unsigned and not keystore:
        unsigned_jar.replace(output_dir / "index-v1.jar")
        return output_dir / "index-v1.jar"
    if not keystore or not storepass or not alias:
        raise ValueError(
            "Signing the F-Droid index requires --keystore, --keystore-password and --key-alias "
            "(or pass --allow-unsigned for local development)."
        )
    jarsigner = find_tool("jarsigner")
    signed_jar = output_dir / "index-v1.jar"
    argv = [
        jarsigner,
        "-keystore", keystore,
        "-storepass", storepass,
        "-keypass", keypass or storepass,
        "-digestalg", "SHA-256",
        "-sigalg", "SHA256withRSA",
        "-signedjar", str(signed_jar),
        str(unsigned_jar),
        alias,
    ]
    run_tool(argv)
    # A self-signed F-Droid repository certificate is expected; -strict would treat that
    # warning as an error even though the JAR signature itself is valid.
    verify = run_tool([jarsigner, "-verify", str(signed_jar)])
    if "jar verified" not in verify.lower():
        raise RuntimeError(f"Generated index-v1.jar failed signature verification: {verify}")
    unsigned_jar.unlink(missing_ok=True)
    return signed_jar


def read_keystore_fingerprint(keystore: str, storepass: str, alias: str) -> str:
    keytool = find_tool("keytool")
    output = run_tool([
        keytool, "-list", "-v",
        "-keystore", keystore,
        "-storepass", storepass,
        "-alias", alias,
    ])
    return parse_keytool_fingerprint(output)


def write_landing_page(
    output_dir: Path,
    *,
    repo_url: str,
    fingerprint: str,
    tag: str,
    entries: list[dict[str, Any]],
) -> None:
    groups = group_entries_by_package(entries)

    def row(group: list[dict[str, Any]]) -> str:
        primary = group[0]
        app = primary["metadata"]
        apk: ApkInfo = primary["apk"]
        app_id = primary["id"]
        icon_path = primary.get("icon_rel_path") or f"icons/{safe_filename(app_id)}.png"
        name = html.escape(str(app.get("name") or apk.package_name))
        tagline = html.escape(str(app.get("tagline") or ""))
        builder = html.escape(str(app.get("builder") or app.get("publisher") or ""))
        license_name = html.escape(str(app.get("license") or "Other"))
        upstream = html.escape(str(app.get("upstream") or "#"))
        abis = sorted({
            abi
            for entry in group
            for abi in entry["apk"].native_code
        })
        abi_text = ", ".join(abis) or "universal"
        sizes = " / ".join(
            f"{entry['size'] / (1024 * 1024):.1f} MB" for entry in group
        )
        return f"""
        <article class="app">
          <img src="{html.escape(icon_path)}" alt="" width="44" height="44" />
          <div class="app-main">
            <h2><a href="{upstream}">{name}</a></h2>
            <p>{tagline}</p>
            <p class="meta">by {builder} · {license_name} · <code>{apk.version_name}</code> · <code>{sizes}</code> · <code>{html.escape(abi_text)}</code></p>
          </div>
        </article>"""
    deep_link = "fdroidrepos://" + re.sub(r"^https?://", "", repo_url.rstrip("/"))
    if fingerprint:
        deep_link += f"?fingerprint={fingerprint}"
    formatted_fingerprint = " ".join(
        fingerprint[i:i + 2] for i in range(0, len(fingerprint), 2)
    ) if fingerprint else "Not configured yet"
    rows = "\n".join(row(group) for group in groups.values())
    document = f"""<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1" />
  <title>Android-Anything F-Droid repository</title>
  <style>
    :root {{ color-scheme: light dark; --paper: #faf9f6; --ink: #141414; --muted: #5c5c58; --line: #e2e0da; }}
    @media (prefers-color-scheme: dark) {{ :root {{ --paper: #121211; --ink: #eceae4; --muted: #9a9891; --line: #2a2a28; }} }}
    * {{ box-sizing: border-box; }}
    body {{ margin: 0; background: var(--paper); color: var(--ink); font: 15px/1.55 system-ui, -apple-system, sans-serif; }}
    main {{ max-width: 820px; margin: 0 auto; padding: 40px 20px 80px; }}
    h1 {{ font-size: 32px; line-height: 1.15; margin: 0 0 12px; letter-spacing: -0.01em; }}
    .lede {{ color: var(--muted); max-width: 62ch; margin: 0 0 24px; }}
    .card {{ border-top: 1px solid var(--line); border-bottom: 1px solid var(--line); padding: 20px 0; margin: 24px 0; }}
    .label {{ font: 11px/1.5 ui-monospace, SFMono-Regular, Menlo, monospace; letter-spacing: .08em; text-transform: uppercase; color: var(--muted); }}
    code, .mono {{ font-family: ui-monospace, SFMono-Regular, Menlo, monospace; font-size: 12px; }}
    .fingerprint {{ overflow-wrap: anywhere; margin-top: 4px; }}
    .add {{ display: inline-block; margin-top: 14px; padding: 10px 16px; border: 1px solid var(--ink); color: var(--ink); text-decoration: none; font-weight: 600; }}
    .app {{ display: flex; gap: 14px; padding: 16px 0; border-bottom: 1px solid var(--line); align-items: flex-start; }}
    .app img {{ border-radius: 10px; flex: 0 0 auto; }}
    .app h2 {{ font-size: 16px; margin: 0; }}
    .app h2 a {{ color: inherit; text-decoration: none; }}
    .app p {{ margin: 2px 0 0; color: var(--muted); font-size: 13px; }}
    .app .meta {{ font-size: 11px; }}
    footer {{ margin-top: 32px; color: var(--muted); font-size: 12px; }}
  </style>
</head>
<body>
  <main>
    <h1>Android-Anything F-Droid repository</h1>
    <p class="lede">Official Storytold apps and community ports, built from GitHub Releases. The repository stores only this metadata and icons; APK downloads go directly to the release assets.</p>
    <section class="card">
      <div class="label">Repository address</div>
      <div class="mono">{html.escape(repo_url)}</div>
      <div class="label" style="margin-top:14px">Signing certificate SHA-256</div>
      <div class="mono fingerprint">{html.escape(formatted_fingerprint)}</div>
      <a class="add" href="{html.escape(deep_link)}">Add to Android-Anything</a>
      <p class="mono" style="color:var(--muted);margin-top:10px">Deep link: <span style="overflow-wrap:anywhere">{html.escape(deep_link)}</span></p>
    </section>
    <div class="label">Release {html.escape(tag)} · {len(groups)} apps</div>
    {rows}
    <footer>Android-Anything is a modified fork of Droid-ify (upstream base, GPL-3.0-or-later). App credits and upstream links are shown on each app page in the launcher.</footer>
  </main>
</body>
</html>
"""
    (output_dir / "index.html").write_text(document, encoding="utf-8")


def copy_icon(
    output_dir: Path,
    icons_dir: Path,
    app_id: str,
    app: dict[str, Any],
) -> tuple[str, str]:
    """Copy the preserved icon into both the package metadata path and icons/."""
    icon_name = safe_filename(app.get("image") or f"{app_id}.png")
    source = icons_dir / icon_name
    if not source.is_file():
        candidate = icons_dir / f"{app_id}.png"
        if candidate.is_file():
            source = candidate
        else:
            log(f"  warning: no icon for {app_id} ({icon_name}); skipping icon")
            return "", ""
    destination_name = "icon.png"
    # Caller fills package path after inspecting the APK.
    return destination_name, str(source)


def generate(args: argparse.Namespace) -> int:
    repo_dir = Path(args.repo_dir)
    repo_dir.mkdir(parents=True, exist_ok=True)
    catalog = load_catalog(Path(args.catalog))
    abouts = load_about(Path(args.about))
    icons_dir = Path(args.icons)
    token = args.github_token or os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN")
    tag = args.tag or ""
    release = load_release(args.github_repo, tag or None, token)
    tag = release.get("tag_name") or tag or "latest"
    repo_url = (args.repo_url or os.environ.get("FDROID_REPO_URL") or DEFAULT_REPO_URL).rstrip("/")
    timestamp_ms = int(time.time() * 1000)

    assets = release.get("assets") or []
    matched: list[tuple[dict[str, Any], str, dict[str, Any], str, str, dict[str, Any]]] = []
    matched_ids: set[str] = set()
    for asset in assets:
        filename = asset.get("name") or ""
        if not filename.lower().endswith(".apk"):
            continue
        if is_launcher_asset(filename):
            log(f"  skipping self-updated launcher asset {filename}")
            continue
        mapped = catalog_meta_for_asset(catalog, filename)
        if not mapped:
            log(f"  warning: skipping unrecognized release asset {filename}")
            continue
        app_id, app = mapped
        section = "official" if any(app is x for x in catalog.get("official_apps", [])) else "community"
        matched_ids.add(app_id)
        matched.append((asset, app_id, app | {"_section": section}, args.github_repo, tag, release))
    if not matched:
        raise RuntimeError(f"Release {tag} has no APK assets matching fdroid/catalog.json")

    # Also index external catalog apps (e.g. Keydeck, Values, Letters, ProCraft, CapCraft,
    # Concat, ShapeCraft) whose APKs live on their own upstream GitHub Releases.
    ext_release_cache: dict[str, dict[str, Any] | None] = {}
    for app_id, app, ext_repo, asset_glob in external_release_specs(catalog, matched_ids):
        if ext_repo not in ext_release_cache:
            try:
                log(f"Fetching external release metadata: {ext_repo}")
                ext_release_cache[ext_repo] = load_release(ext_repo, None, token)
            except Exception as exc:
                log(f"  warning: could not load latest release for {ext_repo}: {exc}")
                ext_release_cache[ext_repo] = None
        ext_release = ext_release_cache[ext_repo]
        if not ext_release:
            continue
        ext_tag = ext_release.get("tag_name") or "latest"
        ext_matches = [
            asset for asset in (ext_release.get("assets") or [])
            if (asset.get("name") or "").lower().endswith(".apk")
            and fnmatch.fnmatch(asset.get("name") or "", asset_glob)
        ]
        if not ext_matches:
            log(f"  warning: no asset matching {asset_glob!r} in {ext_repo}@{ext_tag} for {app_id}")
            continue
        for asset in ext_matches:
            matched.append((asset, app_id, app, ext_repo, ext_tag, ext_release))

    aapt2 = find_android_tool("aapt2", args.aapt2)
    apksigner = find_android_tool("apksigner", args.apksigner)
    entries: list[dict[str, Any]] = []
    with tempfile.TemporaryDirectory(prefix="android-anything-apk-inspect-") as tmp:
        tmp_dir = Path(tmp)
        for index, (asset, app_id, app, source_repo, source_tag, source_release) in enumerate(matched, start=1):
            filename = asset.get("name") or f"{app_id}.apk"
            log(f"[{index}/{len(matched)}] {filename} ({source_repo}@{source_tag})")
            expected_size = asset.get("size")
            local_apk = tmp_dir / f"{app_id}.apk"
            local_apk.unlink(missing_ok=True)
            try:
                download_asset(asset["browser_download_url"], local_apk, expected_size)
                sha256, size = sha256_file(local_apk)
                if expected_size is not None and size != expected_size:
                    raise RuntimeError(f"{filename}: downloaded size {size} != expected {expected_size}")
                apk_info = inspect_apk(local_apk, aapt2, apksigner)
            except Exception as exc:
                if source_repo != args.github_repo:
                    log(f"  warning: skipping external app {app_id} ({filename}): {exc}")
                    local_apk.unlink(missing_ok=True)
                    continue
                raise
            log(
                f"  {apk_info.package_name} {apk_info.version_name} "
                f"(versionCode {apk_info.version_code}, {size / (1024 * 1024):.1f} MB)"
            )
            local_apk.unlink(missing_ok=True)

            app_metadata = {key: value for key, value in app.items() if key != "_section"}
            # Copy icon into the standard F-Droid package directory and the plain icons/ dir.
            icon_name, icon_source = copy_icon(repo_dir, icons_dir, app_id, app_metadata)
            icon_rel_path = ""
            if icon_source:
                package_dir = repo_dir / apk_info.package_name / "en-US"
                package_dir.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(icon_source, package_dir / icon_name)
                icons_out = repo_dir / "icons"
                icons_out.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(icon_source, icons_out / f"{safe_filename(app_id)}.png")
                icon_rel_path = f"icons/{safe_filename(app_id)}.png"
            entries.append({
                "id": app_id,
                "metadata": app_metadata,
                "apk": apk_info,
                "asset": asset,
                "sha256": sha256,
                "size": size,
                "section": app["_section"],
                "about": abouts.get(app_id),
                "icon_name": icon_name,
                "icon_rel_path": icon_rel_path,
                "source_repo": source_repo,
                "source_tag": source_tag,
                "source_release": source_release,
            })

    # Launcher icon at repo root for the repo's own icon field.
    launcher_icon = icons_dir / "launcher.png"
    if launcher_icon.is_file():
        shutil.copyfile(launcher_icon, repo_dir / "icon.png")

    index_data = build_index_data(
        tag=tag,
        repo_url=repo_url,
        github_repo=args.github_repo,
        release=release,
        entries=entries,
        timestamp_ms=timestamp_ms,
    )

    keystore = args.keystore or os.environ.get("FDROID_KEYSTORE")
    storepass = args.keystore_password or os.environ.get("FDROID_KEYSTORE_PASSWORD")
    alias = args.key_alias or os.environ.get("FDROID_KEY_ALIAS")
    keypass = args.key_password or os.environ.get("FDROID_KEY_PASSWORD") or storepass
    write_index_jar(
        index_data,
        repo_dir,
        keystore=keystore,
        storepass=storepass,
        keypass=keypass,
        alias=alias,
        allow_unsigned=args.allow_unsigned,
    )
    fingerprint = (args.fingerprint or os.environ.get("FDROID_REPO_FINGERPRINT") or "").replace(":", "").upper()
    if not fingerprint and keystore and storepass and alias:
        try:
            fingerprint = read_keystore_fingerprint(keystore, storepass, alias)
        except Exception as exc:
            log(f"  warning: could not read signing key fingerprint: {exc}")
    write_landing_page(
        repo_dir,
        repo_url=repo_url,
        fingerprint=fingerprint,
        tag=tag,
        entries=entries,
    )
    (repo_dir / "fingerprint.txt").write_text((fingerprint + "\n") if fingerprint else "", encoding="utf-8")
    log(f"Generated F-Droid repo for {tag}: {len({e['apk'].package_name for e in entries})} apps ({len(entries)} APK assets) -> {repo_dir}")
    if fingerprint:
        log(f"Repository signing certificate SHA-256: {fingerprint}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo-dir", required=True, help="Output directory for repo files")
    parser.add_argument("--catalog", default=str(DEFAULT_CATALOG))
    parser.add_argument("--about", default=str(DEFAULT_ABOUT))
    parser.add_argument("--icons", default=str(DEFAULT_ICONS))
    parser.add_argument("--tag", default="", help="Release tag (defaults to latest release)")
    parser.add_argument("--repo-url", default="")
    parser.add_argument("--github-repo", default=DEFAULT_GITHUB_REPO)
    parser.add_argument("--github-token", default="")
    parser.add_argument("--keystore", default="")
    parser.add_argument("--keystore-password", default="")
    parser.add_argument("--key-alias", default="")
    parser.add_argument("--key-password", default="")
    parser.add_argument("--fingerprint", default="")
    parser.add_argument("--aapt2", default="")
    parser.add_argument("--apksigner", default="")
    parser.add_argument(
        "--allow-unsigned",
        action="store_true",
        help="Only for local development; never publish an unsigned repository index",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return generate(args)
    except Exception as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
