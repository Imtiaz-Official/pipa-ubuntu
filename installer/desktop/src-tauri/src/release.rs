use crate::models::{
    AssetFileInfo, LatestReleaseMeta, LocalReleaseAssets, ReleaseAssetMeta, GITHUB_API_LATEST,
};
use reqwest::header::{ACCEPT, RANGE, USER_AGENT};
use sha2::{Digest, Sha256};
use std::fs::{self, File};
use std::io::{Read, Write};
use std::path::{Path, PathBuf};
use std::time::{Instant, UNIX_EPOCH};
use zip::ZipArchive;

fn file_info(p: &Path) -> Option<AssetFileInfo> {
    let meta = fs::metadata(p).ok()?;
    if !meta.is_file() {
        return None;
    }
    Some(AssetFileInfo {
        path: p.to_string_lossy().to_string(),
        name: p.file_name()?.to_string_lossy().to_string(),
        size_bytes: meta.len(),
    })
}

pub fn discover_local_assets(
    selected_path: Option<&Path>,
    fallback_dir: Option<&Path>,
) -> LocalReleaseAssets {
    let mut assets = LocalReleaseAssets::default();
    let mut search_dirs: Vec<PathBuf> = Vec::new();

    if let Some(p) = selected_path {
        assets.selected_path = Some(p.to_string_lossy().to_string());
        if p.is_file() {
            let low = p
                .file_name()
                .map(|n| n.to_string_lossy().to_ascii_lowercase())
                .unwrap_or_default();
            if (low.ends_with(".zip") || low.ends_with(".tar.zst")) && !low.contains("installer") {
                assets.fedora_archive = file_info(p);
            } else if low == "pipa-installer-boot.img" {
                assets.installer_boot_img = file_info(p);
            } else if low.ends_with(".apk") {
                assets.dualboot_apk = file_info(p);
            } else if low == "root.img" {
                assets.root_img = file_info(p);
            } else if low == "boot.img" || low == "boot-gnome.img" {
                assets.boot_img = file_info(p);
            } else if low.contains("u-boot") && low.ends_with(".img") {
                assets.u_boot_img = file_info(p);
            }
            if let Some(parent) = p.parent() {
                search_dirs.push(parent.to_path_buf());
            }
        } else if p.is_dir() {
            search_dirs.push(p.to_path_buf());
        }
    }

    if let Some(fd) = fallback_dir {
        let fb = fd.to_path_buf();
        if !search_dirs.contains(&fb) {
            search_dirs.push(fb);
        }
    }

    for (idx, d) in search_dirs.iter().enumerate() {
        if !d.is_dir() {
            continue;
        }
        let is_primary = idx == 0 && selected_path.is_some();

        if assets.fedora_archive.is_none() && (is_primary || selected_path.is_none()) {
            let mut cands: Vec<(u128, PathBuf)> = Vec::new();
            if let Ok(rd) = fs::read_dir(d) {
                for e in rd.flatten() {
                    let path = e.path();
                    if !path.is_file() {
                        continue;
                    }
                    let name = path
                        .file_name()
                        .map(|n| n.to_string_lossy().to_ascii_lowercase())
                        .unwrap_or_default();
                    if (name.starts_with("pipa-ubuntu-") || name.starts_with("pipa-fedora-"))
                        && (name.ends_with(".zip") || name.ends_with(".tar.zst"))
                        && !name.contains("installer")
                    {
                        let mtime = e
                            .metadata()
                            .ok()
                            .and_then(|m| m.modified().ok())
                            .and_then(|t| t.duration_since(UNIX_EPOCH).ok())
                            .map(|d| d.as_nanos())
                            .unwrap_or(0);
                        cands.push((mtime, path));
                    }
                }
            }
            cands.sort_by(|a, b| b.0.cmp(&a.0));
            if let Some((_, best)) = cands.first() {
                assets.fedora_archive = file_info(best);
            }
        }

        if assets.boot_img.is_none() && (is_primary || selected_path.is_none()) {
            for bn in ["boot.img", "boot-gnome.img"] {
                if let Some(fi) = file_info(&d.join(bn)) {
                    assets.boot_img = Some(fi);
                    break;
                }
            }
        }

        if assets.root_img.is_none() && (is_primary || selected_path.is_none()) {
            assets.root_img = file_info(&d.join("root.img"));
        }

        if assets.installer_boot_img.is_none() {
            assets.installer_boot_img = file_info(&d.join("pipa-installer-boot.img"));
        }

        if assets.dualboot_apk.is_none() {
            for apk in ["PipaDualBootSwitcher.apk", "app-debug.apk"] {
                if let Some(fi) = file_info(&d.join(apk)) {
                    assets.dualboot_apk = Some(fi);
                    break;
                }
            }
        }

        if assets.u_boot_img.is_none() {
            let mut cands: Vec<(bool, u128, PathBuf)> = Vec::new();
            if let Ok(rd) = fs::read_dir(d) {
                for e in rd.flatten() {
                    let path = e.path();
                    if !path.is_file() {
                        continue;
                    }
                    let name = path
                        .file_name()
                        .map(|n| n.to_string_lossy().to_ascii_lowercase())
                        .unwrap_or_default();
                    if (name.starts_with("u-boot-pipa") || name.contains("u-boot"))
                        && name.ends_with(".img")
                    {
                        let is_pipa = name.starts_with("u-boot-pipa");
                        let mtime = e
                            .metadata()
                            .ok()
                            .and_then(|m| m.modified().ok())
                            .and_then(|t| t.duration_since(UNIX_EPOCH).ok())
                            .map(|d| d.as_nanos())
                            .unwrap_or(0);
                        cands.push((is_pipa, mtime, path));
                    }
                }
            }
            cands.sort_by(|a, b| b.0.cmp(&a.0).then_with(|| b.1.cmp(&a.1)));
            if let Some((_, _, best)) = cands.first() {
                assets.u_boot_img = file_info(best);
            }
        }
    }

    assets
}

pub fn auto_scan_pc_assets(work_dir: &Path, exe_dir: Option<&Path>) -> LocalReleaseAssets {
    let mut dirs: Vec<PathBuf> = Vec::new();
    if let Some(ed) = exe_dir {
        dirs.push(ed.to_path_buf());
    }
    dirs.push(work_dir.to_path_buf());
    dirs.push(work_dir.join("downloads"));
    dirs.push(work_dir.join("scratch"));
    if let Some(p) = work_dir.parent() {
        dirs.push(p.join("scratch"));
    }
    if let Some(home) = std::env::var_os("USERPROFILE").or_else(|| std::env::var_os("HOME")) {
        let h = PathBuf::from(home);
        dirs.push(h.join("Downloads"));
        dirs.push(h.join("Downloads").join("Compressed"));
        dirs.push(h.join("Downloads").join("Programs"));
        dirs.push(h.join("Desktop"));
    }

    let mut out = LocalReleaseAssets::default();
    for d in dirs {
        if !d.is_dir() {
            continue;
        }
        let found = discover_local_assets(Some(&d), exe_dir);
        if out.fedora_archive.is_none() && found.fedora_archive.is_some() {
            out.fedora_archive = found.fedora_archive;
            out.selected_path = out.fedora_archive.as_ref().map(|a| a.path.clone());
        }
        if out.boot_img.is_none() && out.root_img.is_none() && found.boot_img.is_some() && found.root_img.is_some() {
            out.boot_img = found.boot_img;
            out.root_img = found.root_img;
            if out.selected_path.is_none() {
                out.selected_path = Some(d.to_string_lossy().to_string());
            }
        }
        if out.installer_boot_img.is_none() {
            out.installer_boot_img = found.installer_boot_img;
        }
        if out.dualboot_apk.is_none() {
            out.dualboot_apk = found.dualboot_apk;
        }
        if out.u_boot_img.is_none() {
            out.u_boot_img = found.u_boot_img;
        }
    }
    out
}

pub async fn fetch_latest_release() -> Result<LatestReleaseMeta, String> {
    let client = reqwest::Client::new();
    let resp = client
        .get(GITHUB_API_LATEST)
        .header(USER_AGENT, "PipaDualBootStudio/2.0")
        .header(ACCEPT, "application/vnd.github+json")
        .send()
        .await
        .map_err(|e| format!("GitHub API request failed: {}", e))?;

    if !resp.status().is_success() {
        return Err(format!("GitHub API returned HTTP {}", resp.status()));
    }

    let json: serde_json::Value = resp
        .json()
        .await
        .map_err(|e| format!("Failed parsing GitHub response: {}", e))?;

    let tag_name = json["tag_name"].as_str().unwrap_or("latest").to_string();
    let name = json["name"].as_str().unwrap_or(&tag_name).to_string();
    let mut assets = Vec::new();
    if let Some(arr) = json["assets"].as_array() {
        for a in arr {
            let aname = a["name"].as_str().unwrap_or("").to_string();
            let url = a["browser_download_url"].as_str().unwrap_or("").to_string();
            let size = a["size"].as_u64().unwrap_or(0);
            if !aname.is_empty() && !url.is_empty() {
                assets.push(ReleaseAssetMeta {
                    name: aname,
                    url,
                    size,
                });
            }
        }
    }

    Ok(LatestReleaseMeta {
        tag_name,
        name,
        assets,
    })
}

pub async fn download_file<F>(
    url: &str,
    dest: &Path,
    mut progress_cb: F,
) -> Result<PathBuf, String>
where
    F: FnMut(u64, u64, f64),
{
    if let Some(parent) = dest.parent() {
        fs::create_dir_all(parent).map_err(|e| e.to_string())?;
    }
    let part = PathBuf::from(format!("{}.part", dest.to_string_lossy()));
    let mut existing = fs::metadata(&part).map(|m| m.len()).unwrap_or(0);

    let client = reqwest::Client::new();
    let mut req = client
        .get(url)
        .header(USER_AGENT, "PipaDualBootStudio/2.0");
    if existing > 0 {
        req = req.header(RANGE, format!("bytes={}-", existing));
    }

    let mut resp = req.send().await.map_err(|e| e.to_string())?;
    if resp.status().as_u16() == 416 {
        let _ = fs::remove_file(&part);
        existing = 0;
        resp = client
            .get(url)
            .header(USER_AGENT, "PipaDualBootStudio/2.0")
            .send()
            .await
            .map_err(|e| e.to_string())?;
    }

    if !resp.status().is_success() {
        return Err(format!("Download failed: HTTP {}", resp.status()));
    }

    let is_partial = resp.status().as_u16() == 206;
    let content_len = resp.content_length().unwrap_or(0);
    let total = if is_partial {
        existing + content_len
    } else {
        content_len
    };

    let mut file = if is_partial {
        fs::OpenOptions::new()
            .append(true)
            .open(&part)
            .map_err(|e| e.to_string())?
    } else {
        existing = 0;
        File::create(&part).map_err(|e| e.to_string())?
    };

    let mut downloaded = existing;
    let t0 = Instant::now();
    let mut last_emit = Instant::now();

    while let Some(chunk) = resp.chunk().await.map_err(|e| e.to_string())? {
        file.write_all(&chunk).map_err(|e| e.to_string())?;
        downloaded += chunk.len() as u64;
        if last_emit.elapsed().as_millis() >= 120 || (total > 0 && downloaded >= total) {
            let elapsed = t0.elapsed().as_secs_f64().max(0.05);
            let mbps = ((downloaded - existing) as f64 / 1_048_576.0) / elapsed;
            progress_cb(downloaded, total, mbps);
            last_emit = Instant::now();
        }
    }
    file.flush().map_err(|e| e.to_string())?;
    drop(file);
    fs::rename(&part, dest).map_err(|e| e.to_string())?;
    Ok(dest.to_path_buf())
}

pub fn extract_fedora_images<F>(
    assets: &LocalReleaseAssets,
    extract_dir: &Path,
    mut progress_cb: F,
) -> Result<(PathBuf, PathBuf), String>
where
    F: FnMut(&str, u64, u64),
{
    if let (Some(b), Some(r)) = (&assets.boot_img, &assets.root_img) {
        let bp = PathBuf::from(&b.path);
        let rp = PathBuf::from(&r.path);
        if bp.is_file() && rp.is_file() {
            return Ok((bp, rp));
        }
    }

    let arch = assets
        .fedora_archive
        .as_ref()
        .ok_or_else(|| "No Ubuntu release archive (.zip / .tar.zst) or boot.img+root.img selected.".to_string())?;
    let arch_path = PathBuf::from(&arch.path);
    if !arch_path.is_file() {
        return Err(format!("Archive not found: {}", arch.path));
    }

    fs::create_dir_all(extract_dir).map_err(|e| e.to_string())?;
    let boot_out = extract_dir.join("boot.img");
    let root_out = extract_dir.join("root.img");

    if boot_out.is_file()
        && root_out.is_file()
        && fs::metadata(&root_out).map(|m| m.len()).unwrap_or(0) > 100 * 1_048_576
    {
        return Ok((boot_out, root_out));
    }

    let low = arch.name.to_ascii_lowercase();
    if low.ends_with(".zip") {
        let f = File::open(&arch_path).map_err(|e| e.to_string())?;
        let mut za = ZipArchive::new(f).map_err(|e| format!("Invalid ZIP: {}", e))?;
        for i in 0..za.len() {
            let mut entry = za.by_index(i).map_err(|e| e.to_string())?;
            let ename = Path::new(entry.name())
                .file_name()
                .map(|n| n.to_string_lossy().to_string())
                .unwrap_or_default();
            if ename == "boot.img" || ename == "root.img" {
                let target = extract_dir.join(&ename);
                let total = entry.size();
                let mut out = File::create(&target).map_err(|e| e.to_string())?;
                let mut buf = vec![0u8; 1_048_576];
                let mut done = 0u64;
                let mut last_emit = Instant::now();
                loop {
                    let n = entry.read(&mut buf).map_err(|e| e.to_string())?;
                    if n == 0 {
                        break;
                    }
                    out.write_all(&buf[..n]).map_err(|e| e.to_string())?;
                    done += n as u64;
                    if last_emit.elapsed().as_millis() >= 150 || done >= total {
                        progress_cb(&ename, done, total);
                        last_emit = Instant::now();
                    }
                }
                out.flush().map_err(|e| e.to_string())?;
            }
        }
    } else if low.ends_with(".tar.zst") {
        let status = std::process::Command::new("tar")
            .args(["--zstd", "-xf"])
            .arg(&arch_path)
            .arg("-C")
            .arg(extract_dir)
            .status()
            .map_err(|e| format!("Failed invoking tar --zstd: {}", e))?;
        if !status.success() {
            return Err("tar --zstd extraction failed".into());
        }
    } else {
        return Err(format!("Unsupported archive format: {}", arch.name));
    }

    if !boot_out.is_file() || !root_out.is_file() {
        return Err(format!(
            "Could not find boot.img and root.img inside {}",
            arch.name
        ));
    }
    Ok((boot_out, root_out))
}

pub fn compute_file_sha256(path: &Path) -> Result<(u64, String), String> {
    let mut f =
        File::open(path).map_err(|e| format!("Failed opening {}: {}", path.display(), e))?;
    let mut hasher = Sha256::new();
    let mut total = 0u64;
    let mut buf = [0u8; 65536];
    loop {
        let n = f
            .read(&mut buf)
            .map_err(|e| format!("Failed reading {}: {}", path.display(), e))?;
        if n == 0 {
            break;
        }
        hasher.update(&buf[..n]);
        total += n as u64;
    }
    Ok((total, format!("{:x}", hasher.finalize())))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn test_discover_local_zip_and_siblings() {
        let tmp = std::env::temp_dir().join("pipa_rust_discover_test");
        let _ = fs::remove_dir_all(&tmp);
        fs::create_dir_all(&tmp).unwrap();
        let z = tmp.join("pipa-fedora-45-gnome-test.zip");
        let ib = tmp.join("pipa-installer-boot.img");
        let apk = tmp.join("PipaDualBootSwitcher.apk");
        let uboot = tmp.join("u-boot-pipa.img");
        fs::write(&z, b"PK\x05\x06").unwrap();
        fs::write(&ib, b"ANDROID!").unwrap();
        fs::write(&apk, b"PK").unwrap();
        fs::write(&uboot, b"UBOOT").unwrap();

        let res = discover_local_assets(Some(&z), None);
        assert_eq!(res.fedora_archive.unwrap().name, "pipa-fedora-45-gnome-test.zip");
        assert_eq!(res.installer_boot_img.unwrap().name, "pipa-installer-boot.img");
        assert_eq!(res.dualboot_apk.unwrap().name, "PipaDualBootSwitcher.apk");
        assert_eq!(res.u_boot_img.unwrap().name, "u-boot-pipa.img");
        let _ = fs::remove_dir_all(&tmp);
    }

    #[test]
    fn test_discover_local_ubuntu_zip() {
        let tmp = std::env::temp_dir().join("pipa_rust_discover_ubuntu_test");
        let _ = fs::remove_dir_all(&tmp);
        fs::create_dir_all(&tmp).unwrap();
        let z = tmp.join("pipa-ubuntu-26.04-gnome-test.zip");
        let ib = tmp.join("pipa-installer-boot.img");
        fs::write(&z, b"PK\x05\x06").unwrap();
        fs::write(&ib, b"ANDROID!").unwrap();

        let res = discover_local_assets(Some(&z), None);
        assert_eq!(res.fedora_archive.unwrap().name, "pipa-ubuntu-26.04-gnome-test.zip");
        assert_eq!(res.installer_boot_img.unwrap().name, "pipa-installer-boot.img");
        let _ = fs::remove_dir_all(&tmp);
    }

    #[test]
    fn test_compute_file_sha256() {
        let tmp = std::env::temp_dir().join("pipa_rust_sha256_test");
        let _ = fs::remove_dir_all(&tmp);
        fs::create_dir_all(&tmp).unwrap();

        let small = tmp.join("abc.bin");
        fs::write(&small, b"abc").unwrap();
        let (bytes, digest) = compute_file_sha256(&small).unwrap();
        assert_eq!(bytes, 3);
        assert_eq!(
            digest,
            "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad"
        );

        let multi_chunk = tmp.join("multi_chunk.bin");
        let zeros = vec![0u8; 150_000];
        fs::write(&multi_chunk, &zeros).unwrap();
        let (bytes2, digest2) = compute_file_sha256(&multi_chunk).unwrap();
        assert_eq!(bytes2, 150_000);
        assert_eq!(
            digest2,
            format!("{:x}", Sha256::digest(&zeros))
        );

        assert!(compute_file_sha256(&tmp.join("missing.bin")).is_err());
        let _ = fs::remove_dir_all(&tmp);
    }
}
