//! The app catalog the Android launcher installs from.
//!
//! Generated from app-catalog.json by generate-catalog.sh. Do not edit by hand.
//!
//! Every Craft App that has an Android build, plus the community apps the builder ports,
//! in one static list. Text here is English; the UI translates each tagline by app id and
//! falls back to this when it has none.
//!
//! Android APKs come from GitHub releases. Most apps come from the ArtCraft builder's
//! shared release (`MostafaXS1/artcraft-android`) as `<app-id>-<version>.apk`. An app can instead name
//! its own repository and the file to look for in its latest release (see
//! `app-catalog.json` and `release_source_for`).

use artcraft_launcher_core::catalog::{AppKind, CraftApp, ARTCRAFT_TEAM_ID};
use artcraft_launcher_core::release::{Asset, Release};
use artcraft_launcher_core::version::Version;

/// The community-app suite: who publishes it and its own website.
pub const COMMUNITY: AppKind = AppKind::Community;

/// Where one app's Android APK comes from.
///
/// `asset_pattern` is `None` for the shared builder release, whose files are named
/// `<app-id>-<version>.apk`; otherwise it is a glob against the external release's assets.
#[derive(Clone, Copy, Debug)]
pub struct ReleaseSource {
    pub repo: &'static str,
    pub asset_pattern: Option<&'static str>,
}

const fn str_eq(a: &str, b: &str) -> bool {
    let a = a.as_bytes();
    let b = b.as_bytes();
    if a.len() != b.len() {
        return false;
    }
    let mut i = 0;
    while i < a.len() {
        if a[i] != b[i] {
            return false;
        }
        i += 1;
    }
    true
}

const fn category_for_id(id: &str) -> artcraft_launcher_core::catalog::AppCategory {
    use artcraft_launcher_core::catalog::AppCategory;
    if str_eq(id, "photocraft") || str_eq(id, "lightcraft") || str_eq(id, "paintcraft") || str_eq(id, "pixelcraft") {
        AppCategory::ImageEditing
    } else if str_eq(id, "filmcraft")
        || str_eq(id, "effectcraft")
        || str_eq(id, "anicraft")
        || str_eq(id, "picassosuite")
        || str_eq(id, "capcraft")
        || str_eq(id, "concat")
        || str_eq(id, "humanmotioncraft")
    {
        AppCategory::VideoEditing
    } else if str_eq(id, "vectorcraft") || str_eq(id, "tracedraw") || str_eq(id, "procraft") {
        AppCategory::Illustration
    } else if str_eq(id, "designcraft")
        || str_eq(id, "figcraft")
        || str_eq(id, "diagramcraft")
        || str_eq(id, "papercraft")
        || str_eq(id, "pcbcraft")
    {
        AppCategory::Design
    } else if str_eq(id, "soundcraft") || str_eq(id, "prowave") || str_eq(id, "transit") {
        AppCategory::Audio
    } else if str_eq(id, "cadcraft")
        || str_eq(id, "materialcraft")
        || str_eq(id, "texturecraft")
        || str_eq(id, "subcraft")
        || str_eq(id, "solidcraft")
        || str_eq(id, "bimcraft")
        || str_eq(id, "shapecraft")
        || str_eq(id, "clothcraft")
        || str_eq(id, "mapcraft")
        || str_eq(id, "earthcraft")
        || str_eq(id, "fieldcraft")
    {
        AppCategory::ThreeDCad
    } else if str_eq(id, "coiman-tablet") || str_eq(id, "coiman-mobile") || str_eq(id, "rscode") || str_eq(id, "ferrite") {
        AppCategory::Developer
    } else {
        AppCategory::Productivity
    }
}

/// One community app. `repo` is the app's own repository for the card's links; the
/// release lookup may come from a different repository (`release_source_for`).
#[allow(clippy::too_many_arguments)] // one flat, declarative table row
const fn community(
    id: &'static str,
    name: &'static str,
    tagline: &'static str,
    color: [u8; 3],
    repo: &'static str,
    publisher: &'static str,
    site: Option<&'static str>,
    bundle: Option<&'static str>,
    discord: Option<&'static str>,
) -> CraftApp {
    CraftApp {
        id,
        name,
        tagline,
        color,
        ink_light: [color[0] / 2, color[1] / 2, color[2] / 2],
        ink_dark: [
            color[0].saturating_add((255 - color[0]) / 2),
            color[1].saturating_add((255 - color[1]) / 2),
            color[2].saturating_add((255 - color[2]) / 2),
        ],
        repo,
        former_ids: &[],
        former_names: &[],
        kind: COMMUNITY,
        category: category_for_id(id),
        publisher,
        msi_publisher: None,
        bundle,
        former_bundles: &[],
        site,
        discord,
        mac_team: None,
    }
}

/// One official ArtCraft app.
const fn official(
    id: &'static str,
    name: &'static str,
    tagline: &'static str,
    color: [u8; 3],
    repo: &'static str,
    discord: Option<&'static str>,
) -> CraftApp {
    CraftApp {
        id,
        name,
        tagline,
        color,
        ink_light: [color[0] / 2, color[1] / 2, color[2] / 2],
        ink_dark: [
            color[0].saturating_add((255 - color[0]) / 2),
            color[1].saturating_add((255 - color[1]) / 2),
            color[2].saturating_add((255 - color[2]) / 2),
        ],
        repo,
        former_ids: &[],
        former_names: &[],
        kind: AppKind::Official,
        category: category_for_id(id),
        publisher: "ArtCraft",
        msi_publisher: None,
        bundle: None,
        former_bundles: &[],
        site: None,
        discord,
        mac_team: Some(ARTCRAFT_TEAM_ID),
    }
}

/// Apps whose APK is not in the shared builder release: app id -> release source.
static RELEASE_OVERRIDES: &[(&str, ReleaseSource)] = &[
    ("rustgis", ReleaseSource { repo: "opengeos/RustGIS", asset_pattern: Some("RustGIS-*-android-arm64.apk") }),
    ("keydeck", ReleaseSource { repo: "bramble-apps/bramble-office", asset_pattern: Some("Keydeck*apk") }),
    ("values", ReleaseSource { repo: "bramble-apps/bramble-office", asset_pattern: Some("Values*apk") }),
    ("letters", ReleaseSource { repo: "bramble-apps/bramble-office", asset_pattern: Some("Letters*apk") }),
    ("procraft", ReleaseSource { repo: "bearcraft-studios/procraft", asset_pattern: Some("procraft-*-android-arm64.apk") }),
    ("capcraft", ReleaseSource { repo: "bearcraft-studios/capcraft-android", asset_pattern: Some("capcraft-android-*.apk") }),
    ("concat", ReleaseSource { repo: "jub0t/Concat", asset_pattern: Some("Concat-*-android-arm64.apk") }),
    ("shapecraft", ReleaseSource { repo: "jackharvest/shapecraft", asset_pattern: Some("shapecraft-*-android-arm64.apk") }),
];

/// The Android suite, in the order getartcraft.com lists the official apps, then the
/// community apps. Every entry must have an icon in `ui-egui`'s `app_icon_png`.
pub static SUITE_ANDROID: [CraftApp; 47] = [
    official("photocraft", "PhotoCraft", "Image editing", [47, 123, 245], "storytold/photocraft", Some("https://discord.gg/artcraft")),
    official("vectorcraft", "VectorCraft", "Vector illustration", [232, 87, 63], "storytold/vectorcraft", Some("https://discord.gg/artcraft")),
    official("filmcraft", "FilmCraft", "Video editing, color and sound", [139, 92, 246], "storytold/filmcraft", Some("https://discord.gg/artcraft")),
    official("lightcraft", "LightCraft", "Photo library and raw development", [242, 165, 22], "storytold/lightcraft", Some("https://discord.gg/artcraft")),
    official("pdfcraft", "PdfCraft", "Reading, organizing and protecting PDFs", [232, 32, 79], "storytold/pdfcraft", Some("https://discord.gg/artcraft")),
    official("effectcraft", "EffectCraft", "Image effects and filters", [224, 54, 143], "storytold/effectcraft", Some("https://discord.gg/artcraft")),
    official("designcraft", "DesignCraft", "Graphic design and layout", [123, 181, 28], "storytold/designcraft", Some("https://discord.gg/artcraft")),
    official("figcraft", "FigCraft", "Diagramming and whiteboarding", [2, 218, 150], "storytold/figcraft", Some("https://discord.gg/artcraft")),
    official("wordcraft", "WordCraft", "Writing and word processing", [63, 95, 224], "storytold/wordcraft", Some("https://discord.gg/artcraft")),
    official("soundcraft", "SoundCraft", "Audio recording and editing", [31, 165, 201], "storytold/soundcraft", Some("https://discord.gg/artcraft")),
    official("deckcraft", "DeckCraft", "Presentations and slide decks", [240, 122, 30], "storytold/deckcraft", Some("https://discord.gg/artcraft")),
    official("cadcraft", "CadCraft", "2D and 3D CAD drawings", [62, 166, 232], "storytold/cadcraft", Some("https://discord.gg/artcraft")),
    official("gridcraft", "GridCraft", "Spreadsheets and tables", [31, 157, 85], "storytold/gridcraft", Some("https://discord.gg/artcraft")),
    official("materialcraft", "MaterialCraft", "Materials and textures for 3D work", [23, 138, 156], "storytold/materialcraft", Some("https://discord.gg/artcraft")),
    official("texturecraft", "TextureCraft", "3D texture painting", [194, 103, 43], "storytold/texturecraft", Some("https://discord.gg/artcraft")),
    official("anicraft", "AniCraft", "Frame-by-frame 2D animation", [223, 202, 0], "storytold/anicraft", Some("https://discord.gg/artcraft")),
    official("notecraft", "NoteCraft", "Notebooks and notes on local files", [157, 40, 255], "AlienTechSoftware/notecraft", Some("https://discord.gg/artcraft")),
    community(
        "subcraft",
        "SubCraft",
        "3D texture painting on models",
        [255, 134, 26],
        "Aalzard/subcraft",
        "Aalzard",
        None,
        None,
        None,
    ),
    community(
        "solidcraft",
        "SolidCraft",
        "Parametric 3D CAD",
        [70, 161, 251],
        "tangency-labs/solidcraft",
        "Tangency Labs",
        Some("https://solidcraft.io"),
        Some("io.tangencylabs.solidcraft"),
        Some("https://discord.gg/FtU4NQNVDH"),
    ),
    community(
        "bimcraft",
        "BIMCraft",
        "Building information modeling",
        [86, 157, 126],
        "IPedrax/BIMCraft",
        "IPedrax",
        None,
        None,
        None,
    ),
    community(
        "capsulecraft",
        "CapsuleCraft",
        "Notes as plain .eml files",
        [26, 169, 251],
        "kostyk348/CapsuleCraft",
        "kostyk348",
        None,
        None,
        None,
    ),
    community(
        "diagramcraft",
        "DiagramCraft",
        "Visio-style diagrams and stencils",
        [255, 201, 62],
        "baradhili/DiagramCraft",
        "baradhili",
        None,
        None,
        None,
    ),
    community(
        "earthcraft",
        "EarthCraft",
        "3D globe explorer",
        [18, 216, 208],
        "therichronicles/EarthCraft",
        "therichronicles",
        None,
        None,
        None,
    ),
    community(
        "humanmotioncraft",
        "HumanMotionCraft",
        "Humanoid pose and animation",
        [250, 123, 61],
        "YalKouassi/HumanMotionCraft",
        "YalKouassi",
        None,
        None,
        None,
    ),
    community(
        "mapcraft",
        "MapCraft",
        "Brush-based level editor",
        [248, 144, 40],
        "bearlikelion/MapCraft",
        "bearlikelion",
        Some("https://mapcraft.site"),
        None,
        None,
    ),
    community(
        "paintcraft",
        "PaintCraft",
        "Painting and image editing",
        [255, 146, 25],
        "replicraft/PaintCraft",
        "replicraft",
        None,
        None,
        None,
    ),
    community(
        "picassosuite",
        "PicassoSuite",
        "Video editing on Resolve-style pages",
        [26, 175, 255],
        "fabox-os/Picasso-Suite",
        "fabox",
        Some("https://fabox-os.github.io/Picasso-Suite/"),
        None,
        Some("https://discord.gg/zuMqg3nVnX"),
    ),
    community(
        "prowave",
        "ProWave",
        "Music production and DAW",
        [26, 230, 252],
        "fabox-os/Pro-Wave",
        "fabox",
        Some("https://fabox-os.github.io/Pro-Wave/"),
        None,
        Some("https://discord.gg/zuMqg3nVnX"),
    ),
    community(
        "rustgis",
        "RustGIS",
        "Geospatial maps and analysis",
        [184, 74, 44],
        "opengeos/RustGIS",
        "opengeos",
        Some("https://rustgis.app"),
        Some("org.rustgis.mobile"),
        None,
    ),
    community(
        "tracedraw",
        "TraceDraw",
        "Vector illustration and print",
        [83, 198, 255],
        "tracedraw/tracedraw",
        "TraceDraw",
        Some("https://tracedraw.github.io/tracedraw/"),
        None,
        None,
    ),
    community(
        "transit",
        "Transit",
        "Digital audio workstation",
        [79, 186, 252],
        "transit-audio/transit",
        "transit-audio",
        Some("https://transit-audio.com/"),
        None,
        Some("https://discord.gg/7PPUBZqA66"),
    ),
    community(
        "coiman-tablet",
        "Coiman IDE Tablet",
        "Code editor with language servers and Git",
        [47, 140, 255],
        "ManuelCoimbra/coiman-ide",
        "ManuelCoimbra",
        None,
        None,
        None,
    ),
    community(
        "coiman-mobile",
        "Coiman IDE Mobile",
        "Code editor with language servers and Git, phone UI",
        [47, 140, 255],
        "ManuelCoimbra/coiman-ide",
        "ManuelCoimbra",
        None,
        None,
        None,
    ),
    community(
        "rscode",
        "RSCode",
        "VS Code, rebuilt in Rust",
        [39, 174, 96],
        "rokartur/rscode",
        "rokartur",
        None,
        None,
        None,
    ),
    community(
        "keydeck",
        "Keydeck",
        "Presentations: Keynote and PowerPoint files",
        [194, 48, 106],
        "bramble-apps/bramble-office",
        "Bramble Apps",
        Some("https://bramble-apps.github.io"),
        None,
        None,
    ),
    community(
        "values",
        "Values",
        "Spreadsheets: Numbers and Excel files",
        [142, 58, 138],
        "bramble-apps/bramble-office",
        "Bramble Apps",
        Some("https://bramble-apps.github.io"),
        None,
        None,
    ),
    community(
        "letters",
        "Letters",
        "Word processing and page layout",
        [90, 127, 60],
        "bramble-apps/bramble-office",
        "Bramble Apps",
        Some("https://bramble-apps.github.io"),
        None,
        None,
    ),
    community(
        "procraft",
        "ProCraft",
        "Digital painting and illustration with pressure-sensitive brushes, layers and animation",
        [255, 163, 55],
        "bearcraft-studios/procraft",
        "Bearinmind",
        None,
        None,
        Some("https://discord.gg/gypGes3Uca"),
    ),
    community(
        "capcraft",
        "CapCraft",
        "Mobile video editing with filters, effects, transitions and captions",
        [25, 25, 25],
        "bearcraft-studios/capcraft-android",
        "Bearinmind",
        None,
        None,
        None,
    ),
    community(
        "concat",
        "Concat",
        "Local-first video editor, scriptable through JSON-RPC",
        [5, 104, 253],
        "jub0t/Concat",
        "jub0t",
        Some("https://concat.standalones.org"),
        None,
        Some("https://discord.gg/DVuPfpXfqP"),
    ),
    community(
        "shapecraft",
        "ShapeCraft",
        "Direct-modeling CAD for STEP, IGES, STL, OBJ and .shapr files",
        [77, 133, 251],
        "jackharvest/shapecraft",
        "jackharvest",
        Some("https://jackharvest.com/shapecraft/"),
        None,
        Some("https://discord.gg/qHW22aC8Rn"),
    ),
    community(
        "pcbcraft",
        "PCBCraft",
        "Printed circuit board design and layout",
        [24, 138, 68],
        "tangency-labs/pcbcraft",
        "Tangency Labs",
        Some("https://github.com/tangency-labs/pcbcraft"),
        Some("io.tangencylabs.pcbcraft"),
        None,
    ),
    community(
        "fieldcraft",
        "FieldCraft",
        "Finite element analysis and physics simulation",
        [38, 110, 215],
        "tangency-labs/fieldcraft",
        "Tangency Labs",
        Some("https://github.com/tangency-labs/fieldcraft"),
        Some("io.tangencylabs.fieldcraft"),
        None,
    ),
    community(
        "papercraft",
        "PaperCraft",
        "A local design canvas built in Rust and egui",
        [234, 76, 137],
        "slyim/papercraft",
        "slyim",
        Some("https://github.com/slyim/papercraft"),
        Some("com.artcraft.papercraft"),
        None,
    ),
    community(
        "ferrite",
        "Ferrite",
        "Fast, lightweight text editor for Markdown and JSON",
        [249, 115, 22],
        "OlaProeis/Ferrite",
        "OlaProeis",
        Some("https://github.com/OlaProeis/Ferrite"),
        Some("com.artcraft.ferrite"),
        None,
    ),
    community(
        "pixelcraft",
        "PixelCraft",
        "Fast, native pixel art editor and animator",
        [86, 201, 184],
        "asad-albadi/PixelCraft",
        "Asad",
        Some("https://github.com/asad-albadi/PixelCraft"),
        Some("com.artcraft.pixelcraft"),
        None,
    ),
    community(
        "clothcraft",
        "ClothCraft",
        "Native garment editor and CPU FEM drape simulation",
        [30, 136, 229],
        "erythrofr/ClothCraft",
        "erythrofr",
        Some("https://github.com/erythrofr/ClothCraft"),
        Some("com.artcraft.clothcraft"),
        None,
    ),
];

/// An app by id, from the Android suite.
pub fn app_by_id(id: &str) -> Option<&'static CraftApp> {
    SUITE_ANDROID.iter().find(|a| a.id == id)
}

/// The shared repository most Android APKs come from.
pub const ANDROID_REPO: &str = "MostafaXS1/artcraft-android";

/// Where this app's APK comes from. Apps without an override use the shared release.
pub fn release_source_for(app: &CraftApp) -> ReleaseSource {
    RELEASE_OVERRIDES
        .iter()
        .find(|(id, _)| *id == app.id)
        .map_or(ReleaseSource { repo: ANDROID_REPO, asset_pattern: None }, |(_, source)| *source)
}

/// The Android package the app's APK installs as. Defaults to `com.artcraft.<id>`;
/// `app-catalog.json` can override it for apps that already ship under another id.
pub fn package_for(app_id: &str) -> String {
    match app_id {
        "rustgis" => "org.rustgis.mobile".to_string(),
        "tracedraw" => "dev.tracedraw.app".to_string(),
        "coiman-tablet" => "com.artcraft.coimantablet".to_string(),
        "coiman-mobile" => "com.artcraft.coimanmobile".to_string(),
        "rscode" => "com.artcraft.rscode".to_string(),
        "keydeck" => "app.bramble.keydeck".to_string(),
        "values" => "app.bramble.values".to_string(),
        "letters" => "app.bramble.letters".to_string(),
        "procraft" => "io.github.artcraftandroid.procraft".to_string(),
        "capcraft" => "io.github.artcraftandroid.capcraft".to_string(),
        "concat" => "app.concat.editor".to_string(),
        "shapecraft" => "com.jackharvest.shapecraft".to_string(),
        _ => format!("com.artcraft.{app_id}"),
    }
}

/// Matches a release asset name against a simple glob (`*` matches any run of characters,
/// `?` one character). Used by `app-catalog.json`'s `release.asset`.
pub fn asset_matches(pattern: &str, name: &str) -> bool {
    let pattern: Vec<char> = pattern.chars().flat_map(char::to_lowercase).collect();
    let name: Vec<char> = name.chars().flat_map(char::to_lowercase).collect();
    let (mut pi, mut ni) = (0, 0);
    let (mut star, mut resume) = (None, 0);
    while ni < name.len() {
        if pi < pattern.len() && (pattern[pi] == '?' || pattern[pi] == name[ni]) {
            pi += 1;
            ni += 1;
        } else if pi < pattern.len() && pattern[pi] == '*' {
            star = Some(pi);
            pi += 1;
            resume = ni;
        } else if let Some(s) = star {
            pi = s + 1;
            resume += 1;
            ni = resume;
        } else {
            return false;
        }
    }
    pattern[pi..].iter().all(|c| *c == '*')
}

/// Strips trailing packaging tokens that are not part of the version:
/// `0.0.6-beta-android-arm64` → `0.0.6-beta`. Without this, a file name whose suffix happens to
/// be valid pre-release (`beta-android-arm64`) compares newer than the same version installed
/// from the release, so the launcher keeps offering the update that is already in place.
fn strip_packaging_suffix(rest: &str) -> &str {
    let mut s = rest;
    loop {
        let Some((prefix, token)) = s.rsplit_once('-') else { break };
        if is_packaging_token(token) {
            s = prefix;
            continue;
        }
        break;
    }
    s
}

fn is_packaging_token(token: &str) -> bool {
    let t = token.to_ascii_lowercase();
    matches!(
        t.as_str(),
        "android" | "arm64" | "arm32" | "armv6" | "armv7" | "armv8a" | "armeabi" | "aarch64"
            | "x86" | "x86_64" | "x64" | "amd64" | "i386" | "i686"
            | "v7a" | "v8a" | "v9a" | "mips" | "riscv64"
            | "universal" | "binary"
    )
}

/// Reads `<app-id>-<version>.apk` (the builder's shared-release naming): the app it belongs
/// to and its version. `None` for anything else (checksums, other suffixes, unknown apps).
pub fn parse_apk_name(name: &str) -> Option<(&'static str, Version)> {
    let base = name.strip_suffix(".apk")?;
    // Longest id first, so an id that is a prefix of another can never win.
    let mut ids: Vec<&'static str> = SUITE_ANDROID.iter().map(|a| a.id).collect();
    ids.sort_by_key(|id| std::cmp::Reverse(id.len()));
    for id in ids {
        let Some(rest) = base.strip_prefix(id).and_then(|rest| rest.strip_prefix('-')) else { continue };
        if !rest.starts_with(|c: char| c.is_ascii_digit()) {
            continue;
        }
        // The version may be followed by architecture tokens (`0.20.2-android-arm64-v8a`): those
        // are stripped from the end first, so the remainder keeps any pre-release suffix whole
        // (`0.0.6-beta`). `0.0.6-beta-android-arm64` must compare equal to the installed
        // `0.0.6-beta`, or the launcher would offer the same update forever.
        let parts: Vec<&str> = strip_packaging_suffix(rest).split('-').collect();
        for n in (1..=parts.len()).rev() {
            if let Some(version) = artcraft_launcher_core::version::parse(&parts[..n].join("-")) {
                return Some((id, version));
            }
        }
    }
    None
}

/// Builds the per-app `Release` the UI shows: the asset found in the GitHub release, with a
/// normalized name `<app>-<version>-android-aarch64.apk` so the download path is stable.
///
/// Shared-release assets carry their version in the file name; external releases (Keydeck,
/// Values, ...) don't, so the release tag's version is the fallback.
pub fn android_release(
    app: &CraftApp,
    tag: &str,
    version: Option<Version>,
    published_at: Option<i64>,
    html_url: String,
    notes: String,
    asset: Asset,
) -> Release {
    let version = asset
        .name
        .strip_suffix(".apk")
        .and_then(|s| s.strip_prefix(&format!("{}-", app.id)))
        .and_then(|s| artcraft_launcher_core::version::parse(strip_packaging_suffix(s)))
        .or(version);
    let version_str = version.as_ref().map(ToString::to_string).unwrap_or_else(|| tag.trim_start_matches('v').to_string());
    Release {
        tag: tag.to_string(),
        version,
        name: format!("{} {}", app.name, version_str),
        published_at,
        html_url,
        notes,
        prerelease: false,
        assets: vec![Asset {
            name: format!("{}-{}-android-aarch64.apk", app.id, version_str),
            url: asset.url,
            size: asset.size,
            sha256: asset.sha256,
        }],
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn suite_has_apps_with_unique_ids() {
        let mut ids: Vec<_> = SUITE_ANDROID.iter().map(|a| a.id).collect();
        ids.sort_unstable();
        ids.dedup();
        assert_eq!(ids.len(), SUITE_ANDROID.len());
    }

    #[test]
    fn packages_use_their_catalog_override() {
        assert_eq!(package_for("photocraft"), "com.artcraft.photocraft");
        assert_eq!(package_for("tracedraw"), "dev.tracedraw.app");
        assert_eq!(package_for("keydeck"), "app.bramble.keydeck");
        assert_eq!(package_for("values"), "app.bramble.values");
        assert_eq!(package_for("letters"), "app.bramble.letters");
    }

    #[test]
    fn asset_patterns_match_the_release_files() {
        assert!(asset_matches("Keydeck*apk", "Keydeck-android.apk"));
        assert!(asset_matches("Keydeck*apk", "keydeck-ANDROID.APK"));
        assert!(asset_matches("Bramble*apk", "Bramble-Notes-android.apk"));
        assert!(asset_matches("Values*apk", "Values-android.apk"));
        assert!(!asset_matches("Values*apk", "Keydeck-android.apk"));
        assert!(!asset_matches("Keydeck*apk", "Keydeck-x86_64.AppImage"));
        assert!(asset_matches("*-android.apk", "Keydeck-android.apk"));
    }

    #[test]
    fn packaging_suffixes_are_not_part_of_the_version() {
        let procraft = app_by_id("procraft").unwrap();
        let asset = Asset {
            name: "procraft-0.0.6-beta-android-arm64.apk".to_string(),
            url: "https://example.com/procraft-0.0.6-beta-android-arm64.apk".to_string(),
            size: 100,
            sha256: Some("sha256:deadbeef".to_string()),
        };
        let release = android_release(procraft, "v0.0.6-beta", None, None, "https://github.com/...".to_string(), "".to_string(), asset);
        assert_eq!(release.version.as_ref().map(ToString::to_string).as_deref(), Some("0.0.6-beta"));

        assert_eq!(parse_apk_name("procraft-0.0.6-beta-android-arm64.apk"), Some(("procraft", artcraft_launcher_core::version::parse("0.0.6-beta").unwrap())));
        assert_eq!(parse_apk_name("anicraft-0.2.1-android-arm64-v8a.apk"), Some(("anicraft", artcraft_launcher_core::version::parse("0.2.1").unwrap())));
        assert_eq!(parse_apk_name("anicraft-0.2.1.apk"), Some(("anicraft", artcraft_launcher_core::version::parse("0.2.1").unwrap())));
    }

    #[test]
    fn android_release_normalizes_the_asset_name() {
        let app = app_by_id("photocraft").unwrap();
        let asset = Asset {
            name: "photocraft-0.20.2.apk".to_string(),
            url: "https://example.com/photocraft-0.20.2.apk".to_string(),
            size: 100,
            sha256: Some("sha256:deadbeef".to_string()),
        };
        let version = artcraft_launcher_core::version::parse("0.20.2");
        let release = android_release(app, "v0.20.2", version, Some(1234567890), "https://github.com/...".to_string(), "".to_string(), asset);
        assert_eq!(release.assets[0].name, "photocraft-0.20.2-android-aarch64.apk");
        assert_eq!(release.version.unwrap().to_string(), "0.20.2");
    }

    #[test]
    fn external_release_uses_the_tag_version() {
        let app = app_by_id("keydeck").unwrap();
        let asset = Asset {
            name: "Keydeck-android.apk".to_string(),
            url: "https://example.com/Keydeck-android.apk".to_string(),
            size: 100,
            sha256: Some("sha256:deadbeef".to_string()),
        };
        let version = artcraft_launcher_core::version::parse("v0.5.1");
        let release = android_release(app, "v0.5.1", version, None, "https://github.com/...".to_string(), "".to_string(), asset);
        assert_eq!(release.assets[0].name, "keydeck-0.5.1-android-aarch64.apk");
        assert_eq!(release.version.unwrap().to_string(), "0.5.1");
    }

    #[test]
    fn release_sources_are_read_from_the_catalog() {
        let keydeck = release_source_for(app_by_id("keydeck").unwrap());
        assert_eq!(keydeck.repo, "bramble-apps/bramble-office");
        assert_eq!(keydeck.asset_pattern, Some("Keydeck*apk"));
        let photocraft = release_source_for(app_by_id("photocraft").unwrap());
        assert_eq!(photocraft.repo, ANDROID_REPO);
        assert_eq!(photocraft.asset_pattern, None);
        // These repos were renamed on GitHub (artcraft-android/* 301s to bearcraft-studios/*):
        // the release lookup validates download URLs against the catalog repo's prefix, so the
        // old name would drop every asset and leave the app uninstallable.
        assert_eq!(release_source_for(app_by_id("procraft").unwrap()).repo, "bearcraft-studios/procraft");
        assert_eq!(release_source_for(app_by_id("capcraft").unwrap()).repo, "bearcraft-studios/capcraft-android");
    }

    #[test]
    fn apk_names_match_the_suite() {
        for app in &SUITE_ANDROID {
            let asset_name = format!("{}-1.0.0.apk", app.id);
            let parsed = parse_apk_name(&asset_name);
            assert!(parsed.is_some(), "failed to parse {asset_name}");
            assert_eq!(parsed.unwrap().0, app.id);
        }
    }
}

