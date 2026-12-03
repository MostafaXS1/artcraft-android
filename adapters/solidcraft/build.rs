use std::env;
use std::path::PathBuf;
use std::process::Command;

fn env_tool(base: &str, target: &str) -> Option<String> {
    let target_key = target.replace('-', "_");
    for key in [
        format!("{base}_{target_key}"),
        format!("{base}_{target}"),
        format!("TARGET_{base}"),
        base.to_string(),
    ] {
        if let Ok(val) = env::var(&key) {
            if !val.trim().is_empty() {
                return Some(val);
            }
        }
    }
    None
}

fn main() {
    println!("cargo:rerun-if-changed=tls_keys_wrap.c");
    if env::var("CARGO_CFG_TARGET_OS").as_deref() != Ok("android") {
        return;
    }

    let target = env::var("TARGET").unwrap_or_else(|_| "aarch64-linux-android".to_string());
    let out_dir = PathBuf::from(env::var("OUT_DIR").expect("OUT_DIR must be set"));
    let obj_path = out_dir.join("tls_keys_wrap.o");
    let lib_path = out_dir.join("libtls_keys_wrap.a");

    let cc = env_tool("CC", &target).unwrap_or_else(|| "clang".to_string());
    let ar = env_tool("AR", &target).unwrap_or_else(|| "llvm-ar".to_string());
    let clang_target = env::var("_CARGO_NDK_LINK_TARGET")
        .ok()
        .filter(|val| !val.trim().is_empty())
        .unwrap_or_else(|| format!("--target={target}28"));

    let mut cc_cmd = Command::new(&cc);
    cc_cmd.arg(&clang_target);
    if let Ok(sysroot) = env::var("CARGO_NDK_SYSROOT_PATH") {
        if !sysroot.trim().is_empty() {
            cc_cmd.arg(format!("--sysroot={sysroot}"));
        }
    }
    let cc_status = cc_cmd
        .args(["-O2", "-fPIC", "-c", "tls_keys_wrap.c", "-o"])
        .arg(&obj_path)
        .status()
        .unwrap_or_else(|err| panic!("Failed to spawn C compiler `{cc}`: {err}"));
    assert!(cc_status.success(), "`{cc}` failed to compile tls_keys_wrap.c");

    if lib_path.exists() {
        let _ = std::fs::remove_file(&lib_path);
    }
    let ar_status = Command::new(&ar)
        .arg("rcs")
        .arg(&lib_path)
        .arg(&obj_path)
        .status()
        .unwrap_or_else(|err| panic!("Failed to spawn archiver `{ar}`: {err}"));
    assert!(ar_status.success(), "`{ar}` failed to archive libtls_keys_wrap.a");

    println!("cargo:rustc-link-search=native={}", out_dir.display());
    println!("cargo:rustc-link-lib=static=tls_keys_wrap");
    for sym in [
        "pthread_key_create",
        "pthread_key_delete",
        "pthread_getspecific",
        "pthread_setspecific",
    ] {
        println!("cargo:rustc-link-arg=-Wl,--wrap={sym}");
    }
}

