#!/usr/bin/env python3
"""Settings search typing lag fixes, applied to the RSCode checkout before the Android build.

The search ran on every 200ms pause and rebuilt the whole Settings model
(registered_groups + Model::new deep-cloning every setting schema + inspect_setting for
every setting), then searched with four regex compilations per setting, an O(n^2)
model.index_of lookup per setting and ICU normalization per match attempt. On a phone
that froze typing for hundreds of milliseconds. This patch:
  * keeps the groups/model/inspections when only the query text changes (only a changed
    `@lang:` filter needs new inspections);
  * gives Model an O(1) key index;
  * compiles the query regexes once and implements key_to_label without regexes;
  * precomputes query words/alphanumeric/lowercase once per search;
  * makes toc_rows member checks O(1);
  * adds ASCII fast paths to filters (normalization, substring matching).
"""
from pathlib import Path
import sys

root = Path(sys.argv[1])
editor_path = root / "native/crates/app/src/settings_editor.rs"
filters_path = root / "native/crates/app/src/filters.rs"
view_path = root / "native/crates/app/src/workbench/settings_editor_view.rs"


def patch(path, old, new, marker):
    text = path.read_text()
    markers = marker if isinstance(marker, (tuple, list)) else (marker,)
    if any(item in text for item in markers):
        print(f"{path.name}: already patched ({markers[0]})")
        return
    count = text.count(old)
    if count != 1:
        raise SystemExit(f"anchor gone in {path}: {old[:80]!r} (count={count})")
    path.write_text(text.replace(old, new, 1))
    print(f"{path.name}: patched ({marker})")


# --------------------------------------------------------------------------------------------------
# settings_editor.rs
# --------------------------------------------------------------------------------------------------
patch(
    editor_path,
    '''pub struct Model {
    pub settings: Vec<Setting>,
    pub root: Group,
}''',
    '''pub struct Model {
    pub settings: Vec<Setting>,
    pub root: Group,
    index: HashMap<String, usize>,
}''',
    "pub struct Model {\n    pub settings: Vec<Setting>,\n    pub root: Group,\n    index:",
)
patch(
    editor_path,
    '''        Model { settings, root: Group { id: "root".into(), label: "root".into(), settings: Vec::new(), children } }
    }

    pub fn index_of(&self, key: &str) -> Option<usize> {
        self.settings.iter().position(|setting| setting.key == key)
    }''',
    '''        let index = settings.iter().enumerate().map(|(index, setting)| (setting.key.clone(), index)).collect();
        Model { settings, root: Group { id: "root".into(), label: "root".into(), settings: Vec::new(), children }, index }
    }

    pub fn index_of(&self, key: &str) -> Option<usize> {
        self.index.get(key).copied()
    }''',
    "(setting.key.clone(), index)",
)

patch(
    editor_path,
    '''pub fn parse_query(query: &str) -> ParsedQuery {
    let mut parsed = ParsedQuery::default();
    let tag = regex::Regex::new(r#"(^|\\s)@tag:("([^"]*)"|[^"]\\S*)"#).expect("valid");''',
    '''pub fn parse_query(query: &str) -> ParsedQuery {
    static TAG_PATTERN: LazyLock<regex::Regex> = LazyLock::new(|| regex::Regex::new(r#"(^|\\s)@tag:("([^"]*)"|[^"]\\S*)"#).expect("valid"));
    let mut parsed = ParsedQuery::default();
    let tag = &*TAG_PATTERN;''',
    "static TAG_PATTERN",
)
patch(
    editor_path,
    '''fn take_filter(query: &str, name: &str, parts: &mut Vec<String>) -> String {
    let pattern = regex::Regex::new(&format!(r#"(^|\\s)@{name}:("([^"]*)"|[^"]\\S*)?"#)).expect("valid");''',
    '''fn take_filter(query: &str, name: &str, parts: &mut Vec<String>) -> String {
    static EXT_PATTERN: LazyLock<regex::Regex> = LazyLock::new(|| regex::Regex::new(r#"(^|\\s)@ext:("([^"]*)"|[^"]\\S*)?"#).expect("valid"));
    static FEATURE_PATTERN: LazyLock<regex::Regex> = LazyLock::new(|| regex::Regex::new(r#"(^|\\s)@feature:("([^"]*)"|[^"]\\S*)?"#).expect("valid"));
    static ID_PATTERN: LazyLock<regex::Regex> = LazyLock::new(|| regex::Regex::new(r#"(^|\\s)@id:("([^"]*)"|[^"]\\S*)?"#).expect("valid"));
    static LANG_PATTERN: LazyLock<regex::Regex> = LazyLock::new(|| regex::Regex::new(r#"(^|\\s)@lang:("([^"]*)"|[^"]\\S*)?"#).expect("valid"));
    let pattern = match name {
        "ext" => &*EXT_PATTERN,
        "feature" => &*FEATURE_PATTERN,
        "id" => &*ID_PATTERN,
        "lang" => &*LANG_PATTERN,
        _ => return query.to_string(),
    };''',
    "static EXT_PATTERN",
)

old_find_matches = '''/// `SettingMatches._doFindMatchesInSetting`, reduced to the match type and key score. `value` is the setting's
/// current value, searched when it is a string.
pub fn find_matches(search: &str, setting: &Setting, value: Option<&Value>) -> (u32, usize) {
    use match_type::*;
    let mut matched = NONE;
    let mut key_score = 0;
    let key_words = key_to_label(&setting.key);
    let mut query_words: Vec<&str> = Vec::new();
    for word in search.split(' ') {
        if !query_words.contains(&word) {
            query_words.push(word);
        }
    }
    let key_matching = query_words.iter().filter(|word| matches_contiguous_words(word, &key_words).is_some_and(|matches| !matches.is_empty())).count();
    if key_matching == query_words.len() {
        matched |= ALL_WORDS_IN_SETTINGS_LABEL;
    } else if key_matching >= 2 {
        matched |= CONTIGUOUS_WORDS_IN_SETTINGS_LABEL;
        key_score = key_matching;
    }
    let search_alphanumeric = to_alphanumeric(search);
    let key_alphanumeric = to_alphanumeric(&setting.key);
    if matches_contiguous_sub_string(&search_alphanumeric, &key_alphanumeric).is_some_and(|matches| !matches.is_empty()) {
        matched |= CONTIGUOUS_QUERY_IN_SETTING_ID;
    }
    if matched == NONE {
        let key_matching = query_words.iter().filter(|word| matches_words(word, &key_words).is_some_and(|matches| !matches.is_empty())).count();
        if key_matching >= 2 || (key_matching == 1 && query_words.len() == 1) {
            matched |= NON_CONTIGUOUS_WORDS_IN_SETTINGS_LABEL;
            key_score = key_matching;
        } else if matches_sub_string(&search_alphanumeric, &key_alphanumeric).is_some_and(|matches| !matches.is_empty()) {
            matched |= NON_CONTIGUOUS_QUERY_IN_SETTING_ID;
        }
    }
    if !setting.overrides.is_empty() && matched != NONE {
        // A `[language]` setting only counts by its key, and sorts last.
        return (LANGUAGE_TAG_SETTING_MATCH, key_score);
    }
    // Every match type set so far comes with key ranges, so upstream's `matches.length === 0` never drops one.
    if matched < CONTIGUOUS_WORDS_IN_SETTINGS_LABEL {
        let keywords = setting.schema["keywords"].as_array().map(|keywords| keywords.iter().filter_map(Value::as_str).collect::<Vec<_>>().join(" "));
        let mut lines: Vec<&str> = setting.description.iter().map(String::as_str).collect();
        if let Some(keywords) = keywords.as_deref().filter(|_| setting.schema["keywords"].as_array().is_some_and(|keywords| !keywords.is_empty())) {
            lines.push(keywords);
        }
        let all_in_description = query_words.iter().all(|word| lines.iter().any(|line| matches_base_contiguous_sub_string(word, line).is_some_and(|matches| !matches.is_empty())));
        if all_in_description {
            matched |= DESCRIPTION_OR_VALUE_MATCH;
        }
        let enum_values: Vec<&str> = setting.schema["enum"].as_array().map(|values| values.iter().filter_map(Value::as_str).collect()).unwrap_or_default();
        let all_in = |text: &str| query_words.iter().all(|word| matches_contiguous_sub_string(word, text).is_some_and(|matches| !matches.is_empty()));
        if setting.enum_values.as_ref().is_some_and(|values| !values.is_empty()) {
            if enum_values.iter().any(|option| all_in(option)) {
                matched |= DESCRIPTION_OR_VALUE_MATCH;
            }
        } else if let Some(Value::String(value)) = value
            && all_in(value)
        {
            matched |= DESCRIPTION_OR_VALUE_MATCH;
        }
    }
    (matched, key_score)
}

/// `_keyToLabel`.
fn key_to_label(key: &str) -> String {
    let separators = regex::Regex::new(r"[-._]").expect("valid");
    let label = separators.replace_all(key, " ");
    let camel = regex::Regex::new(r"([a-z]+)([A-Z])").expect("valid");
    let label = camel.replace_all(&label, "$1 $2");
    let letters_digits = regex::Regex::new(r"([A-Za-z]+)(\\d+)").expect("valid");
    let label = letters_digits.replace_all(&label, "$1 $2");
    let digits_letters = regex::Regex::new(r"(\\d+)([A-Za-z]+)").expect("valid");
    digits_letters.replace_all(&label, "$1 $2").to_lowercase()
}'''

new_find_matches = '''/// The query-side values shared by every setting of one search.
struct SearchTerms {
    query_words: Vec<String>,
    search_alphanumeric: String,
    search_lower: String,
}

impl SearchTerms {
    fn new(search: &str) -> Self {
        let mut query_words: Vec<String> = Vec::new();
        for word in search.split(' ') {
            if !query_words.iter().any(|existing| existing.as_str() == word) {
                query_words.push(word.to_string());
            }
        }
        SearchTerms { query_words, search_alphanumeric: to_alphanumeric(search), search_lower: search.to_lowercase() }
    }
}

/// `SettingMatches._doFindMatchesInSetting`, reduced to the match type and key score. `value` is the setting's
/// current value, searched when it is a string.
pub fn find_matches(search: &str, setting: &Setting, value: Option<&Value>) -> (u32, usize) {
    find_matches_with(&SearchTerms::new(search), setting, value)
}

fn find_matches_with(terms: &SearchTerms, setting: &Setting, value: Option<&Value>) -> (u32, usize) {
    use match_type::*;
    let mut matched = NONE;
    let mut key_score = 0;
    let key_words = key_to_label(&setting.key);
    let query_words = &terms.query_words;
    let key_matching = query_words.iter().filter(|word| matches_contiguous_words(word, &key_words).is_some_and(|matches| !matches.is_empty())).count();
    if key_matching == query_words.len() {
        matched |= ALL_WORDS_IN_SETTINGS_LABEL;
    } else if key_matching >= 2 {
        matched |= CONTIGUOUS_WORDS_IN_SETTINGS_LABEL;
        key_score = key_matching;
    }
    let key_alphanumeric = to_alphanumeric(&setting.key);
    if matches_contiguous_sub_string(&terms.search_alphanumeric, &key_alphanumeric).is_some_and(|matches| !matches.is_empty()) {
        matched |= CONTIGUOUS_QUERY_IN_SETTING_ID;
    }
    if matched == NONE {
        let key_matching = query_words.iter().filter(|word| matches_words(word, &key_words).is_some_and(|matches| !matches.is_empty())).count();
        if key_matching >= 2 || (key_matching == 1 && query_words.len() == 1) {
            matched |= NON_CONTIGUOUS_WORDS_IN_SETTINGS_LABEL;
            key_score = key_matching;
        } else if matches_sub_string(&terms.search_alphanumeric, &key_alphanumeric).is_some_and(|matches| !matches.is_empty()) {
            matched |= NON_CONTIGUOUS_QUERY_IN_SETTING_ID;
        }
    }
    if !setting.overrides.is_empty() && matched != NONE {
        // A `[language]` setting only counts by its key, and sorts last.
        return (LANGUAGE_TAG_SETTING_MATCH, key_score);
    }
    // Every match type set so far comes with key ranges, so upstream's `matches.length === 0` never drops one.
    if matched < CONTIGUOUS_WORDS_IN_SETTINGS_LABEL {
        let keywords = setting.schema["keywords"].as_array().filter(|keywords| !keywords.is_empty());
        let joined_keywords = keywords.map(|keywords| keywords.iter().filter_map(Value::as_str).collect::<Vec<_>>().join(" "));
        let all_in_description = query_words.iter().all(|word| {
            setting.description.iter().any(|line| matches_base_contiguous_sub_string(word, line).is_some_and(|matches| !matches.is_empty()))
                || joined_keywords.as_deref().is_some_and(|keywords| matches_base_contiguous_sub_string(word, keywords).is_some_and(|matches| !matches.is_empty()))
        });
        if all_in_description {
            matched |= DESCRIPTION_OR_VALUE_MATCH;
        }
        let all_in = |text: &str| query_words.iter().all(|word| matches_contiguous_sub_string(word, text).is_some_and(|matches| !matches.is_empty()));
        if setting.enum_values.as_ref().is_some_and(|values| !values.is_empty()) {
            if setting.schema["enum"].as_array().is_some_and(|values| values.iter().filter_map(Value::as_str).any(|option| all_in(option))) {
                matched |= DESCRIPTION_OR_VALUE_MATCH;
            }
        } else if let Some(Value::String(value)) = value
            && all_in(value)
        {
            matched |= DESCRIPTION_OR_VALUE_MATCH;
        }
    }
    (matched, key_score)
}

/// `_keyToLabel`: the same word splits as the regex version, without compiling regexes per setting.
fn key_to_label(key: &str) -> String {
    let mut label = String::with_capacity(key.len() + 8);
    let mut previous: Option<char> = None;
    for raw in key.chars() {
        let ch = if matches!(raw, '-' | '.' | '_') { ' ' } else { raw };
        if let Some(previous) = previous {
            let split = (previous.is_ascii_lowercase() && ch.is_ascii_uppercase())
                || (previous.is_ascii_alphabetic() && ch.is_ascii_digit())
                || (previous.is_ascii_digit() && ch.is_ascii_alphabetic());
            if split {
                label.push(' ');
            }
        }
        label.push(ch);
        previous = Some(ch);
    }
    label.to_lowercase()
}'''
patch(editor_path, old_find_matches, new_find_matches, "struct SearchTerms")

patch(
    editor_path,
    '''    let title_pattern = regex::RegexBuilder::new(&regex::escape(&filter)).case_insensitive(true).build().expect("escaped");
    let mut matches = Vec::new();
    let mut index = 0;
    for group in groups {
        let group_matched = title_pattern.is_match(&group.title);
        for setting in &group.settings {
            let (mut match_type, key_match_score) = find_matches(&filter, setting, value_of(&setting.key).as_ref());
            if match_type != NONE && filter.to_lowercase() == setting.key.to_lowercase() {
                match_type = EXACT_MATCH;
            }''',
    '''    let terms = SearchTerms::new(&filter);
    let title_pattern = regex::RegexBuilder::new(&regex::escape(&filter)).case_insensitive(true).build().expect("escaped");
    let mut matches = Vec::new();
    let mut index = 0;
    for group in groups {
        let group_matched = title_pattern.is_match(&group.title);
        for setting in &group.settings {
            let value = value_of(&setting.key);
            let (mut match_type, key_match_score) = find_matches_with(&terms, setting, value.as_ref());
            if match_type != NONE && terms.search_lower == setting.key.to_lowercase() {
                match_type = EXACT_MATCH;
            }''',
    "let terms = SearchTerms::new(&filter);",
)

patch(
    editor_path,
    '''pub fn fix_setting_links(text: &str, linkify: bool) -> String {
    let pattern = regex::Regex::new(r"`#([^#\\s`]+)#`|'#([^#\\s']+)#'").expect("the setting link pattern compiles");''',
    '''pub fn fix_setting_links(text: &str, linkify: bool) -> String {
    static LINK_PATTERN: LazyLock<regex::Regex> = LazyLock::new(|| regex::Regex::new(r"`#([^#\\s`]+)#`|'#([^#\\s']+)#'").expect("the setting link pattern compiles"));
    let pattern = &*LINK_PATTERN;''',
    ("static LINK_PATTERN", "static PATTERN: LazyLock<regex::Regex>"),
)

patch(
    editor_path,
    '''pub fn toc_rows(model: &Model, search: Option<&[usize]>, target: Target, expanded: &HashSet<String>) -> Vec<TocRow> {
    let counted = |index: usize| search.is_none_or(|found| found.contains(&index)) && matches_scope(&model.settings[index], target);''',
    '''pub fn toc_rows(model: &Model, search: Option<&[usize]>, target: Target, expanded: &HashSet<String>) -> Vec<TocRow> {
    let present = search.map(|found| {
        let mut present = vec![false; model.settings.len()];
        for &index in found {
            if let Some(slot) = present.get_mut(index) {
                *slot = true;
            }
        }
        present
    });
    let counted = |index: usize| present.as_ref().is_none_or(|present| present.get(index).copied().unwrap_or(false)) && matches_scope(&model.settings[index], target);''',
    "let present = search.map(|found| {",
)

# --------------------------------------------------------------------------------------------------
# filters.rs: ASCII fast paths (identical results, no ICU normalization / char buffers for ASCII text).
# --------------------------------------------------------------------------------------------------
patch(
    filters_path,
    '''pub fn matches_contiguous_sub_string(word: &str, target: &str) -> Option<Matches> {
    let word = lower_chars(word);
    if word.is_empty() {
        return Some(vec![0..0]);
    }
    let target = lower_chars(target);
    find(&target, &word, 0).map(|index| vec![index..index + word.len()])
}''',
    '''pub fn matches_contiguous_sub_string(word: &str, target: &str) -> Option<Matches> {
    if word.is_ascii() && target.is_ascii() {
        if word.is_empty() {
            return Some(vec![0..0]);
        }
        if word.len() > target.len() {
            return None;
        }
        let word = word.to_ascii_lowercase();
        let target = target.to_ascii_lowercase();
        return target.find(&word).map(|index| vec![index..index + word.len()]);
    }
    let word = lower_chars(word);
    if word.is_empty() {
        return Some(vec![0..0]);
    }
    let target = lower_chars(target);
    find(&target, &word, 0).map(|index| vec![index..index + word.len()])
}''',
    "if word.is_ascii() && target.is_ascii() {\n        if word.is_empty() {",
)
patch(
    filters_path,
    '''pub fn matches_base_contiguous_sub_string(word: &str, target: &str) -> Option<Matches> {
    if word.is_empty() {
        return Some(vec![0..0]);
    }
    if word.encode_utf16().count() > target.encode_utf16().count() {
        return None;
    }''',
    '''pub fn matches_base_contiguous_sub_string(word: &str, target: &str) -> Option<Matches> {
    if word.is_empty() {
        return Some(vec![0..0]);
    }
    if word.is_ascii() && target.is_ascii() {
        if word.len() > target.len() {
            return None;
        }
        let word = word.to_ascii_lowercase();
        let target = target.to_ascii_lowercase();
        return target.find(&word).map(|index| vec![index..index + word.len()]);
    }
    if word.encode_utf16().count() > target.encode_utf16().count() {
        return None;
    }''',
    "if word.is_ascii() && target.is_ascii() {\n        if word.len() > target.len() {",
)
patch(
    filters_path,
    '''pub fn try_normalize_to_base(text: &str) -> String {
    let decomposed = DecomposingNormalizerBorrowed::new_nfd().normalize(text);''',
    '''pub fn try_normalize_to_base(text: &str) -> String {
    if text.is_ascii() {
        return text.to_ascii_lowercase();
    }
    let decomposed = DecomposingNormalizerBorrowed::new_nfd().normalize(text);''',
    "if text.is_ascii() {\n        return text.to_ascii_lowercase();",
)

# --------------------------------------------------------------------------------------------------
# settings_editor_view.rs: skip rebuilding the settings model on every search pause.
# --------------------------------------------------------------------------------------------------
patch(
    view_path,
    '''    /// `ISettingUpdateDestination.layoutResource`: the named layout active when the pending value was typed, whose
    /// settings it is written to, also if another layout or none becomes active before it is written.
    writing_layout: Option<String>,
}''',
    '''    /// `ISettingUpdateDestination.layoutResource`: the named layout active when the pending value was typed, whose
    /// settings it is written to, also if another layout or none becomes active before it is written.
    writing_layout: Option<String>,
    /// The `@lang:` filter the current inspections were built with.
    inspections_language: Option<String>,
}''',
    "inspections_language: Option<String>,",
)
patch(
    view_path,
    '''            writing: None,
            writing_layout: None,
        }
    }''',
    '''            writing: None,
            writing_layout: None,
            inspections_language: None,
        }
    }''',
    "inspections_language: None,",
)
patch(
    view_path,
    '''        let language = parse_query(&editor.search.value).language_filter;
        editor.inspections = editor.model.settings.iter().map(|setting| inspect_setting(&settings.configuration, &setting.key, editor.target, folder, language.as_deref())).collect();
        editor.model.hide_deprecated(&editor.inspections);''',
    '''        let language = parse_query(&editor.search.value).language_filter;
        editor.inspections = editor.model.settings.iter().map(|setting| inspect_setting(&settings.configuration, &setting.key, editor.target, folder, language.as_deref())).collect();
        editor.inspections_language = language;
        editor.model.hide_deprecated(&editor.inspections);''',
    "editor.inspections_language = language;",
)
patch(
    view_path,
    '''        // The tree elements are inspected with the query's `@lang:` filter (`createSettingsTreeSettingElement`).
        self.refresh_settings_model();
        self.render_settings(cx);''',
    '''        // The tree elements are inspected with the query's `@lang:` filter (`createSettingsTreeSettingElement`).
        // Only a changed language filter needs new inspections/model; plain query edits reuse the current ones.
        let language = parse_query(&self.settings_editor.search.value).language_filter;
        if self.settings_editor.inspections_language != language {
            self.refresh_settings_model();
        }
        self.render_settings(cx);''',
    "Only a changed language filter needs new inspections/model",
)

print("settings search performance patches applied")
