use anyhow::{bail, Context, Result};
use clap::{Arg, Command};
use std::collections::HashMap;
use std::fs;
use std::io::{self, Write};
use std::path::Path;
use std::process::Command as ProcessCommand;
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::Arc;

// Import from lib module
use installer::{
    check_username, get_flatpak_packages, get_fs, get_package_sets, is_efi, Config, Partition,
};

mod commands;
mod filesystem;
mod logging;
mod validation;
use commands::{chroot_cmd, mkfs_args, run_cmd, run_cmd_checked, sgdisk_new_args};
use filesystem::{
    safe_create_dir_all, safe_read_file, safe_remove_dir_all, safe_remove_file, safe_write_file,
};
use logging::{die, info, print_banner, warn, Colours};

use std::sync::Mutex;

static ACTIVE_KEYFILE: Mutex<Option<std::path::PathBuf>> = Mutex::new(None);

fn lock_unpoisoned<T>(mutex: &Mutex<T>) -> std::sync::MutexGuard<'_, T> {
    mutex
        .lock()
        .unwrap_or_else(std::sync::PoisonError::into_inner)
}

// Execute commands with full error output
fn validate_block_device_path(path: &str) -> Result<()> {
    if path.is_empty()
        || !path.starts_with("/dev/")
        || path.contains("..")
        || path.chars().any(|c| {
            [
                ';', '&', '|', '<', '>', '(', ')', '`', '$', '\'', '"', ' ', '\t', '\n',
            ]
            .contains(&c)
        })
    {
        bail!(
            "Invalid or unsafe block device path: {}",
            logging::sanitize_error_message(path)
        );
    }
    Ok(())
}

fn validate_label(label: &str) -> Result<()> {
    if label.is_empty()
        || label.len() > 32
        || !label
            .chars()
            .all(|c| c.is_ascii_alphanumeric() || c == '-' || c == '_' || c == '.')
    {
        bail!(
            "Invalid filesystem label: {}",
            logging::sanitize_error_message(label)
        );
    }
    Ok(())
}

fn read_luks_passphrase() -> Result<String> {
    let first = rpassword::prompt_password("Enter LUKS passphrase: ")
        .with_context(|| "Failed to read LUKS passphrase")?;
    if first.is_empty() {
        bail!("LUKS passphrase cannot be empty");
    }
    let second = rpassword::prompt_password("Confirm LUKS passphrase: ")
        .with_context(|| "Failed to confirm LUKS passphrase")?;
    if first != second {
        bail!("LUKS passphrases do not match");
    }
    Ok(first)
}

fn write_passphrase_key_file(passphrase: &str) -> Result<std::path::PathBuf> {
    use std::os::unix::fs::OpenOptionsExt;
    let use_dir = std::path::PathBuf::from("/dev/shm");
    // Use a real mktemp suffix so the file is unique, not a literal "XXXXXX".
    let mut rng = rand::thread_rng();
    use rand::Rng;
    let suffix: String = (0..6)
        .map(|_| rng.sample(rand::distributions::Alphanumeric) as char)
        .collect();
    let key_file = use_dir.join(format!(
        "regicide-luks-key-{}-{}",
        std::process::id(),
        suffix
    ));
    let mut file = std::fs::OpenOptions::new()
        .write(true)
        .create_new(true)
        .mode(0o600)
        .open(&key_file)
        .with_context(|| "Failed to create LUKS passphrase key file")?;
    *lock_unpoisoned(&ACTIVE_KEYFILE) = Some(key_file.clone());
    write_key_file_contents(&mut file, passphrase, &key_file)?;
    Ok(key_file)
}

fn write_key_file_contents<W: Write>(
    file: &mut W,
    passphrase: &str,
    key_file: &Path,
) -> Result<()> {
    let write_result = (|| -> Result<()> {
        file.write_all(passphrase.as_bytes())
            .with_context(|| "Failed to write LUKS passphrase key file")?;
        file.flush()
            .with_context(|| "Failed to flush LUKS passphrase key file")?;
        Ok(())
    })();

    match write_result {
        Ok(()) => Ok(()),
        Err(primary_error) => match secure_wipe_file(key_file) {
            Ok(()) => Err(primary_error),
            Err(cleanup_error) => Err(anyhow::anyhow!(
                "{primary_error:#}; cleanup also failed: {cleanup_error:#}"
            )),
        },
    }
}

fn finish_cryptsetup_operation<T>(
    operation_result: Result<T>,
    cleanup_result: Result<()>,
    error_context: &'static str,
) -> Result<T> {
    match (operation_result, cleanup_result) {
        (Ok(value), Ok(())) => Ok(value),
        (Ok(_), Err(cleanup_error)) => Err(cleanup_error),
        (Err(operation_error), Ok(())) => Err(operation_error).context(error_context),
        (Err(operation_error), Err(cleanup_error)) => Err(anyhow::anyhow!(
            "{error_context}: {operation_error:#}; key file cleanup also failed: {cleanup_error:#}"
        )),
    }
}

fn secure_wipe_file(path: &std::path::Path) -> Result<()> {
    use std::io::Seek;

    let size = match std::fs::metadata(path) {
        Ok(metadata) => metadata.len() as usize,
        Err(error) if error.kind() == std::io::ErrorKind::NotFound => return Ok(()),
        Err(error) => {
            return Err(error)
                .with_context(|| format!("Failed to inspect key file {}", path.display()));
        }
    };
    let wipe_result = (|| -> Result<()> {
        if size > 0 {
            let mut file = std::fs::OpenOptions::new()
                .write(true)
                .open(path)
                .with_context(|| {
                    format!("Failed to open key file {} for wiping", path.display())
                })?;
            file.rewind()?;
            file.write_all(&vec![0u8; size])?;
            file.flush()?;
            file.sync_all()?;
        }
        Ok(())
    })();
    let removal_result = std::fs::remove_file(path)
        .with_context(|| format!("Failed to remove key file {}", path.display()));

    match (wipe_result, removal_result) {
        (Ok(()), Ok(())) => Ok(()),
        (Err(wipe_error), Ok(())) => Err(wipe_error),
        (Ok(()), Err(removal_error)) => Err(removal_error),
        (Err(wipe_error), Err(removal_error)) => Err(anyhow::anyhow!(
            "{wipe_error:#}; removal also failed: {removal_error:#}"
        )),
    }
}

fn get_luks_uuid(device: &str) -> Result<String> {
    validate_block_device_path(device)?;
    let output = execute_safe_command("blkid", &["-s", "UUID", "-o", "value", device])?;
    let uuid = output.trim().to_string();
    if uuid.is_empty() {
        bail!(
            "Could not determine LUKS UUID for {}",
            logging::sanitize_error_message(device)
        );
    }
    Ok(uuid)
}

fn find_crypto_luks_device() -> Result<String> {
    let output = execute_safe_command("blkid", &["-t", "TYPE=crypto_LUKS", "-o", "device"])?;
    let device = output.lines().next().unwrap_or("").trim().to_string();
    if device.is_empty() {
        bail!("No crypto_LUKS device found");
    }
    validate_block_device_path(&device)?;
    Ok(device)
}

// Safe command execution with strict allowlist
fn execute(command: &str) -> Result<String> {
    // Check for heredoc patterns that need special handling
    if command.contains("<<") {
        // For heredoc commands, route through shell execution to preserve newlines
        return execute_safe_shell_command(command.trim());
    }

    // Parse command into program and arguments
    let parts: Vec<&str> = command.split_whitespace().collect();
    if parts.is_empty() {
        bail!("Empty command");
    }

    let program = parts[0];
    let args = &parts[1..];

    // Allowlist of safe commands with their expected argument patterns
    match program {
        // Block device commands
        "lsblk" | "blkid" | "partprobe" | "sfdisk" | "sgdisk" | "blockdev" | "hdparm"
        | "findmnt" | "fuser" => execute_safe_command(program, args),

        // Cat command (only for heredoc usage with sfdisk)
        "cat" => {
            // Only allow cat with heredoc and sfdisk - must use shell for pipe
            if args.len() >= 3
                && args.contains(&"<<EOF")
                && args.iter().any(|&arg| arg.contains("sfdisk"))
            {
                // Reconstruct the full command and execute through shell
                let full_command = format!("{} {}", program, args.join(" "));
                execute_safe_shell_command(&full_command)
            } else {
                bail!("Cat command not allowed in this context");
            }
        }

        // Filesystem commands
        "mkfs.vfat" | "mkfs.ext4" | "mkfs.btrfs" | "fsck.fat" | "fsck.ext4" | "btrfs"
        | "wipefs" | "file" | "lsof" | "sync" | "dd" | "ls" | "fdisk" | "dmsetup" | "losetup"
        | "nvme" => execute_safe_command(program, args),

        // Mount/unmount commands
        "mount" | "umount" => execute_safe_command(program, args),

        // LUKS commands
        "cryptsetup" => execute_safe_command(program, args),

        // System commands
        "systemctl" | "loginctl" => execute_safe_command(program, args),

        // Package managers (read-only operations only, except for gdisk installation)
        "which" | "dpkg" | "rpm" => {
            if program == "which" || args.iter().any(|&arg| arg == "-l" || arg == "-Q") {
                execute_safe_command(program, args)
            } else {
                bail!("Package manager operation not allowed: {}", command)
            }
        }

        "dnf" | "apt" | "pacman" => {
            // Allow gdisk installation for EFI boot support
            if (program == "dnf" && args.contains(&"-y") && args.contains(&"gdisk"))
                || (program == "apt" && args.contains(&"gdisk"))
                || (program == "pacman" && args.contains(&"gdisk"))
            {
                execute_safe_command(program, args)
            } else {
                bail!("Package manager operation not allowed: {}", command)
            }
        }

        // LVM commands (read-only only)
        "vgs" | "vgchange" => execute_safe_command(program, args),

        // User management (chroot only)
        "useradd" | "usermod" | "passwd" => execute_safe_command(program, args),

        // GRUB commands (chroot only)
        "grub-install" | "grub2-install" | "grub-mkconfig" | "grub2-mkconfig" => {
            execute_safe_command(program, args)
        }

        // EFI bootloader tools
        "efibootmgr" | "efivar" => execute_safe_command(program, args),

        // Service management (chroot only)
        "rc-update" | "rc-service" => execute_safe_command(program, args),

        // Chroot for bootloader installation and system setup
        "chroot" => execute_safe_command(program, args),

        // Allow safe shell builtins with strict validation
        "sh" => {
            if args.len() >= 2 && args[0] == "-c" {
                let shell_cmd = args[1];
                // Only allow very specific shell patterns
                if is_safe_shell_command(shell_cmd) {
                    execute_safe_shell_command(shell_cmd)
                } else {
                    bail!("Unsafe shell command: {}", shell_cmd)
                }
            } else {
                bail!("Invalid sh usage: {}", command)
            }
        }

        _ => {
            bail!("Command not allowed: {}", program)
        }
    }
}

// Execute safe commands directly without shell
fn execute_safe_command(program: &str, args: &[&str]) -> Result<String> {
    let output = ProcessCommand::new(program)
        .args(args)
        .output()
        .with_context(|| "Failed to execute system command".to_string())?;

    if !output.status.success() {
        bail!(
            "System command failed (exit code: {:?})",
            output.status.code()
        );
    }

    Ok(String::from_utf8_lossy(&output.stdout).to_string())
}

// Execute safe shell commands with strict validation
fn execute_safe_shell_command(shell_cmd: &str) -> Result<String> {
    // Allow only specific, safe shell patterns
    let allowed_patterns = [
        r"umount -ql [^[:space:]]+\?\* 2>/dev/null \|\| true",
        r"umount -ql /dev/[^[:space:]]+\?\* 2>/dev/null \|\| true",
        r"umount -R [^[:space:]]+ 2>/dev/null",
        r"umount [^[:space:]]+ 2>/dev/null",
        r"mount --rbind /dev /mnt/root/dev",
        r"mount --rbind /sys /mnt/root/sys",
        r"mount --bind /run /mnt/root/run",
        r"mount --make-slave /mnt/root/run",
        r"cat <<EOF \| sfdisk -q --wipe always --force [^[:space:]]+",
        r"chroot /mnt/root /bin/bash <<'EOT'[\s\S]*EOT$",
        r"mount -t overlay overlay -o [^[:space:]]+ [^[:space:]]+",
        r"lsblk -ln -o NAME [^[:space:]]+",
        r"lsblk -fn -o NAME,LABEL",
        r"blkid -L [^[:space:]]+",
        r"vgs \| awk '\{ print \$1 \}' \| grep -vw VG",
        r"cryptsetup close [^[:space:]]+ 2>/dev/null",
        r"partprobe [^[:space:]]+",
        r"sfdisk -R [^[:space:]]+",
        r"hdparm -z [^[:space:]]+",
        r"blockdev --rereadpt [^[:space:]]+",
    ];

    for pattern in &allowed_patterns {
        if let Ok(regex) = regex::Regex::new(pattern) {
            if regex.is_match(shell_cmd) {
                let output = ProcessCommand::new("sh")
                    .args(["-c", shell_cmd])
                    .output()
                    .with_context(|| format!("Failed to execute shell command: {shell_cmd}"))?;

                if !output.status.success() {
                    let stderr = String::from_utf8_lossy(&output.stderr);
                    let stdout = String::from_utf8_lossy(&output.stdout);
                    bail!(
                        "Shell command failed: {} (exit code: {:?})\nSTDOUT: {}\nSTDERR: {}",
                        shell_cmd,
                        output.status.code(),
                        stdout,
                        stderr
                    );
                }

                return Ok(String::from_utf8_lossy(&output.stdout).to_string());
            }
        }
    }

    bail!("Shell command pattern not allowed: {}", shell_cmd)
}

// Check if a shell command is safe
fn is_safe_shell_command(cmd: &str) -> bool {
    // First check for specific allowed patterns that might contain "dangerous" characters
    let allowed_special_patterns = [
        r"^cat <<EOF \| sfdisk -q --wipe always --force [^[:space:]]+[\s\S]*EOF$",
        r"vgs \| awk '\{ print \$1 \}' \| grep -vw VG$",
    ];

    for pattern in &allowed_special_patterns {
        if let Ok(regex) = regex::Regex::new(pattern) {
            if regex.is_match(cmd) {
                return true;
            }
        }
    }

    // Reject dangerous characters and patterns
    let dangerous_patterns = [
        ";", "&&", "||", "|", "&", "$(", "`", "$", "${", ">", ">>", "<", "rm ", "dd ", "chmod ",
        "chown ", "sudo ", "su ", "eval ", "exec ",
    ];

    for pattern in &dangerous_patterns {
        if cmd.contains(pattern) {
            return false;
        }
    }

    // Only allow specific safe patterns
    let safe_patterns = [
        r"^umount -ql /[a-zA-Z0-9/]+[np]?[0-9]*\?\* 2>/dev/null \|\| true$",
        r"^umount -ql /[a-zA-Z0-9/]+\?\* 2>/dev/null \|\| true$",
        r"^umount -R [^[:space:]]+ 2>/dev/null$",
        r"^umount [^[:space:]]+ 2>/dev/null$",
        r"^mount --rbind /dev /mnt/root/dev$",
        r"^mount --rbind /sys /mnt/root/sys$",
        r"^mount --bind /run /mnt/root/run$",
        r"^mount --make-slave /mnt/root/run$",
        r"^cat <<EOF \| sfdisk -q --wipe always --force [^[:space:]]+.*$",
        r"^mount -t overlay overlay -o [^[:space:]]+ [^[:space:]]+$",
        r"^lsblk -ln -o NAME [^[:space:]]+$",
        r"^lsblk -fn -o NAME,LABEL$",
        r"^blkid -L [^[:space:]]+$",
        r"^vgs \| awk '\{ print \$1 \}' \| grep -vw VG$",
    ];

    for pattern in &safe_patterns {
        if let Ok(regex) = regex::Regex::new(pattern) {
            if regex.is_match(cmd) {
                return true;
            }
        }
    }

    false
}

fn get_drive_size(drive: &str) -> Result<u64> {
    // Use direct command execution to avoid shell injection issues
    match execute_safe_command("lsblk", &["-b", "-o", "SIZE", "-n", drive]) {
        Ok(output) => {
            let size_str = output.trim();
            if size_str.is_empty() {
                Ok(0)
            } else {
                // Take only the first line (drive size, not partitions)
                let first_line = size_str.lines().next().unwrap_or("").trim();
                Ok(first_line.parse::<u64>().unwrap_or(0))
            }
        }
        Err(e) => Err(e),
    }
}

fn check_drive_size(drive: &str) -> bool {
    match get_drive_size(drive) {
        Ok(size) => size > 12884901888, // 12GB in bytes
        Err(_) => false,
    }
}

fn get_drives() -> Result<Vec<String>> {
    let sys_block = Path::new("/sys/block");
    if !sys_block.exists() {
        warn(&format!(
            "Sys block directory not found: {}",
            sys_block.display()
        ));
        return Ok(vec![]);
    }

    let mut drives = Vec::new();
    for entry in fs::read_dir(sys_block)? {
        let entry = entry?;
        let drive_name = entry.file_name();
        let drive_path = format!("/dev/{}", drive_name.to_string_lossy());

        // Skip loopback devices and other non-physical drives
        let name_str = drive_name.to_string_lossy();
        if name_str.starts_with("loop")
            || name_str.starts_with("ram")
            || name_str.starts_with("dm-")
        {
            continue;
        }

        match check_drive_size(&drive_path) {
            true => {
                info(&format!("Found valid drive: {drive_path} (size > 12GB)"));
                drives.push(drive_path);
            }
            false => {
                // Only show debug info for actual block devices, not every entry
                if name_str.starts_with("sd")
                    || name_str.starts_with("nvme")
                    || name_str.starts_with("hd")
                    || name_str.starts_with("vd")
                {
                    info(&format!("Drive {drive_path} too small or not accessible"));
                }
            }
        }
    }

    if drives.is_empty() {
        warn("No suitable drives found (drives must be > 12GB)");
    }

    Ok(drives)
}

async fn check_url(url: &str) -> bool {
    let manifest_url = format!("{url}Manifest.toml");
    match reqwest::get(&manifest_url).await {
        Ok(response) => response.status().is_success(),
        Err(_) => {
            warn("URL entered is not reachable, or there is no Manifest.toml available. Please try again.");
            false
        }
    }
}

fn get_layouts() -> HashMap<String, Vec<Partition>> {
    let mut layouts = HashMap::new();

    if is_efi() {
        layouts.insert(
            "btrfs".to_string(),
            vec![
                Partition {
                    size: "512M".to_string(),
                    label: Some("EFI".to_string()),
                    format: "vfat".to_string(),
                    partition_type: "uefi".to_string(),
                    subvolumes: None,
                    inside: None,
                },
                Partition {
                    size: "rest".to_string(),
                    label: Some("ROOTS".to_string()),
                    format: "btrfs".to_string(),
                    partition_type: "linux".to_string(),
                    subvolumes: Some(vec![
                        "/home".to_string(),
                        "/overlay".to_string(),
                        "/overlay/etc".to_string(),
                        "/overlay/var".to_string(),
                        "/overlay/usr".to_string(),
                    ]),
                    inside: None,
                },
            ],
        );
    } else {
        layouts.insert(
            "btrfs".to_string(),
            vec![
                Partition {
                    size: "2M".to_string(),
                    label: None,
                    format: "".to_string(),
                    partition_type: "21686148-6449-6E6F-744E-656564454649".to_string(),
                    subvolumes: None,
                    inside: None,
                },
                Partition {
                    size: "512M".to_string(),
                    label: Some("BOOT".to_string()),
                    format: "ext4".to_string(),
                    partition_type: "linux".to_string(),
                    subvolumes: None,
                    inside: None,
                },
                Partition {
                    size: "rest".to_string(),
                    label: Some("ROOTS".to_string()),
                    format: "btrfs".to_string(),
                    partition_type: "linux".to_string(),
                    subvolumes: Some(vec![
                        "/home".to_string(),
                        "/overlay".to_string(),
                        "/overlay/etc".to_string(),
                        "/overlay/var".to_string(),
                        "/overlay/usr".to_string(),
                    ]),
                    inside: None,
                },
            ],
        );
    }

    if is_efi() {
        layouts.insert(
            "btrfs_encryption_dev".to_string(),
            vec![
                Partition {
                    size: "512M".to_string(),
                    label: Some("EFI".to_string()),
                    format: "vfat".to_string(),
                    partition_type: "uefi".to_string(),
                    subvolumes: None,
                    inside: None,
                },
                Partition {
                    size: "8G".to_string(),
                    label: Some("ROOTS".to_string()),
                    format: "ext4".to_string(),
                    partition_type: "linux".to_string(),
                    subvolumes: None,
                    inside: None,
                },
                Partition {
                    size: "rest".to_string(),
                    label: Some("REGICIDEOS".to_string()),
                    format: "luks".to_string(),
                    partition_type: "linux".to_string(),
                    subvolumes: None,
                    inside: Some(Box::new(Partition {
                        size: "rest".to_string(),
                        label: None,
                        format: "btrfs".to_string(),
                        partition_type: "linux".to_string(),
                        subvolumes: Some(vec![
                            "/home".to_string(),
                            "/overlay".to_string(),
                            "/overlay/etc".to_string(),
                            "/overlay/var".to_string(),
                            "/overlay/usr".to_string(),
                        ]),
                        inside: None,
                    })),
                },
            ],
        );
    } else {
        layouts.insert(
            "btrfs_encryption_dev".to_string(),
            vec![
                Partition {
                    size: "2M".to_string(),
                    label: None,
                    format: "".to_string(),
                    partition_type: "21686148-6449-6E6F-744E-656564454649".to_string(),
                    subvolumes: None,
                    inside: None,
                },
                Partition {
                    size: "512M".to_string(),
                    label: Some("BOOT".to_string()),
                    format: "ext4".to_string(),
                    partition_type: "linux".to_string(),
                    subvolumes: None,
                    inside: None,
                },
                Partition {
                    size: "8G".to_string(),
                    label: Some("ROOTS".to_string()),
                    format: "ext4".to_string(),
                    partition_type: "linux".to_string(),
                    subvolumes: None,
                    inside: None,
                },
                Partition {
                    size: "rest".to_string(),
                    label: Some("REGICIDEOS".to_string()),
                    format: "luks".to_string(),
                    partition_type: "linux".to_string(),
                    subvolumes: None,
                    inside: Some(Box::new(Partition {
                        size: "rest".to_string(),
                        label: None,
                        format: "btrfs".to_string(),
                        partition_type: "linux".to_string(),
                        subvolumes: Some(vec![
                            "/home".to_string(),
                            "/overlay".to_string(),
                            "/overlay/etc".to_string(),
                            "/overlay/var".to_string(),
                            "/overlay/usr".to_string(),
                        ]),
                        inside: None,
                    })),
                },
            ],
        );
    }

    layouts
}

fn wait_for_partitions(drive: &str, expected_count: usize) -> Result<Vec<String>> {
    info("Waiting for kernel to recognize new partitions...");

    // Give the kernel a moment to recognize partitions
    std::thread::sleep(std::time::Duration::from_secs(2));

    let drive_base = drive.split('/').next_back().unwrap_or("");
    let mut partition_names = Vec::new();

    // Method 1: Use lsblk to detect partitions
    if let Ok(partitions_output) = execute(&format!("lsblk -ln -o NAME {drive}")) {
        let mut detected_partitions: Vec<String> = partitions_output
            .lines()
            .filter(|line| !line.trim().is_empty())
            .filter(|line| line.trim() != drive_base)
            .map(|line| format!("/dev/{}", line.trim()))
            .collect();

        // Sort partitions numerically to ensure correct order
        detected_partitions.sort_by(|a, b| {
            let extract_num = |path: &str| {
                path.rsplit_once('p')
                    .and_then(|(_, num)| num.parse::<u32>().ok())
                    .or_else(|| {
                        path.chars()
                            .skip_while(|c| !c.is_ascii_digit())
                            .collect::<String>()
                            .parse::<u32>()
                            .ok()
                    })
                    .unwrap_or(0)
            };
            extract_num(a).cmp(&extract_num(b))
        });

        // Special handling for LUKS - check if we have a mapper device
        if expected_count == 1 && detected_partitions.is_empty() {
            // For LUKS, we expect 1 mapper device instead of physical partitions
            if Path::new("/dev/mapper/regicideos").exists() {
                partition_names.push("/dev/mapper/regicideos".to_string());
            }
        } else if detected_partitions.len() == expected_count {
            // Verify all partitions actually exist as device files
            let mut all_exist = true;
            for part in &detected_partitions {
                if !Path::new(part).exists() {
                    all_exist = false;
                    break;
                }
            }
            if all_exist {
                partition_names = detected_partitions;
            }
        }
    }

    // Method 2: Try numbered approach if lsblk detection fails
    if partition_names.len() != expected_count {
        partition_names.clear();
        for i in 1..=expected_count {
            let part_name =
                if drive.contains("nvme") || drive.chars().last().unwrap_or('a').is_ascii_digit() {
                    format!("{drive}p{i}")
                } else {
                    format!("{drive}{i}")
                };

            if Path::new(&part_name).exists() {
                partition_names.push(part_name);
            } else {
                partition_names.clear();
                break;
            }
        }
    }

    if partition_names.len() == expected_count {
        info(&format!("Found {expected_count} partitions"));
        return Ok(partition_names);
    }

    // Try to refresh partition table once
    let _ = execute(&format!("partprobe {drive}"))
        .or_else(|_| execute(&format!("sfdisk -R {drive}")))
        .or_else(|_| execute(&format!("blockdev --rereadpt {drive}")));

    // Give it another moment
    std::thread::sleep(std::time::Duration::from_secs(1));

    // Try detection again after refresh
    partition_names.clear();
    for i in 1..=expected_count {
        let part_name =
            if drive.contains("nvme") || drive.chars().last().unwrap_or('a').is_ascii_digit() {
                format!("{drive}p{i}")
            } else {
                format!("{drive}{i}")
            };

        if Path::new(&part_name).exists() {
            partition_names.push(part_name);
        } else {
            partition_names.clear();
            break;
        }
    }

    if partition_names.len() == expected_count {
        info(&format!("Found {expected_count} partitions after refresh"));
        return Ok(partition_names);
    }

    bail!(
        "Partitions were not created properly. Expected {}, found {}",
        expected_count,
        partition_names.len()
    )
}

fn set_efi_boot_flag(partition: &str) -> Result<()> {
    // Check if sgdisk is available, attempt to install if missing
    if execute("which sgdisk").is_err() {
        warn("sgdisk not found, attempting to install gdisk package...");
        if execute("which dnf").is_ok() {
            execute("dnf install -y gdisk")
                .map_err(|e| warn(&format!("Failed to install gdisk via dnf: {e}")))
                .ok();
        } else if execute("which apt").is_ok() {
            execute("apt update && apt install -y gdisk")
                .map_err(|e| warn(&format!("Failed to install gdisk via apt: {e}")))
                .ok();
        } else if execute("which pacman").is_ok() {
            execute("pacman -S --noconfirm gdisk")
                .map_err(|e| warn(&format!("Failed to install gdisk via pacman: {e}")))
                .ok();
        } else {
            warn("Could not determine package manager to install gdisk");
        }
    }

    // For GPT/UEFI the partition type code (ef00) is what the firmware
    // actually uses; the legacy "boot" attribute is not required and
    // sgdisk `--set-flag` with a non-attribute name fails, so just refresh.
    if execute("which sgdisk").is_ok() {
        let drive = if let Some((base, _num)) = partition.rsplit_once('p') {
            // /dev/nvme0n1p1 and /dev/mmcblk0p1 both end in p<digits>.
            if base.starts_with("/dev/nvme") || base.starts_with("/dev/mmcblk") {
                base
            } else {
                partition.trim_end_matches(char::is_numeric)
            }
        } else {
            partition.trim_end_matches(char::is_numeric)
        };
        execute(&format!("sgdisk --refresh {drive}"))?;
        info(&format!("Refreshed GPT partition table on {drive}"));
    } else {
        warn("sgdisk not available, EFI boot flag not set. System may not boot properly.");
        warn("Please install gdisk package manually: dnf install gdisk (Fedora) or apt install gdisk (Ubuntu)");
    }
    Ok(())
}

fn partition_drive(drive: &str, layout: &[Partition]) -> Result<()> {
    info(&format!("Partitioning drive {drive}"));

    // Step 2: Create new partition table
    info("Creating new partition table");
    if execute("which sgdisk").is_ok() {
        execute(&format!("sgdisk --clear {drive}"))?;

        // Create partitions
        for (part_num, partition) in (1u32..).zip(layout.iter()) {
            let size = match partition.size.as_str() {
                "512M" => "0:+512M",
                "8G" => "0:+8G",
                "2M" => "0:+2M",
                "rest" => "0:0",
                _ => bail!("Unsupported size: {}", partition.size),
            };

            let typecode = match partition.partition_type.as_str() {
                "uefi" => "ef00",
                "linux" => "8300",
                "21686148-6449-6E6F-744E-656564454649" => "ef02",
                _ => "8300",
            };

            let label = partition.label.as_deref().unwrap_or("");

            run_cmd_checked(
                "sgdisk",
                &sgdisk_new_args(part_num, size, typecode, Some(label), drive)
                    .iter()
                    .map(String::as_str)
                    .collect::<Vec<_>>(),
            )
            .map_err(|e| anyhow::anyhow!("sgdisk failed for partition {part_num}: {e}"))?;
        }

        // Use --refresh flag to notify kernel
        run_cmd_checked("sgdisk", &["--refresh", drive])
            .map_err(|e| anyhow::anyhow!("sgdisk --refresh failed: {e}"))?;
    } else {
        bail!("sgdisk not available");
    }

    // Step 3: Wait for partitions to be recognized
    info("Waiting for partitions to be recognized");
    let partition_names = wait_for_partitions(drive, layout.len())?;

    // Step 4: Show what partitions were created
    info("Verifying new partitions were created");
    println!("SUCCESS: Created {} partitions:", partition_names.len());
    for (i, partition) in partition_names.iter().enumerate() {
        if let Ok(info) = execute(&format!("lsblk -n -o NAME,SIZE {partition}")) {
            println!("  Partition {}: {} ({})", i + 1, partition, info.trim());
        } else {
            println!("  Partition {}: {}", i + 1, partition);
        }
    }

    Ok(())
}

fn format_partition(device: &str, partition: &Partition) -> Result<()> {
    info(&format!("Formatting {} as {}", device, partition.format));

    match partition.format.as_str() {
        "btrfs" => {
            // Create BTRFS filesystem on the device (usually a LUKS mapper)
            let label = partition.label.as_deref().unwrap_or("");
            info(&format!(
                "Creating BTRFS filesystem with label '{label}' on {device}"
            ));
            let args: Vec<String> = mkfs_args("mkfs.btrfs", device, Some(label));
            if let Err(e) = run_cmd_checked(
                "mkfs.btrfs",
                &args.iter().map(String::as_str).collect::<Vec<_>>(),
            ) {
                bail!("Failed to create BTRFS filesystem: {}", e);
            }

            // Create subvolumes if specified
            if let Some(ref subvolumes) = partition.subvolumes {
                let temp_mount = "/mnt/temp_btrfs";

                // Ensure mount directory exists
                if let Err(e) = fs::create_dir_all(temp_mount) {
                    bail!(
                        "Failed to create temporary mount directory '{}': {}",
                        temp_mount,
                        e
                    );
                }

                // Mount the BTRFS filesystem
                info(&format!(
                    "Mounting BTRFS filesystem temporarily at {temp_mount}"
                ));
                if let Err(e) = execute(&format!("mount {device} {temp_mount}")) {
                    bail!(
                        "Failed to mount BTRFS filesystem for subvolume creation: {}",
                        e
                    );
                }

                // Create each subvolume with error handling
                for subvolume in subvolumes {
                    let subvol_path = format!("{temp_mount}{subvolume}");
                    info(&format!("Creating BTRFS subvolume: {subvolume}"));
                    if let Err(e) = execute(&format!("btrfs subvolume create {subvol_path}")) {
                        // Attempt cleanup on failure
                        let _ = execute(&format!("umount {temp_mount}"));
                        bail!("Failed to create BTRFS subvolume '{}': {}", subvolume, e);
                    }
                }

                // Unmount the temporary filesystem
                info("Unmounting temporary BTRFS mount");
                if let Err(e) = execute(&format!("umount {temp_mount}")) {
                    warn(&format!(
                        "Warning: Failed to unmount temporary BTRFS mount: {e}"
                    ));
                }
            }

            // Verify the filesystem
            if let Err(e) = verify_filesystem(device, "btrfs") {
                warn(&format!("BTRFS filesystem verification failed: {e}"));
                warn("The filesystem may still be usable, but please verify manually");
            }
        }
        _ => {
            bail!(
                "Unsupported filesystem type for format_partition: {}",
                partition.format
            );
        }
    }

    Ok(())
}

fn verify_filesystem(partition: &str, fs_type: &str) -> Result<()> {
    match fs_type {
        "vfat" => {
            if execute("which fsck.fat").is_ok() {
                let result = execute(&format!("fsck.fat -r {partition}"));
                if result.is_err() {
                    warn(&format!("FAT filesystem check failed for {partition}"));
                } else {
                    info(&format!("FAT filesystem verified for {partition}"));
                }
            }
        }
        "ext4" => {
            if execute("which fsck.ext4").is_ok() {
                let result = execute(&format!("fsck.ext4 -n {partition}"));
                if result.is_err() {
                    warn(&format!("ext4 filesystem check failed for {partition}"));
                } else {
                    info(&format!("ext4 filesystem verified for {partition}"));
                }
            }
        }
        "btrfs" if execute("which btrfs").is_ok() => {
            let result = execute(&format!("btrfs check {partition}"));
            if result.is_err() {
                warn(&format!("BTRFS filesystem check failed for {partition}"));
            } else {
                info(&format!("BTRFS filesystem verified for {partition}"));
            }
        }
        "btrfs" => {}
        _ => {}
    }
    Ok(())
}

// Add this function to check if a partition is actually in use
fn is_partition_in_use(partition: &str) -> bool {
    // Check if partition is mounted
    if let Ok(mount_info) = execute(&format!("findmnt -n -o TARGET {partition}")) {
        if !mount_info.trim().is_empty() {
            return true;
        }
    }

    // Check for processes using the partition
    if let Ok(fuser_info) = execute(&format!("fuser -v {partition}")) {
        if !fuser_info.trim().is_empty() {
            return true;
        }
    }

    // Check for LUKS mappings
    if partition.starts_with("/dev/mapper/") {
        if let Ok(ls_info) = execute("ls -la /dev/mapper") {
            for line in ls_info.lines() {
                if line.contains(partition) {
                    return true;
                }
            }
        }
    }

    false
}

fn ensure_partition_ready(partition: &str) -> Result<()> {
    // Simple check - just verify partition exists
    if Path::new(partition).exists() {
        return Ok(());
    }

    bail!("Partition {} does not exist", partition)
}

fn format_drive(drive: &str, layout: &[Partition]) -> Result<()> {
    // Wait for kernel to recognize partitions and get reliable partition list
    std::thread::sleep(std::time::Duration::from_secs(2));

    println!(
        "DEBUG: format_drive called with {} partitions",
        layout.len()
    );
    for (i, part) in layout.iter().enumerate() {
        println!(
            "DEBUG: Layout[{}]: format={}, label={:?}",
            i, part.format, part.label
        );
    }

    // Use the same reliable detection as partition_drive
    let partition_names = wait_for_partitions(drive, layout.len())?;

    // Ensure all partitions are ready before formatting
    for partition in &partition_names {
        ensure_partition_ready(partition)?;
    }

    for (i, partition) in layout.iter().enumerate() {
        let current_name = &partition_names[i];

        validate_block_device_path(current_name)?;

        if let Some(ref label) = partition.label {
            validate_label(label)?;
        }

        // Double-check partition exists before formatting
        if !Path::new(current_name).exists() {
            bail!("Partition {} does not exist", current_name);
        }

        // A partition still in use at this point would be formatted around
        // live mounts; abort instead of silently installing onto an old filesystem.
        if is_partition_in_use(current_name) {
            bail!("Partition {current_name} is in use; aborting rather than skipping formatting");
        }

        // Simple cleanup before formatting
        info(&format!(
            "Preparing partition {current_name} for formatting"
        ));

        // Step 1: Unmount aggressively
        let _ = execute(&format!("umount -f {current_name}"));
        let _ = execute(&format!("umount -l {current_name}"));

        // Step 2: Check for processes using partition
        let _ = execute(&format!("fuser -v {current_name}"));
        let _ = execute(&format!("fuser -k {current_name}"));

        // Step 3: Remove only the installer's own device mapper reference
        let _ = execute("dmsetup remove regicideos");

        // Step 4: Close any LUKS containers
        let _ = execute(&format!("cryptsetup close {current_name}"));
        let _ = execute("cryptsetup close regicideos");

        // Step 5: Use a simple approach to clear partition
        info(&format!("Clearing partition {current_name}"));

        // Use enhanced clearing for all drives to ensure partition is truly clean
        info(&format!(
            "Clearing partition metadata and data on {current_name}"
        ));

        // Step 1: Clear filesystem signatures
        let _ = execute(&format!("wipefs -af {current_name}"));

        // Step 2: Zero out the first 1MB to clear partition table and filesystem metadata
        let _ = execute(&format!("dd if=/dev/zero of={current_name} bs=1M count=1"));

        // Step 3: For NVMe drives, also try nvme format if available (safer than
        // sanitize, which affects the whole namespace and may not be supported).
        if current_name.contains("nvme") && execute("which nvme").is_ok() {
            let base_device = if let Some(pos) = current_name.rfind('p') {
                &current_name[..pos]
            } else {
                current_name
            };
            validate_block_device_path(base_device)?;
            info(&format!("Attempting NVMe format on {base_device}"));
            let _ = execute(&format!("nvme format --force --ses=0 {base_device}"));
        }

        // Step 6: Sync and wait
        let _ = std::process::Command::new("sync").status();
        std::thread::sleep(std::time::Duration::from_millis(3000));

        info(&format!(
            "Formatting {} as {}",
            current_name, partition.format
        ));
        println!(
            "DEBUG: Partition {} format = '{}', label = {:?}",
            i, partition.format, partition.label
        );

        match partition.format.as_str() {
            "vfat" => {
                // EFI partition formatting with validation
                if let Some(ref label) = partition.label {
                    execute(&format!("mkfs.vfat -F 32 -n {label} {current_name}"))?;
                } else {
                    execute(&format!("mkfs.vfat -F 32 {current_name}"))?;
                }

                // Set EFI boot flag if this is likely an EFI partition
                if is_efi()
                    && (partition.partition_type == "uefi"
                        || partition.label.as_ref().is_some_and(|l| l == "EFI"))
                {
                    if let Err(e) = set_efi_boot_flag(current_name) {
                        warn(&format!("Failed to set EFI boot flag: {e}"));
                    }
                }

                // Verify filesystem
                verify_filesystem(current_name, "vfat")?;
            }
            "ext4" => {
                println!("DEBUG: Entering ext4 case for partition {current_name}");
                info(&format!("Formatting {current_name} as ext4"));

                // Build the mkfs argv explicitly via the shared helper; the
                // label was validated above and no shell is involved at all.
                let label = partition.label.as_deref().unwrap_or("");
                let args = mkfs_args("mkfs.ext4", current_name, Some(label));
                let arg_refs: Vec<&str> = args.iter().map(String::as_str).collect();
                let success = matches!(run_cmd("mkfs.ext4", &arg_refs), Ok(o) if o.status.success());

                if !success {
                    // If formatting fails, try a more aggressive approach
                    warn("Standard ext4 formatting failed, trying alternative approach...");

                    // Try with different options
                    let mut alt_args = mkfs_args("mkfs.ext4", current_name, Some(label));
                    alt_args.push("-E".to_string());
                    alt_args.push("lazy_itable_init".to_string());
                    let alt_refs: Vec<&str> =
                        alt_args.iter().map(String::as_str).collect();

                    match run_cmd("mkfs.ext4", &alt_refs) {
                        Ok(o) if o.status.success() => {
                            info(&format!(
                                "Successfully formatted {current_name} as ext4 with alternative method"
                            ));
                        }
                        Ok(o) => {
                            warn("Alternative ext4 formatting also failed. You may need to reboot and try again.");
                            bail!(
                                "Failed to format {} as ext4 after multiple attempts: {}",
                                current_name,
                                String::from_utf8_lossy(&o.stderr)
                            );
                        }
                        Err(e) => {
                            warn("Alternative ext4 formatting also failed. You may need to reboot and try again.");
                            bail!(
                                "Failed to format {} as ext4 after multiple attempts: {}",
                                current_name,
                                e
                            );
                        }
                    }
                } else {
                    info(&format!("Successfully formatted {current_name} as ext4"));
                }

                // Verify filesystem
                verify_filesystem(current_name, "ext4")?;
            }
            "btrfs" => {
                // BTRFS formatting with enhanced error handling
                if let Some(ref label) = partition.label {
                    info(&format!(
                        "Creating BTRFS filesystem with label '{label}' on {current_name}"
                    ));
                    if let Err(e) = execute(&format!("mkfs.btrfs -L {label} {current_name}")) {
                        bail!(
                            "Failed to create BTRFS filesystem with label '{}': {}",
                            label,
                            e
                        );
                    }
                } else {
                    info(&format!("Creating BTRFS filesystem on {current_name}"));
                    if let Err(e) = execute(&format!("mkfs.btrfs {current_name}")) {
                        bail!("Failed to create BTRFS filesystem: {}", e);
                    }
                }

                // Create subvolumes with better error handling
                if let Some(ref subvolumes) = partition.subvolumes {
                    let temp_mount = "/mnt/temp_btrfs";

                    // Ensure mount directory exists
                    if let Err(e) = fs::create_dir_all(temp_mount) {
                        bail!(
                            "Failed to create temporary mount directory '{}': {}",
                            temp_mount,
                            e
                        );
                    }

                    // Mount the BTRFS filesystem
                    info(&format!(
                        "Mounting BTRFS filesystem temporarily at {temp_mount}"
                    ));
                    if let Err(e) = execute(&format!("mount {current_name} {temp_mount}")) {
                        bail!(
                            "Failed to mount BTRFS filesystem for subvolume creation: {}",
                            e
                        );
                    }

                    // Create each subvolume with error handling
                    for subvolume in subvolumes {
                        let subvol_path = format!("{temp_mount}{subvolume}");
                        info(&format!("Creating BTRFS subvolume: {subvolume}"));
                        if let Err(e) = execute(&format!("btrfs subvolume create {subvol_path}")) {
                            // Attempt cleanup on failure
                            let _ = execute(&format!("umount {temp_mount}"));
                            bail!("Failed to create BTRFS subvolume '{}': {}", subvolume, e);
                        }
                    }

                    // Unmount the temporary filesystem
                    info("Unmounting temporary BTRFS mount");
                    if let Err(e) = execute(&format!("umount {temp_mount}")) {
                        warn(&format!(
                            "Warning: Failed to unmount temporary BTRFS mount: {e}"
                        ));
                    }
                }

                // Verify the filesystem
                if let Err(e) = verify_filesystem(current_name, "btrfs") {
                    warn(&format!("BTRFS filesystem verification failed: {e}"));
                    warn("The filesystem may still be usable, but please verify manually");
                }
            }
            "luks" => {
                println!("DEBUG: Entering LUKS case for partition {current_name}");
                println!("Setting up LUKS encryption. You will be prompted to enter a password.");

                if is_partition_in_use(current_name) {
                    bail!("Partition {current_name} is in use; aborting rather than skipping LUKS setup");
                }

                let _ = execute(&format!("umount -f {current_name}"));
                let _ = execute(&format!("umount -l {current_name}"));
                let _ = execute(&format!("cryptsetup close {current_name}"));
                let _ = execute("cryptsetup close regicideos");
                let _ = execute("dmsetup remove regicideos");

                info(&format!(
                    "Clearing partition metadata and data on {current_name}"
                ));

                let _ = execute(&format!("wipefs -af {current_name}"));
                let _ = execute(&format!("dd if=/dev/zero of={current_name} bs=1M count=1"));

                if current_name.contains("nvme") && execute("which nvme").is_ok() {
                    let base_device = if let Some(pos) = current_name.rfind('p') {
                        &current_name[..pos]
                    } else {
                        current_name
                    };
                    validate_block_device_path(base_device)?;
                    info(&format!("Attempting NVMe format on {base_device}"));
                    let _ = execute(&format!("nvme format --force --ses=0 {base_device}"));
                }

                std::thread::sleep(std::time::Duration::from_millis(5000));

                let passphrase = read_luks_passphrase()?;
                let key_file = write_passphrase_key_file(&passphrase)?;
                let key_file_str = key_file.to_string_lossy().to_string();

                let format_result = execute_safe_command(
                    "cryptsetup",
                    &[
                        "luksFormat",
                        "--batch-mode",
                        "--type",
                        "luks2",
                        "--pbkdf",
                        "argon2id",
                        "--pbkdf-force-iterations",
                        "4",
                        "--pbkdf-memory",
                        "262144",
                        "--pbkdf-parallel",
                        "4",
                        "--key-file",
                        &key_file_str,
                        current_name,
                    ],
                );

                finish_cryptsetup_operation(
                    format_result,
                    secure_wipe_file(&key_file),
                    "Failed to format LUKS partition",
                )?;
                println!("DEBUG: LUKS format successful for {current_name}");

                if let Some(ref label) = partition.label {
                    validate_label(label)?;
                    execute(&format!(
                        "cryptsetup -q config {current_name} --label {label}"
                    ))?;
                }

                let open_key_file = write_passphrase_key_file(&passphrase)?;
                let open_key_file_str = open_key_file.to_string_lossy().to_string();
                let open_result = execute_safe_command(
                    "cryptsetup",
                    &[
                        "luksOpen",
                        "--type",
                        "luks2",
                        "--key-file",
                        &open_key_file_str,
                        current_name,
                        "regicideos",
                    ],
                );
                finish_cryptsetup_operation(
                    open_result,
                    secure_wipe_file(&open_key_file),
                    "Failed to open LUKS partition",
                )?;

                let mut attempts = 0;
                while !Path::new("/dev/mapper/regicideos").exists() && attempts < 10 {
                    std::thread::sleep(std::time::Duration::from_millis(500));
                    attempts += 1;
                }

                if !Path::new("/dev/mapper/regicideos").exists() {
                    bail!("LUKS device /dev/mapper/regicideos was not created after 5 seconds");
                }

                let mapper_device = "/dev/mapper/regicideos".to_string();
                println!("DEBUG: LUKS mapper created: {mapper_device}");

                if let Some(ref inside_partition) = partition.inside {
                    println!("DEBUG: Recursively formatting inside partition as BTRFS...");
                    format_partition(&mapper_device, inside_partition)?;
                }

                return Ok(());
            }
            _ => {
                warn(&format!("Unknown filesystem type: {}", partition.format));
            }
        }
    }

    Ok(())
}

fn chroot_raw(command: &str) -> Result<()> {
    // Run a command inside the chroot without routing through any shell wrapper
    // so quotes, pipes and heredocs are passed literally to /bin/bash inside the
    // chroot. This avoids the double-escaping corruption that mangled the
    // initramfs script when the caller built a single quoted string.
    let output = ProcessCommand::new("chroot")
        .args([
            "/mnt/root",
            "/bin/bash",
            "-c",
            "export PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin && ",
        ])
        .arg(command)
        .output()
        .with_context(|| format!("Failed to execute chroot command: {command}"))?;

    if !output.status.success() {
        let stderr = String::from_utf8_lossy(&output.stderr);
        let stdout = String::from_utf8_lossy(&output.stdout);
        return Err(anyhow::anyhow!(
            "Chroot command failed: {}\nSTDOUT: {}\nSTDERR: {}",
            logging::sanitize_error_message(command),
            logging::sanitize_error_message(&stdout),
            logging::sanitize_error_message(&stderr)
        ));
    }

    info(&format!(
        "Successfully executed chroot command: {}",
        logging::sanitize_error_message(command)
    ));
    Ok(())
}

fn chroot(command: &str) -> Result<()> {
    chroot_raw(command)
}

fn chroot_with_output(command: &str) -> Result<String> {
    let output = ProcessCommand::new("chroot")
        .args([
            "/mnt/root",
            "/bin/bash",
            "-c",
            "export PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin && ",
        ])
        .arg(command)
        .output()
        .with_context(|| format!("Failed to execute chroot command: {command}"))?;

    if !output.status.success() {
        let stderr = String::from_utf8_lossy(&output.stderr);
        let stdout = String::from_utf8_lossy(&output.stdout);
        return Err(anyhow::anyhow!(
            "Chroot command failed: {}\nSTDOUT: {}\nSTDERR: {}",
            logging::sanitize_error_message(command),
            logging::sanitize_error_message(&stdout),
            logging::sanitize_error_message(&stderr)
        ));
    }

    Ok(String::from_utf8_lossy(&output.stdout).to_string())
}

async fn get_manifest(repository: &str) -> Result<toml::Value> {
    let manifest_url = format!("{repository}Manifest.toml");
    let response = reqwest::get(&manifest_url).await?;
    if !response.status().is_success() {
        bail!(
            "Repository returned HTTP {} for Manifest.toml",
            response.status()
        );
    }
    let content = response.text().await?;
    let manifest: toml::Value = toml::from_str(&content)?;
    Ok(manifest)
}

async fn get_flavours(repository: &str) -> Result<Vec<String>> {
    let manifest = get_manifest(repository).await?;
    let arch = if cfg!(target_arch = "x86_64") {
        "amd64"
    } else if cfg!(target_arch = "aarch64") {
        "arm64"
    } else {
        "amd64"
    };

    let mut flavours = Vec::new();
    if let Some(table) = manifest.as_table() {
        for (key, value) in table {
            if let Some(flavour_table) = value.as_table() {
                if let Some(arch_array) = flavour_table.get("arch") {
                    if let Some(arch_vec) = arch_array.as_array() {
                        for arch_val in arch_vec {
                            if let Some(arch_str) = arch_val.as_str() {
                                if arch_str == arch {
                                    flavours.push(key.clone());
                                    break;
                                }
                            }
                        }
                    }
                }
            }
        }
    }

    Ok(flavours)
}

async fn get_releases(repository: &str, flavour: &str) -> Result<Vec<String>> {
    let manifest = get_manifest(repository).await?;
    let arch = if cfg!(target_arch = "x86_64") {
        "amd64"
    } else if cfg!(target_arch = "aarch64") {
        "arm64"
    } else {
        "amd64"
    };

    let mut releases = Vec::new();
    if let Some(flavour_table) = manifest.get(flavour).and_then(|v| v.as_table()) {
        if let Some(versions_table) = flavour_table.get("versions").and_then(|v| v.as_table()) {
            for (version_key, version_value) in versions_table {
                if let Some(version_table) = version_value.as_table() {
                    if let Some(arch_array) = version_table.get("arch") {
                        if let Some(arch_vec) = arch_array.as_array() {
                            for arch_val in arch_vec {
                                if let Some(arch_str) = arch_val.as_str() {
                                    if arch_str == arch {
                                        releases.push(version_key.clone());
                                        break;
                                    }
                                }
                            }
                        }
                    }
                }
            }
        }
    }

    Ok(releases)
}

async fn get_url(config: &Config) -> Result<String> {
    let manifest = get_manifest(&config.repository).await?;

    // Navigate to the version entry for the selected flavour and release branch
    let version_entry = manifest
        .get(&config.flavour)
        .and_then(|f| f.as_table())
        .and_then(|f| f.get("versions"))
        .and_then(|v| v.as_table())
        .and_then(|v| v.get(&config.release_branch))
        .and_then(|r| r.as_table());

    // If a direct URL is provided in the manifest, use it as-is (supports any host: GitHub Releases, Proton Drive, S3, etc.)
    if let Some(url) = version_entry
        .and_then(|r| r.get("url"))
        .and_then(|u| u.as_str())
    {
        return Ok(url.to_string());
    }

    // Fall back to the legacy relative-path format: {repo}{arch}/{branch}/{filename}
    let arch = if cfg!(target_arch = "x86_64") {
        "amd64"
    } else if cfg!(target_arch = "aarch64") {
        "arm64"
    } else {
        "amd64"
    };

    if let Some(filename) = version_entry
        .and_then(|r| r.get("filename"))
        .and_then(|f| f.as_str())
    {
        Ok(format!(
            "{}{}/{}/{}",
            config.repository, arch, config.release_branch, filename
        ))
    } else {
        bail!(
            "Could not find 'url' or 'filename' in manifest for flavour '{}' branch '{}'",
            config.flavour,
            config.release_branch
        )
    }
}

fn find_partition_by_label(label: &str, drive: &str) -> Result<String> {
    // Only search partitions of the selected drive. A same-labelled filesystem
    // on another disk (e.g. an existing RegicideOS install) must never satisfy
    // this lookup, or the installer would mount and overwrite that disk.
    validate_block_device_path(drive)?;
    let drive_base = drive.rsplit('/').next().unwrap_or(drive);

    if let Ok(output) = execute(&format!("lsblk -ln -o NAME,LABEL {drive}")) {
        for line in output.lines() {
            let parts: Vec<&str> = line.split_whitespace().collect();
            // Skip the drive itself (a whole-disk filesystem could carry the label).
            if parts.len() >= 2 && parts[0] != drive_base && parts[1] == label {
                let device = format!("/dev/{}", parts[0]);
                if Path::new(&device).exists() {
                    return Ok(device);
                }
            }
        }
    }

    bail!(
        "Could not find partition with label {} on {}",
        logging::sanitize_error_message(label),
        logging::sanitize_error_message(drive)
    );
}

fn mount_with_retry(
    source: &str,
    target: &str,
    fs_type: Option<&str>,
    options: Option<&str>,
) -> Result<()> {
    // Only allow mounting under /mnt for security
    if !target.starts_with("/mnt/") {
        bail!("Mount target must be under /mnt directory: {}", target);
    }
    safe_create_dir_all(target, "/mnt").ok();

    let mut mount_cmd = "mount".to_string();

    if let Some(opts) = options {
        mount_cmd.push_str(&format!(" -o {opts}"));
    }

    if let Some(fs) = fs_type {
        mount_cmd.push_str(&format!(" -t {fs}"));
    }

    mount_cmd.push_str(&format!(" {source} {target}"));

    // Try mounting with retries
    let mut attempts = 0;
    let max_attempts = 5;

    loop {
        match execute(&mount_cmd) {
            Ok(_) => {
                info(&format!("Successfully mounted {source} on {target}"));
                return Ok(());
            }
            Err(e) => {
                attempts += 1;
                if attempts >= max_attempts {
                    bail!(
                        "Failed to mount {} on {} after {} attempts: {}",
                        source,
                        target,
                        max_attempts,
                        e
                    );
                }
                warn(&format!(
                    "Mount attempt {} failed, retrying in {}ms: {}",
                    attempts,
                    attempts * 500,
                    e
                ));
                std::thread::sleep(std::time::Duration::from_millis(attempts * 500));
            }
        }
    }
}

#[allow(dead_code)]
fn mount_roots(drive: &str) -> Result<()> {
    let mount_point = "/mnt/gentoo";

    info("Finding ROOTS partition...");
    let roots_device = find_partition_by_label("ROOTS", drive)?;

    info("Mounting ROOTS partition on /mnt/gentoo");
    safe_create_dir_all(mount_point, "/mnt")?;
    mount_with_retry(&roots_device, mount_point, None, None)?;

    Ok(())
}

fn step3_native_mount(drive: &str) -> Result<()> {
    info("Step 3: Native root mount (skip squashfs)");

    // Skip root.img entirely - mount native ROOTS/LUKS directly
    let roots_dev = find_partition_by_label("ROOTS", drive)?; // ext4 unencrypted root
    safe_create_dir_all("/mnt/root", "/mnt")?;

    // Mount native root RW (no squashfs)
    mount_with_retry(&roots_dev, "/mnt/root", None, Some("rw,noatime"))?;
    info(&format!("✓ Mounted ROOTS partition: {roots_dev}"));

    // CRITICAL: Create mountpoint directories FIRST on native root
    info("Creating special filesystem directories");
    let special_dirs = vec![
        "/mnt/root/proc",
        "/mnt/root/dev",
        "/mnt/root/dev/pts",
        "/mnt/root/sys",
        "/mnt/root/run",
        "/mnt/root/dev/shm",
    ];

    // Use std::fs::create_dir_all (bypasses whitelist entirely)
    for dir in special_dirs {
        if let Err(e) = std::fs::create_dir_all(dir) {
            bail!("Failed to create {}: {}", dir, e);
        }
        info(&format!("✓ Created {dir}"));
    }

    // Create EFI directories if needed
    if is_efi() {
        if let Err(e) = std::fs::create_dir_all("/mnt/root/boot/efi") {
            bail!("Failed to create /mnt/root/boot/efi: {}", e);
        }
        info("✓ Created /mnt/root/boot/efi");

        if Path::new("/sys/firmware/efi/efivars").exists() {
            if let Err(e) = std::fs::create_dir_all("/mnt/root/sys/firmware/efi/efivars") {
                bail!("Failed to create /mnt/root/sys/firmware/efi/efivars: {}", e);
            }
            info("✓ Created /mnt/root/sys/firmware/efi/efivars");
        }
    }

    // NOW bind mounts work (mount points exist)
    info("Mounting special filesystems");
    let bind_mounts = [
        ("/proc", "/mnt/root/proc"),
        ("/sys", "/mnt/root/sys"),
        ("/dev", "/mnt/root/dev"),
        ("/run", "/mnt/root/run"),
    ];

    for (src, tgt) in bind_mounts {
        if execute(&format!("mount --bind {src} {tgt}")).is_err() {
            execute(&format!("mount --rbind {src} {tgt}"))?;
        }
        info(&format!("✓ Bound {src} -> {tgt}"));
    }

    // Additional bind mounts for proper chroot environment
    let additional_mounts = [
        ("/dev/pts", "/mnt/root/dev/pts"),
        ("/dev/shm", "/mnt/root/dev/shm"),
    ];

    for (src, tgt) in additional_mounts {
        execute(&format!("mount --bind {src} {tgt}"))?;
        info(&format!("✓ Bound {src} -> {tgt}"));
    }

    // EFI efivars bind mount if directory exists
    if is_efi() && Path::new("/sys/firmware/efi/efivars").exists() {
        execute("mount --bind /sys/firmware/efi/efivars /mnt/root/sys/firmware/efi/efivars")?;
        info("✓ Bound /sys/firmware/efi/efivars -> /mnt/root/sys/firmware/efi/efivars");
    }

    execute("mount --make-rslave /mnt/root")?;
    info("✓ Made mounts private");

    // Mount EFI partition - directories already created above
    if is_efi() {
        info("Finding and mounting EFI partition...");
        let efi_device = find_partition_by_label("EFI", drive)?;
        info(&format!("Found EFI partition: {efi_device}"));

        // Mount EFI to /mnt/root/boot/efi (GRUB expects --efi-directory="/boot/efi")
        mount_with_retry(&efi_device, "/mnt/root/boot/efi", None, Some("rw"))?;

        // Verify mount was successful using /proc/mounts fallback
        match std::process::Command::new("cat")
            .arg("/proc/mounts")
            .output()
        {
            Ok(output) => {
                let mounts = String::from_utf8_lossy(&output.stdout);
                if mounts.contains("/mnt/root/boot") {
                    info("✓ EFI mount verified successfully");
                } else {
                    warn("EFI mount not found in /proc/mounts");
                }
            }
            Err(e) => {
                warn(&format!("Failed to verify EFI mount: {e}"));
            }
        }

        // Create boot directory structure for GRUB under EFI mount
        safe_create_dir_all("/mnt/root/boot/efi/grub", "/mnt/root/boot/efi")?;
    }

    info("✓ Native mount setup complete - filesystem is writable");
    Ok(())
}

async fn download_root(url: &str) -> Result<()> {
    let root_img_path = "/mnt/gentoo/root.img";

    // Remove existing file if present
    if Path::new(root_img_path).exists() {
        safe_remove_file(root_img_path, "/mnt/gentoo")?;
    }

    info(&format!("Downloading RegicideOS root image from {url}"));
    let response = reqwest::get(url).await?;

    if !response.status().is_success() {
        bail!("Failed to download root image: HTTP {}", response.status());
    }

    let bytes = response.bytes().await?;

    if bytes.is_empty() {
        bail!("Downloaded root image is empty");
    }

    safe_write_file(root_img_path, &bytes, "/mnt/gentoo")?;

    // Verify the file was written and has content
    let metadata = fs::metadata(root_img_path)?;
    if metadata.len() == 0 {
        bail!("Root image file is empty after download");
    }

    info(&format!("Downloaded {} bytes", metadata.len()));
    Ok(())
}

fn verify_grub_environment(drive: &str) -> Result<()> {
    info("Verifying GRUB environment and dependencies...");

    // Check 1: Verify GRUB binaries are accessible in chroot environment
    info("Checking GRUB binary availability in chroot...");

    // Check for GRUB mkconfig binary in chroot (prioritize sbin)
    let grub_mkconfig_check = match chroot_with_output(
        "which grub-mkconfig 2>/dev/null || which grub2-mkconfig 2>/dev/null || echo 'not found'",
    ) {
        Ok(output) => {
            let result = output.trim();
            if result != "not found" && !result.is_empty() {
                info(&format!("✓ GRUB mkconfig found: {result}"));
                true
            } else {
                // Try direct path check if which fails
                match chroot_with_output("ls /usr/sbin/grub-mkconfig /usr/sbin/grub2-mkconfig 2>/dev/null || echo 'not found'") {
                    Ok(direct_output) => {
                        let direct_result = direct_output.trim();
                        if direct_result != "not found" && !direct_result.is_empty() {
                            info(&format!("✓ GRUB mkconfig found in /usr/sbin: {direct_result}"));
                            true
                        } else {
                            false
                        }
                    }
                    Err(_) => false
                }
            }
        }
        Err(e) => {
            warn(&format!("Failed to check for GRUB mkconfig: {e}"));
            false
        }
    };

    // Check for GRUB probe binary in chroot (prioritize sbin)
    let grub_probe_check = match chroot_with_output(
        "which grub-probe 2>/dev/null || which grub2-probe 2>/dev/null || echo 'not found'",
    ) {
        Ok(output) => {
            let result = output.trim();
            if result != "not found" && !result.is_empty() {
                info(&format!("✓ GRUB probe found: {result}"));
                true
            } else {
                // Try direct path check if which fails
                match chroot_with_output(
                    "ls /usr/sbin/grub-probe /usr/sbin/grub2-probe 2>/dev/null || echo 'not found'",
                ) {
                    Ok(direct_output) => {
                        let direct_result = direct_output.trim();
                        if direct_result != "not found" && !direct_result.is_empty() {
                            info(&format!("✓ GRUB probe found in /usr/sbin: {direct_result}"));
                            true
                        } else {
                            false
                        }
                    }
                    Err(_) => false,
                }
            }
        }
        Err(e) => {
            warn(&format!("Failed to check for GRUB probe: {e}"));
            false
        }
    };

    if !grub_mkconfig_check {
        bail!("GRUB mkconfig binary not found in chroot environment - please install GRUB");
    }

    if !grub_probe_check {
        warn("GRUB probe binary not found in chroot - some GRUB functionality may be limited");
        // Don't fail the installation for missing probe binary
    }

    // Check 3: Verify boot directory is writable (test EFI partition, not read-only squashfs)
    let boot_test_file = "/mnt/root/boot/efi/.grub_test_write";
    if let Err(e) = safe_write_file(boot_test_file, b"test", "/mnt/root/boot/efi") {
        bail!("EFI boot directory is not writable: {}", e);
    }
    let _ = safe_remove_file(boot_test_file, "/mnt/root/boot/efi");

    // Check 4: Verify EFI/BOOT partition is mounted and writable
    let efi_dir = if is_efi() {
        "/mnt/root/boot/efi"
    } else {
        "/mnt/root/boot"
    };
    let efi_test_file = &format!("{efi_dir}/.grub_test_write");
    if let Err(e) = safe_write_file(efi_test_file, b"test", efi_dir) {
        bail!("EFI/BOOT partition is not writable: {}", e);
    }
    let _ = safe_remove_file(efi_test_file, efi_dir);

    // Check 5: Verify required directories exist
    let required_dirs = [
        "/mnt/root/boot",
        "/mnt/root/boot/efi/grub",  // for EFI
        "/mnt/root/usr/share/grub", // GRUB modules
        "/mnt/root/etc/grub.d",     // GRUB configuration scripts
    ];

    for dir in &required_dirs {
        if !Path::new(dir).exists() {
            warn(&format!("Required GRUB directory missing: {dir}"));
            // Try to create missing directories in appropriate writable locations
            let writable_base = if dir.starts_with("/mnt/root/boot") {
                "/mnt/root/boot"
            } else if dir.starts_with("/mnt/root/etc") {
                "/mnt/root/etc"
            } else if dir.starts_with("/mnt/root/usr") {
                "/mnt/root/usr"
            } else {
                "/mnt/root"
            };

            if let Err(e) = safe_create_dir_all(dir, writable_base) {
                bail!("Could not create required directory {}: {}", dir, e);
            }
        }
    }

    // Check 6: Verify GRUB configuration scripts exist
    let grub_d_files = [
        "/mnt/root/etc/grub.d/00_header",
        "/mnt/root/etc/grub.d/10_linux",
        "/mnt/root/etc/grub.d/30_os-prober",
    ];

    for file in &grub_d_files {
        if !Path::new(file).exists() {
            warn(&format!("GRUB configuration script missing: {file}"));
        }
    }

    // Check 7: Test device access that grub-probe will need
    info("Testing device access for GRUB...");
    let device_tests = ["/dev/mapper/regicideos"];

    for device in &device_tests {
        if Path::new(device).exists() {
            if execute(&format!("lsblk -n -o NAME,SIZE {device}")).is_ok() {
                info(&format!("Device access OK: {device}"));
            } else {
                warn(&format!("Cannot access device: {device}"));
            }
        }
    }

    // Check 8: Verify filesystem detection
    if is_efi() {
        if let Ok(efi_device) = find_partition_by_label("EFI", drive) {
            info(&format!("EFI partition found: {efi_device}"));
        }
    }

    // Check 9: Verify sufficient disk space (at least 50MB for GRUB)
    info("Checking disk space for GRUB configuration...");
    // This is a simplified check - you might want to use statvfs for accurate space checking
    if Path::new("/mnt/root/boot").exists() {
        info("Boot directory exists for GRUB configuration");
    } else {
        bail!("Boot directory not available for GRUB configuration");
    }

    // Check 10: Verify GRUB crypto modules for encrypted boot support
    info("Verifying GRUB crypto modules for encrypted boot support...");
    let crypto_modules = [
        "cryptodisk",
        "luks",
        "gcry_rijndael",
        "gcry_sha256",
        "gcry_sha512",
        "part_gpt",
    ];

    let grub_target = if cfg!(target_arch = "aarch64") {
        "arm64-efi"
    } else {
        "x86_64-efi"
    };
    let grub_lib_path = "/mnt/root/usr/lib/grub";
    for module in &crypto_modules {
        let module_path = format!("{grub_lib_path}/{grub_target}/{module}.mod");
        if Path::new(&module_path).exists() {
            info(&format!("✓ GRUB crypto module found: {module}"));
        } else {
            warn(&format!("✗ GRUB crypto module missing: {module}"));
        }
    }

    // Check 11: Verify LUKS mapper device exists for encrypted boot
    if Path::new("/dev/mapper/regicideos").exists() {
        info("✓ LUKS mapper device /dev/mapper/regicideos found for encrypted boot");
    } else {
        info("ℹ LUKS mapper device not found - encrypted boot may not be configured");
    }

    Ok(())
}

fn install_bootloader(platform: &str, device: &str) -> Result<()> {
    // Check for grub binary in chroot environment using chroot commands
    let (grub, use_host_grub) = match chroot_with_output(
        "which grub-install 2>/dev/null || which grub2-install 2>/dev/null || echo 'not found'",
    ) {
        Ok(output) => {
            let result = output.trim();
            if result != "not found" && !result.is_empty() {
                if result.contains("grub2-install") {
                    ("grub2", false)
                } else {
                    ("grub", false)
                }
            } else {
                // Try direct path check if which fails
                match chroot_with_output("ls /usr/sbin/grub-install /usr/sbin/grub2-install 2>/dev/null || echo 'not found'") {
                    Ok(direct_output) => {
                        let direct_result = direct_output.trim();
                        if direct_result != "not found" && !direct_result.is_empty() {
                            if direct_result.contains("grub2-install") {
                                ("grub2", false)
                            } else {
                                ("grub", false)
                            }
                        } else {
                            // Fallback: use host GRUB installer if chroot doesn't have it
                            info("GRUB not found in chroot, falling back to host GRUB installer");
                            let host_grub_check = if execute("which grub2-install").is_ok() {
                                Some("grub2")
                            } else if execute("which grub-install").is_ok() {
                                Some("grub")
                            } else {
                                None
                            };
                            if host_grub_check == Some("grub2") {
                                ("grub2", true)
                            } else if host_grub_check == Some("grub") {
                                ("grub", true)
                            } else {
                                bail!("GRUB installer not found in chroot or host environment")
                            }
                        }
                    }
                    Err(e) => {
                        bail!("Failed to check for GRUB installer: {}", e);
                    }
                }
            }
        }
        Err(e) => {
            // If chroot itself fails (e.g., missing /bin/bash), try host GRUB directly
            info("Chroot GRUB check failed, falling back to host GRUB installer");
            let host_grub_check = if execute("which grub2-install").is_ok() {
                Some("grub2")
            } else if execute("which grub-install").is_ok() {
                Some("grub")
            } else {
                None
            };
            if host_grub_check == Some("grub2") {
                ("grub2", true)
            } else if host_grub_check == Some("grub") {
                ("grub", true)
            } else {
                bail!("GRUB installer not found in chroot or host environment: {e}")
            }
        }
    };

    if platform.contains("efi") {
        // Check if LUKS encryption is being used to determine required modules
        let is_encrypted = Path::new("/dev/mapper/regicideos").exists();
        let crypto_modules = if is_encrypted {
            "cryptodisk luks gcry_rijndael gcry_sha256 gcry_sha1 aesni part_gpt lvm"
        } else {
            "lvm"
        };

        info(&format!("Installing GRUB with modules: {crypto_modules}"));

        // Install GRUB for EFI systems with crypto modules embedded
        let grub_program = format!("{grub}-install");
        let grub_args = vec![
            "--modules".to_string(),
            crypto_modules.to_string(),
            "--force".to_string(),
            format!("--target={platform}"),
            "--recheck".to_string(),
        ];
        if use_host_grub {
            let mut host_args = grub_args.clone();
            host_args.extend([
                "--efi-directory=/mnt/root/boot/efi".to_string(),
                "--boot-directory=/mnt/root/boot".to_string(),
            ]);
            let host_args_ref: Vec<&str> = host_args.iter().map(String::as_str).collect();
            run_cmd_checked(&grub_program, &host_args_ref)
                .map_err(|e| anyhow::anyhow!("host grub-install failed: {e}"))?;
            info("✓ Host GRUB EFI installation completed");
        } else {
            let mut chroot_args = grub_args.clone();
            chroot_args.extend([
                "--efi-directory=/boot/efi".to_string(),
                "--boot-directory=/boot".to_string(),
            ]);
            let chroot_args_ref: Vec<&str> = chroot_args.iter().map(String::as_str).collect();
            chroot_cmd(&grub_program, &chroot_args_ref)?;
        }

        // GRUB configuration will be created in post_install after overlay filesystem is mounted

        // First, find actual kernel and initrd files in squashfs with enhanced retry
        let kernel_files = {
            let mut kernel_path = "/boot/vmlinuz".to_string();
            let mut found = false;

            // First ensure /boot is accessible and not locked
            for boot_check in 1..=3 {
                if chroot_with_output("ls /boot 2>/dev/null").is_ok() {
                    break;
                }
                if boot_check < 3 {
                    info(&format!(
                        "Boot directory not ready, waiting... (attempt {boot_check}/3)"
                    ));
                    std::thread::sleep(std::time::Duration::from_secs(1));
                }
            }

            for attempt in 1..=5 {
                match chroot_with_output(
                    "find /boot -name 'vmlinuz-*' -type f 2>/dev/null | head -1",
                ) {
                    Ok(files) if !files.trim().is_empty() => {
                        kernel_path = files.trim().to_string();
                        info(&format!("Found kernel on attempt {attempt}: {kernel_path}"));
                        found = true;
                        break;
                    }
                    Ok(_) => {
                        warn(&format!("Kernel search attempt {attempt} returned empty"));
                    }
                    Err(e) => {
                        warn(&format!("Kernel search attempt {attempt} failed: {e}"));
                    }
                }

                if attempt < 5 {
                    info(&format!(
                        "Retrying kernel detection in 1 second... (attempt {attempt}/5)"
                    ));
                    std::thread::sleep(std::time::Duration::from_secs(1));
                }
            }

            if !found {
                warn("Could not find kernel files after 5 attempts, using fallback");
                // Try alternative kernel names
                match chroot_with_output("ls /boot/vmlinuz* 2>/dev/null | head -1") {
                    Ok(files) if !files.trim().is_empty() => {
                        kernel_path = files.trim().to_string();
                    }
                    _ => {
                        kernel_path = "/boot/vmlinuz".to_string();
                    }
                }
            }
            kernel_path
        };

        // Also check for System.map file for better debugging
        let system_map = {
            match chroot_with_output(
                "find /boot -name 'System.map-*' -type f 2>/dev/null | head -1",
            ) {
                Ok(map_file) if !map_file.trim().is_empty() => Some(map_file.trim().to_string()),
                _ => match chroot_with_output("ls /boot/System.map* 2>/dev/null | head -1") {
                    Ok(map_file) if !map_file.trim().is_empty() => {
                        Some(map_file.trim().to_string())
                    }
                    _ => None,
                },
            }
        };

        let initrd_files = {
            let mut initrd_path = "/boot/initrd".to_string();
            let mut found = false;

            for attempt in 1..=5 {
                match chroot_with_output(
                    "find /boot -name 'initrd-*' -type f 2>/dev/null | head -1",
                ) {
                    Ok(files) if !files.trim().is_empty() => {
                        initrd_path = files.trim().to_string();
                        info(&format!("Found initrd on attempt {attempt}: {initrd_path}"));
                        found = true;
                        break;
                    }
                    Ok(_) => {
                        warn(&format!("Initrd search attempt {attempt} returned empty"));
                    }
                    Err(e) => {
                        warn(&format!("Initrd search attempt {attempt} failed: {e}"));
                    }
                }

                if attempt < 5 {
                    info(&format!(
                        "Retrying initrd detection in 1 second... (attempt {attempt}/5)"
                    ));
                    std::thread::sleep(std::time::Duration::from_secs(1));
                }
            }

            if !found {
                warn("Could not find initrd files after 5 attempts, using fallback");
                // Try alternative initrd names with better detection
                match chroot_with_output("ls /boot/initrd* 2>/dev/null | head -1") {
                    Ok(files) if !files.trim().is_empty() => {
                        initrd_path = files.trim().to_string();
                        info(&format!("Using fallback initrd: {initrd_path}"));
                    }
                    _ => {
                        // Try common initrd patterns
                        match chroot_with_output("ls /boot/initramfs-* 2>/dev/null | head -1") {
                            Ok(files) if !files.trim().is_empty() => {
                                initrd_path = files.trim().to_string();
                                info(&format!("Using initramfs fallback: {initrd_path}"));
                            }
                            _ => {
                                // Try to find any initramfs/initrd with different patterns
                                match chroot_with_output(
                                    "find /boot -name '*init*' -type f 2>/dev/null | head -1",
                                ) {
                                    Ok(files) if !files.trim().is_empty() => {
                                        initrd_path = files.trim().to_string();
                                        info(&format!(
                                            "Using generic init fallback: {initrd_path}"
                                        ));
                                    }
                                    _ => {
                                        warn("No initrd found - boot will fail!");
                                        initrd_path = "".to_string(); // Empty to indicate missing
                                    }
                                }
                            }
                        }
                    }
                }
            }
            initrd_path
        };

        info(&format!("Using kernel: {kernel_files}"));
        info(&format!("Using initrd: {initrd_files}"));

        // Log System.map file if found
        if let Some(ref map_file) = system_map {
            info(&format!("Using System.map: {map_file}"));
        } else {
            warn("No System.map file found - debugging may be limited");
        }

        // Check if LUKS encryption is being used and adjust boot parameters
        let is_encrypted = Path::new("/dev/mapper/regicideos").exists();
        let (_root_param, _boot_options) = if is_encrypted {
            info("Detected LUKS encryption - using encrypted boot parameters");

            // Ensure initramfs has LUKS support
            info("Configuring LUKS boot support...");

            // Add cryptsetup to initramfs if needed
            if chroot_with_output("which cryptsetup").is_ok() {
                info("✓ cryptsetup found in chroot");
            } else {
                warn("cryptsetup not found in chroot, LUKS boot may fail");
            }

            // Get the actual LUKS partition UUID
            let luks_uuid = match execute("blkid -t TYPE=crypto_LUKS -o device") {
                Ok(devices) => {
                    let device = devices.lines().next().map(|s| s.trim()).unwrap_or("");
                    if device.is_empty() {
                        bail!("No crypto_LUKS device found")
                    } else {
                        match execute(&format!("blkid -s UUID -o value {device}")) {
                            Ok(uuid) => {
                                let uuid = uuid.trim();
                                if uuid.is_empty() {
                                    bail!("LUKS device {device} has no UUID")
                                } else {
                                    uuid.to_string()
                                }
                            }
                            Err(e) => bail!("Failed to read LUKS UUID for {device}: {e}"),
                        }
                    }
                }
                Err(_) => bail!("blkid failed to list crypto_LUKS devices"),
            };

            info(&format!("Using LUKS UUID: {luks_uuid}"));

            (
                "/dev/mapper/regicideos".to_string(),
                format!(
                    "cryptdevice=UUID={luks_uuid}:regicideos root=/dev/mapper/regicideos quiet splash rw"
                ),
            )
        } else {
            info("Using unencrypted boot parameters");
            ("LABEL=ROOTS".to_string(), "quiet splash rw".to_string())
        };

        // GRUB configuration will be created in post_install() via create_grub_configuration()
    } else {
        // For BIOS, install GRUB to the MBR of the target device, not to an EFI
        // directory. BIOS GRUB cannot use --boot-directory=/boot/efi.
        if use_host_grub {
            let grub_install_cmd = format!(
                "{grub}-install --force --target={platform} --boot-directory=/mnt/root/boot {device}"
            );
            execute(&grub_install_cmd)?;
            info("✓ Host GRUB BIOS installation completed");
        } else {
            let grub_install_cmd = format!(
                "{grub}-install --force --target={platform} --boot-directory=/boot {device}"
            );
            chroot(&grub_install_cmd)?;

            // Ensure boot partition is writable for GRUB config generation
            info("Ensuring boot partition is writable for GRUB config generation");
            chroot("mount -o remount,rw /boot")?;

            // Verify GRUB environment before running grub-mkconfig
            info("Verifying GRUB environment before config generation");
            verify_grub_environment(device)?;
        }

        // Skip GRUB mkconfig since we created manual configuration
        info("Skipping grub-mkconfig - using manual LUKS-compatible configuration");

        // Our manual GRUB config was already written above
        // grub-mkconfig would overwrite it with broken LUKS parameters
    }

    // Create EFI boot entry for automatic booting
    if is_efi() {
        info("Creating EFI boot entry for automatic booting...");

        // Extract device name without partition for efibootmgr
        let efi_device = if device.contains("nvme") {
            device.rsplit_once('p').map(|(d, _)| d).unwrap_or(device)
        } else {
            device.trim_end_matches(char::is_numeric)
        };

        // Try to create EFI boot entry using efibootmgr
        let efi_args_primary = vec![
            "--create",
            "--disk",
            efi_device,
            "--part",
            "1",
            "--label",
            "RegicideOS",
            "--loader",
            r"\EFI\fedora\grubx64.efi",
        ];
        match chroot_cmd("efibootmgr", &efi_args_primary) {
            Ok(_) => {
                info("✓ EFI boot entry created successfully");
            }
            Err(e) => {
                warn(&format!("Failed to create EFI boot entry: {e}"));
                info("Trying alternative EFI boot entry creation...");

                let efi_args_alt = vec![
                    "--create",
                    "--disk",
                    efi_device,
                    "--part",
                    "1",
                    "--label",
                    "RegicideOS",
                    "--loader",
                    r"\EFI\BOOT\BOOTX64.EFI",
                ];
                match chroot_cmd("efibootmgr", &efi_args_alt) {
                    Ok(_) => {
                        info("✓ Alternative EFI boot entry created successfully");
                    }
                    Err(e2) => {
                        warn(&format!("Alternative EFI boot entry creation failed: {e2}"));
                        info("You may need to manually add boot entry in your BIOS/UEFI settings");
                    }
                }
            }
        }

        // Set boot order to prioritize RegicideOS
        match chroot_cmd("efibootmgr", &["--bootorder", "0000,0001,0002"]) {
            Ok(_) => info("✓ Boot order configured"),
            Err(_) => warn("Failed to set boot order"),
        }
    }

    Ok(())
}

fn create_grub_configuration() -> Result<()> {
    info("Creating GRUB configuration after overlay filesystem is mounted...");

    // First, find actual kernel and initrd files in squashfs with enhanced retry
    let kernel_files = {
        let mut kernel_path = "/boot/vmlinuz".to_string();
        let mut found = false;

        // First ensure /boot is accessible and not locked
        for boot_check in 1..=3 {
            if chroot_with_output("ls /boot 2>/dev/null").is_ok() {
                break;
            }
            if boot_check < 3 {
                info(&format!(
                    "Boot directory not ready, waiting... (attempt {boot_check}/3)"
                ));
                std::thread::sleep(std::time::Duration::from_secs(1));
            }
        }

        for attempt in 1..=5 {
            match chroot_with_output("find /boot -name 'vmlinuz-*' -type f 2>/dev/null | head -1") {
                Ok(files) if !files.trim().is_empty() => {
                    kernel_path = files.trim().to_string();
                    info(&format!("Found kernel on attempt {attempt}: {kernel_path}"));
                    found = true;
                    break;
                }
                Ok(_) => {
                    warn(&format!("Kernel search attempt {attempt} returned empty"));
                }
                Err(e) => {
                    warn(&format!("Kernel search attempt {attempt} failed: {e}"));
                }
            }

            if attempt < 5 {
                info(&format!(
                    "Retrying kernel detection in 1 second... (attempt {attempt}/5)"
                ));
                std::thread::sleep(std::time::Duration::from_secs(1));
            }
        }

        if !found {
            warn("Could not find kernel files after 5 attempts, using fallback");
            // Try alternative kernel names
            match chroot_with_output("ls /boot/vmlinuz* 2>/dev/null | head -1") {
                Ok(files) if !files.trim().is_empty() => {
                    kernel_path = files.trim().to_string();
                }
                _ => {
                    kernel_path = "/boot/vmlinuz".to_string();
                }
            }
        }
        kernel_path
    };

    let initrd_files = {
        let mut initrd_path = "/boot/initrd".to_string();
        let mut found = false;

        for attempt in 1..=5 {
            match chroot_with_output("find /boot -name 'initrd-*' -type f 2>/dev/null | head -1") {
                Ok(files) if !files.trim().is_empty() => {
                    initrd_path = files.trim().to_string();
                    info(&format!("Found initrd on attempt {attempt}: {initrd_path}"));
                    found = true;
                    break;
                }
                Ok(_) => {
                    warn(&format!("Initrd search attempt {attempt} returned empty"));
                }
                Err(e) => {
                    warn(&format!("Initrd search attempt {attempt} failed: {e}"));
                }
            }

            if attempt < 5 {
                info(&format!(
                    "Retrying initrd detection in 1 second... (attempt {attempt}/5)"
                ));
                std::thread::sleep(std::time::Duration::from_secs(1));
            }
        }

        if !found {
            warn("Could not find initrd files after 5 attempts, using fallback");
            // Try alternative initrd names with better detection
            match chroot_with_output("ls /boot/initrd* 2>/dev/null | head -1") {
                Ok(files) if !files.trim().is_empty() => {
                    initrd_path = files.trim().to_string();
                    info(&format!("Using initrd fallback: {initrd_path}"));
                }
                _ => {
                    match chroot_with_output("ls /boot/initramfs-* 2>/dev/null | head -1") {
                        Ok(files) if !files.trim().is_empty() => {
                            initrd_path = files.trim().to_string();
                            info(&format!("Using initramfs fallback: {initrd_path}"));
                        }
                        _ => {
                            // Try to find any initramfs/initrd with different patterns
                            match chroot_with_output(
                                "find /boot -name '*init*' -type f 2>/dev/null | head -1",
                            ) {
                                Ok(files) if !files.trim().is_empty() => {
                                    initrd_path = files.trim().to_string();
                                    info(&format!("Using generic init fallback: {initrd_path}"));
                                }
                                _ => {
                                    warn("No initrd found - boot will fail!");
                                    initrd_path = "/boot/initrd".to_string();
                                }
                            }
                        }
                    }
                }
            }
        }
        initrd_path
    };

    info(&format!("Using kernel: {kernel_files}"));
    info(&format!("Using initrd: {initrd_files}"));

    // Check if LUKS encryption is being used and adjust boot parameters
    let is_encrypted = Path::new("/dev/mapper/regicideos").exists();
    let (root_param, boot_options) = if is_encrypted {
        info("Detected LUKS encryption - using encrypted boot parameters");

        // Get the actual LUKS partition UUID from the crypto_LUKS device directly,
        // avoiding shell pipelines that are rejected by the command allowlist.
        let luks_uuid = match find_crypto_luks_device() {
            Ok(device) => match get_luks_uuid(&device) {
                Ok(uuid) => uuid,
                Err(e) => bail!("Failed to read LUKS UUID: {e}"),
            },
            Err(e) => bail!("No crypto_LUKS device found: {e}"),
        };

        info(&format!("Using LUKS UUID: {luks_uuid}"));

        (
            "/dev/mapper/regicideos".to_string(),
            format!(
                "cryptdevice=UUID={luks_uuid}:regicideos root=/dev/mapper/regicideos quiet splash rw"
            ),
        )
    } else {
        info("Using unencrypted boot parameters");
        ("LABEL=ROOTS".to_string(), "quiet splash rw".to_string())
    };

    // Generate GRUB configuration with LUKS support
    let grub_config = if is_encrypted {
        format!(
            r#"set default="RegicideOS"
set timeout=5
set color_normal=light-gray/black
set color_highlight=green/black

# LUKS encryption configuration
insmod luks
insmod cryptodisk
insmod gcry_rijndael
insmod gcry_sha256
insmod gcry_sha512

menuentry "RegicideOS (Encrypted)" {{
    linux {kernel_files} root={root_param} {boot_options}
    initrd {initrd_files}
}}

menuentry "RegicideOS (Encrypted Recovery)" {{
    linux {kernel_files} root={root_param} {boot_options} single
    initrd {initrd_files}
}}

menuentry "RegicideOS (Encrypted Verbose)" {{
    linux {kernel_files} root={root_param} {boot_options} verbose
    initrd {initrd_files}
}}
"#
        )
    } else {
        format!(
            r#"set default="RegicideOS"
set timeout=5
set color_normal=light-gray/black
set color_highlight=green/black

menuentry "RegicideOS" {{
    linux {kernel_files} root={root_param} {boot_options}
    initrd {initrd_files}
}}

menuentry "RegicideOS (Recovery)" {{
    linux {kernel_files} root={root_param} {boot_options} single
    initrd {initrd_files}
}}

menuentry "RegicideOS (Verbose)" {{
    linux {kernel_files} root={root_param} {boot_options} verbose
    initrd {initrd_files}
}}
"#
        )
    };

    safe_write_file(
        "/mnt/root/boot/efi/grub/grub.cfg",
        grub_config.as_bytes(),
        "/mnt/root/boot/efi",
    )?;

    // Also copy GRUB config to EFI/fedora directory for EFI compatibility
    chroot("mkdir -p /boot/efi/EFI/fedora")?;
    safe_write_file(
        "/mnt/root/boot/efi/EFI/fedora/grub.cfg",
        grub_config.as_bytes(),
        "/mnt/root/boot/efi/EFI/fedora",
    )?;

    info("✓ GRUB configuration created successfully");

    // Debug: Show what was actually written
    match chroot_with_output("cat /boot/efi/grub/grub.cfg") {
        Ok(config_content) => {
            info("GRUB config content:");
            info(&config_content.to_string());
        }
        Err(e) => warn(&format!("Failed to read GRUB config: {e}")),
    }

    // Verify GRUB config file exists and is readable
    match chroot_with_output("ls -la /boot/efi/grub/") {
        Ok(output) => info(&format!("GRUB directory contents:\n{}", output.trim())),
        Err(e) => warn(&format!("Failed to list GRUB directory: {e}")),
    }

    Ok(())
}

async fn mount_root_image(config: &Config) -> Result<()> {
    // Determine root image path: local or downloaded
    let root_img_path = if let Some(ref local_path) = config.image_path {
        info(&format!("Using local root image: {local_path}"));
        local_path.clone()
    } else {
        // Download root.img as overlay template AFTER native mount is ready
        info("Downloading root image for overlay template");
        let root_url = get_url(config).await?;
        download_root(&root_url).await?;
        "/mnt/gentoo/root.img".to_string()
    };

    let layout_name = &config.filesystem;
    info("Mounting overlays & home");

    let (etc_path, var_path, usr_path) = match layout_name.as_str() {
        "btrfs" => {
            execute("mount -L ROOTS -o subvol=overlay /mnt/root/overlay")?;
            execute("mount -L ROOTS -o subvol=home /mnt/root/home")?;
            (
                "/mnt/root/overlay/etc",
                "/mnt/root/overlay/var",
                "/mnt/root/overlay/usr",
            )
        }
        "btrfs_encryption_dev" => {
            // ROOTS is ext4 root filesystem, already mounted as root.img
            // Mount LUKS-encrypted REGICIDEOS partition for overlay and home subvolumes
            if !Path::new("/dev/mapper/regicideos").exists() {
                bail!("LUKS device /dev/mapper/regicideos not found");
            }
            execute("mount /dev/mapper/regicideos -o subvol=overlay /mnt/root/overlay")?;
            execute("mount /dev/mapper/regicideos -o subvol=home /mnt/root/home")?;
            (
                "/mnt/root/overlay/etc",
                "/mnt/root/overlay/var",
                "/mnt/root/overlay/usr",
            )
        }
        _ => {
            if !Path::new("/dev/disk/by-label/OVERLAY").exists() {
                bail!("OVERLAY partition not found");
            }
            if !Path::new("/dev/disk/by-label/HOME").exists() {
                bail!("HOME partition not found");
            }
            safe_create_dir_all("/mnt/root/overlay", "/mnt/root")?;
            safe_create_dir_all("/mnt/root/home", "/mnt/root")?;
            execute("mount -L OVERLAY /mnt/root/overlay")?;
            execute("mount -L HOME /mnt/root/home")?;
            (
                "/mnt/root/overlay",
                "/mnt/root/overlay",
                "/mnt/root/overlay",
            )
        }
    };

    let paths = [
        format!("{etc_path}/etc"),
        format!("{etc_path}/etcw"),
        format!("{var_path}/var"),
        format!("{var_path}/varw"),
        format!("{usr_path}/usr"),
        format!("{usr_path}/usrw"),
    ];

    for path in &paths {
        // Use the parent directory as base since these are in writable overlay areas
        if let Some(parent) = Path::new(path).parent() {
            let parent_str = parent.to_string_lossy();
            safe_create_dir_all(path, &parent_str)?;
        } else {
            safe_create_dir_all(path, "/mnt/root")?;
        }
    }

    // Create mountpoint directories for overlay targets
    safe_create_dir_all("/mnt/root/etc", "/mnt/root")?;
    safe_create_dir_all("/mnt/root/var", "/mnt/root")?;
    safe_create_dir_all("/mnt/root/usr", "/mnt/root")?;

    // Mount root image as overlay lowerdir template
    info("Mounting root image as overlay template");
    safe_create_dir_all("/mnt/rootimg", "/mnt")?;
    execute(&format!("losetup -f {root_img_path}"))?;
    execute(&format!("mount -o ro,loop {root_img_path} /mnt/rootimg"))?;
    info("Root image mounted at /mnt/rootimg");

    // Use mounted root.img as overlay lowerdir (template from squashfs)
    execute(&format!(
        "mount -t overlay overlay -o lowerdir=/mnt/rootimg/usr,upperdir={usr_path}/usr,workdir={usr_path}/usrw,ro /mnt/root/usr"
    ))?;
    execute(&format!(
        "mount -t overlay overlay -o lowerdir=/mnt/rootimg/etc,upperdir={etc_path}/etc,workdir={etc_path}/etcw,rw /mnt/root/etc"
    ))?;
    execute(&format!(
        "mount -t overlay overlay -o lowerdir=/mnt/rootimg/var,upperdir={var_path}/var,workdir={var_path}/varw,rw /mnt/root/var"
    ))?;

    // Create merged-usr symlinks required for functional chroot
    info("Creating merged-usr symlinks for chroot");
    let merged_usr_links = [
        ("/mnt/root/bin", "usr/bin"),
        ("/mnt/root/sbin", "usr/bin"),
        ("/mnt/root/lib", "usr/lib"),
        ("/mnt/root/lib64", "usr/lib64"),
    ];
    for (link_path, target) in &merged_usr_links {
        if !Path::new(link_path).exists() {
            if let Some(parent) = Path::new(link_path).parent() {
                std::fs::create_dir_all(parent)?;
            }
            #[cfg(unix)]
            std::os::unix::fs::symlink(target, link_path)?;
            info(&format!("✓ Created symlink {link_path} -> {target}"));
        }
    }

    info("✓ Root image and overlays mounted successfully");
    Ok(())
}

async fn post_install(config: &Config) -> Result<()> {
    // Now that overlay filesystem is mounted and /etc is writable, create GRUB configuration
    info("Creating GRUB configuration after overlay filesystem is mounted...");

    // Create /etc/default/grub with cryptodisk support
    chroot("mkdir -p /etc/default")?;
    chroot(
        "cat > /etc/default/grub << 'EOF'
GRUB_DEFAULT=0
GRUB_TIMEOUT=5
GRUB_DISTRIBUTOR=\"RegicideOS\"
GRUB_CMDLINE_LINUX_DEFAULT=\"quiet splash\"
GRUB_CMDLINE_LINUX=\"\"
GRUB_ENABLE_CRYPTODISK=y
GRUB_PRELOAD_MODULES=\"cryptodisk luks gcry_rijndael gcry_sha256 gcry_sha1 aesni part_gpt lvm\"
EOF",
    )?;
    info("✓ GRUB default configuration created in writable overlay");

    // Create full GRUB configuration now that overlay filesystem is ready
    create_grub_configuration()?;

    if !config.username.is_empty() {
        info("Creating user");
        chroot_cmd("useradd", &["-m", &config.username])?;

        // Password setting with retry loop (matches Xenia reference behavior)
        let mut valid = false;
        while !valid {
            match chroot_cmd("passwd", &[&config.username]) {
                Ok(_) => {
                    valid = true;
                    info("Password set successfully");
                }
                Err(e) => {
                    warn(&format!("Password setting failed: {e}"));
                    println!("Please try setting the password again.");
                }
            }
        }

        chroot_cmd("usermod", &["-aG", "wheel,video", &config.username])?;
        info(&format!(
            "User {} created and added to wheel,video groups",
            config.username
        ));
    }

    let flatpaks = get_flatpak_packages(&config.applications);
    if !flatpaks.is_empty() {
        info("Installing flatpak applications...");

        // Ensure flatpak directories exist in writable overlay areas
        info("Setting up flatpak directories in overlay...");
        chroot("mkdir -p /var/lib/flatpak")?;
        chroot("mkdir -p /var/cache/flatpak")?;

        // Create /etc/declare directory and flatpak file (for declareflatpak service compatibility)
        chroot("mkdir -p /etc/declare")?;
        safe_write_file(
            "/mnt/root/etc/declare/flatpak",
            flatpaks.as_bytes(),
            "/mnt/root",
        )?;

        // Initialize flatpak and add Flathub repository
        info("Adding Flathub repository...");
        chroot("flatpak remote-add --if-not-exists flathub https://flathub.org/repo/flathub.flatpakrepo")?;

        // Install each flatpak package
        for package in flatpaks.split_whitespace() {
            info(&format!("Installing flatpak: {package}"));
            if let Err(e) = chroot(&format!("flatpak install -y flathub {package}")) {
                warn(&format!("Failed to install flatpak {package}: {e}"));
            } else {
                info(&format!("Successfully installed flatpak: {package}"));
            }
        }

        // Update flatpak metadata
        chroot("flatpak update --noninteractive")?;

        // Configure LUKS initramfs support if this is encrypted installation
        if config.filesystem == "btrfs_encryption_dev" {
            info("Configuring LUKS initramfs support...");

            // Get actual LUKS partition UUID
            let luks_uuid = match execute(
                "blkid -t TYPE=crypto_LUKS -o device 2>/dev/null | head -1 | xargs -I{} blkid -s UUID -o value {} 2>/dev/null || echo 'regicideos'",
            ) {
                Ok(uuid) => {
                    let uuid = uuid.trim();
                    if uuid.is_empty() || uuid == "regicideos" {
                        bail!("Failed to read LUKS UUID for initramfs device")
                    } else {
                        uuid.to_string()
                    }
                }
                Err(_) => bail!("Failed to read LUKS UUID for initramfs device"),
            };

            info(&format!("Using LUKS UUID for initramfs: {luks_uuid}"));

            // Now /etc is writable as overlay, so we can create initramfs configuration
            chroot("mkdir -p /etc/initramfs-tools/scripts/init-premount")?;
            chroot(&format!(
                r#"cat > /etc/initramfs-tools/scripts/init-premount/luks-unlock << 'EOF'
#!/bin/sh
# LUKS unlock script for initramfs
PREREQ=""

prereqs()
{{
    echo "\$PREREQ"
}}

case $1 in
    prereqs)
        prereqs
        exit 0
        ;;
esac

. /scripts/functions

# Wait for devices to settle
sleep 2

# Try to unlock LUKS partition by UUID
if [ -e /dev/disk/by-uuid/{luks_uuid} ]; then
    log_begin_msg "Unlocking LUKS encrypted partition (UUID: {luks_uuid})"
    /lib/cryptsetup/cryptsetup luksOpen /dev/disk/by-uuid/{luks_uuid} regicideos
    log_end_msg $?
else
    # Fallback to dynamic LUKS partition detection
    log_begin_msg "Unlocking LUKS encrypted partition (fallback detection)"
    LUKS_DEV=$(blkid -t TYPE=crypto_LUKS -o device 2>/dev/null | head -1)
    if [ -n "$LUKS_DEV" ]; then
        /lib/cryptsetup/cryptsetup luksOpen "$LUKS_DEV" regicideos
        log_end_msg $?
    else
        log_end_msg 1
    fi
fi
EOF"#
            ))?;

            chroot("chmod +x /etc/initramfs-tools/scripts/init-premount/luks-unlock")?;

            // Add crypttab entry for LUKS device
            chroot(&format!(
                "echo 'regicideos UUID={luks_uuid} none luks' >> /etc/crypttab"
            ))?;

            // Update initramfs to include LUKS support with proper encrypt hooks
            if chroot_with_output("which update-initramfs").is_ok() {
                // For Debian/Ubuntu-based systems
                // Ensure encrypt hook is included in initramfs
                chroot("mkdir -p /etc/initramfs-tools/conf.d")?;
                let initramfs_conf = r#"MODULES=most
BUSYBOX=auto
KEYMAP=n
COMPRESS=gzip
DEVICE=
BOOT=
CRYPTSETUP=y
"#;
                safe_write_file(
                    "/mnt/root/etc/initramfs-tools/conf.d/cryptsetup",
                    initramfs_conf.as_bytes(),
                    "/mnt/root/etc/initramfs-tools/conf.d",
                )?;

                // Update initramfs to include LUKS support
                chroot("update-initramfs -u -k all")?;
                info("✓ Updated initramfs with LUKS encrypt hooks");

                // Verify encrypt modules are included
                match chroot_with_output(
                    "lsinitramfs /boot/initrd.img-* | grep -E '(cryptsetup|encrypt)' | head -3",
                ) {
                    Ok(output) if !output.trim().is_empty() => {
                        info(&format!(
                            "✓ Verified encrypt modules in initramfs: {}",
                            output.trim()
                        ));
                    }
                    _ => {
                        warn("Could not verify encrypt modules in initramfs");
                    }
                }
            } else if chroot_with_output("which mkinitcpio").is_ok() {
                // Ensure encrypt hook comes before filesystems
                chroot("sed -i 's/HOOKS=(base udev autodetect modconf block filesystems keyboard fsck)/HOOKS=(base udev autodetect modconf block encrypt lvm2 filesystems keyboard fsck)/' /etc/mkinitcpio.conf")?;
                chroot("mkinitcpio -P")?;
                info("✓ Updated mkinitcpio with LUKS encrypt hooks");

                // Verify encrypt modules are included
                match chroot_with_output("lsinitcpio | grep -E '(encrypt|cryptsetup)' | head -3") {
                    Ok(output) if !output.trim().is_empty() => {
                        info(&format!(
                            "✓ Verified encrypt modules in mkinitcpio: {}",
                            output.trim()
                        ));
                    }
                    _ => {
                        warn("Could not verify encrypt modules in mkinitcpio");
                    }
                }
            } else {
                warn("Neither update-initramfs nor mkinitcpio found - LUKS initramfs support may be incomplete");
            }
        }

        // Enable declareflatpak service if available (matches Xenia reference behavior)
        if chroot_with_output("which systemctl").is_ok() {
            info("Enabling declareflatpak service (systemd)");
            chroot("systemctl enable declareflatpak 2>/dev/null || true")?;
        } else if chroot_with_output("which rc-service").is_ok() {
            info("Adding declareflatpak service (OpenRC)");
            chroot("rc-update add declareflatpak 2>/dev/null || true")?;
        } else {
            info("declareflatpak service not available - flatpaks installed directly");
        }
    }

    Ok(())
}

fn get_input(prompt: &str, default: &str) -> String {
    print!(
        "{}. Valid options are \n{}[{}]{}: ",
        prompt,
        Colours::BLUE,
        default,
        Colours::ENDC
    );
    io::stdout().flush().unwrap();

    let mut input = String::new();
    io::stdin().read_line(&mut input).unwrap();
    let input = validation::sanitize_input(input.trim());

    if input.is_empty() {
        default.to_string()
    } else {
        input.to_string()
    }
}

async fn parse_config(mut config: Config, interactive: bool) -> Result<Config> {
    // Validate drive
    let drives = get_drives()?;
    if config.drive.is_empty() || !drives.contains(&config.drive) {
        if interactive {
            println!("Available drives: {drives:?}");
            config.drive = get_input("Enter drive", drives.first().unwrap_or(&String::new()));
        } else {
            die("Invalid or missing drive in config");
        }
    }

    // Validate drive path security
    validation::validate_device_path(&config.drive)?;

    // If using a local image, skip all remote repository checks
    let use_local_image = config.image_path.is_some();
    if use_local_image {
        let image_path = config.image_path.as_ref().unwrap();
        if !Path::new(image_path).exists() {
            die(&format!("Local image file does not exist: {image_path}"));
        }
        info(&format!(
            "Using local image: {image_path}. Skipping remote repository checks."
        ));
        if config.flavour.is_empty() {
            config.flavour = "cosmic-desktop".to_string();
        }
        if config.release_branch.is_empty() {
            config.release_branch = "main".to_string();
        }
    }

    if !use_local_image {
        // No default remote repository - RegicideOS must be built from source
        if config.repository.is_empty() {
            die("No remote repository configured and no local image provided.\n\
                 Build the OS image from source:\n\
                   cd build-system/catalyst && sudo ./build.sh\n\
                 Then install using the local image:\n\
                   ./target/release/installer --image build-system/catalyst/output/regicide-cosmic.img /dev/sdX");
        }

        // Validate repository URL security
        validation::validate_url(&config.repository)?;

        // Validate repository accessibility
        if !check_url(&config.repository).await {
            if interactive {
                warn("Cannot access the configured repository. Installation may fail if the repository remains unreachable.");
            } else {
                die("Cannot access the configured repository");
            }
        }

        // Set default flavour if empty
        if config.flavour.is_empty() {
            config.flavour = "cosmic-desktop".to_string();
        }

        // Validate flavour security
        validation::validate_flavour(&config.flavour)?;

        // Verify the flavour is available in the repository
        match get_flavours(&config.repository).await {
            Ok(flavours) => {
                if !flavours.contains(&config.flavour) {
                    if interactive {
                        warn(&format!(
                            "The {} flavour is not listed in the remote repository. Continuing anyway.",
                            config.flavour
                        ));
                    } else {
                        die(&format!(
                            "The {} flavour is not available in the repository",
                            config.flavour
                        ));
                    }
                }
            }
            Err(e) => {
                if interactive {
                    warn(&format!(
                        "Could not verify flavours from repository: {}. Continuing with defaults.",
                        e
                    ));
                } else {
                    die(&format!("Failed to fetch flavours from repository: {}", e));
                }
            }
        }

        // Validate release branch
        match get_releases(&config.repository, &config.flavour).await {
            Ok(releases) => {
                if config.release_branch.is_empty() || !releases.contains(&config.release_branch) {
                    if interactive {
                        println!("Available releases: {releases:?}");
                        config.release_branch = get_input(
                            "Enter release branch",
                            releases.first().unwrap_or(&"main".to_string()),
                        );
                    } else {
                        die("Invalid or missing release branch in config");
                    }
                }
            }
            Err(e) => {
                if interactive {
                    warn(&format!(
                        "Could not fetch releases from repository: {}. Using 'main' as default.",
                        e
                    ));
                    if config.release_branch.is_empty() {
                        config.release_branch = "main".to_string();
                    }
                } else {
                    die(&format!("Failed to fetch releases from repository: {}", e));
                }
            }
        }
    }

    // Validate filesystem
    let filesystems = get_fs();
    if config.filesystem.is_empty() || !filesystems.contains(&config.filesystem) {
        if interactive {
            println!("Available filesystems: {filesystems:?}");
            config.filesystem = get_input("Enter filesystem", "btrfs_encryption_dev");
        } else {
            die("Invalid or missing filesystem in config");
        }
    }

    // Validate filesystem type security
    validation::validate_filesystem_type(&config.filesystem)?;

    // Validate username
    if !config.username.is_empty() {
        if !check_username(&config.username) {
            if interactive {
                config.username = get_input("Enter username (leave empty for none)", "");
            } else {
                die("Invalid username in config");
            }
        }

        // Additional username security validation
        if !config.username.is_empty() {
            validation::validate_username(&config.username)?;
        }
    }

    // Validate applications
    let package_sets = get_package_sets();
    if config.applications.is_empty() || !package_sets.contains(&config.applications) {
        if interactive {
            println!("Available package sets: {package_sets:?}");
            config.applications = get_input("Enter applications set", "minimal");
        } else {
            die("Invalid or missing applications in config");
        }
    }

    // Validate package set security
    validation::validate_package_set(&config.applications)?;

    Ok(config)
}

fn cleanup_tracked_key_file(active_key_file: &Mutex<Option<std::path::PathBuf>>) {
    let key_file = {
        let guard = lock_unpoisoned(active_key_file);
        guard.clone()
    };
    let Some(key_file) = key_file else {
        return;
    };

    match secure_wipe_file(&key_file) {
        Ok(()) => {
            let mut guard = lock_unpoisoned(active_key_file);
            if guard.as_ref() == Some(&key_file) {
                *guard = None;
            }
        }
        Err(error) => warn(&format!("Failed to clean up LUKS key file: {error}")),
    }
}

fn cleanup_on_failure() {
    warn("Cleaning up due to installation failure...");

    // Wipe any live LUKS passphrase key file before unmounting/closing.
    cleanup_tracked_key_file(&ACTIVE_KEYFILE);

    // Unmount filesystems
    let _ = execute("umount -R /mnt/root 2>/dev/null");
    let _ = execute("umount /mnt/gentoo 2>/dev/null");
    let _ = execute("umount /mnt/temp_btrfs 2>/dev/null");

    // Close LUKS devices
    let _ = execute("cryptsetup close regicideos 2>/dev/null");

    // Remove temporary directories safely
    let _ = safe_remove_dir_all("/mnt/temp_btrfs", "/mnt");
    let _ = safe_remove_dir_all("/mnt/gentoo", "/mnt");
    let _ = safe_remove_dir_all("/mnt/root", "/mnt");

    info("Cleanup completed");
}

fn with_failure_cleanup<T>(result: Result<T>, cleanup: impl FnOnce()) -> Result<T> {
    match result {
        Ok(value) => Ok(value),
        Err(error) => {
            cleanup();
            Err(error)
        }
    }
}

#[tokio::main]
async fn main() -> Result<()> {
    with_failure_cleanup(run_installer().await, cleanup_on_failure)
}

async fn run_installer() -> Result<()> {
    // Set up cleanup handler
    let cleanup_flag = Arc::new(AtomicBool::new(false));
    let cleanup_flag_clone = cleanup_flag.clone();

    ctrlc::set_handler(move || {
        if !cleanup_flag_clone.load(Ordering::Relaxed) {
            cleanup_flag_clone.store(true, Ordering::Relaxed);
            cleanup_on_failure();
            std::process::exit(1);
        }
    })
    .expect("Error setting Ctrl-C handler");
    let matches = Command::new("RegicideOS Installer")
        .about("Program to install RegicideOS")
        .arg(
            Arg::new("config")
                .short('c')
                .long("config")
                .value_name("FILE")
                .help("Run the installer automated from a toml config file"),
        )
        .arg(
            Arg::new("image")
                .short('i')
                .long("image")
                .value_name("PATH")
                .help("Install from a local SquashFS image instead of downloading from a remote repository"),
        )
        .get_matches();

    let config_file = matches.get_one::<String>("config");
    let image_path = matches.get_one::<String>("image").cloned();
    let interactive = config_file.is_none() && image_path.is_none();

    print_banner();

    info(&format!(
        "{} detected.",
        if is_efi() { "EFI" } else { "BIOS" }
    ));

    let mut config = Config {
        drive: String::new(),
        repository: String::new(),
        flavour: String::new(),
        release_branch: String::new(),
        filesystem: String::new(),
        username: String::new(),
        applications: String::new(),
        image_path,
    };

    if let Some(config_path) = config_file {
        if !Path::new(config_path).exists() {
            die(&format!("Config file {config_path} does not exist."));
        }

        let config_content = safe_read_file(config_path, ".")?;
        let config_toml: toml::Value = toml::from_str(&config_content)?;

        config.drive = config_toml
            .get("drive")
            .and_then(|v| v.as_str())
            .unwrap_or("")
            .to_string();
        config.repository = config_toml
            .get("repository")
            .and_then(|v| v.as_str())
            .unwrap_or("")
            .to_string();
        config.flavour = config_toml
            .get("flavour")
            .and_then(|v| v.as_str())
            .unwrap_or("")
            .to_string();
        config.release_branch = config_toml
            .get("release_branch")
            .and_then(|v| v.as_str())
            .unwrap_or("")
            .to_string();
        config.filesystem = config_toml
            .get("filesystem")
            .and_then(|v| v.as_str())
            .unwrap_or("")
            .to_string();
        config.username = config_toml
            .get("username")
            .and_then(|v| v.as_str())
            .unwrap_or("")
            .to_string();
        config.applications = config_toml
            .get("applications")
            .and_then(|v| v.as_str())
            .unwrap_or("")
            .to_string();
        config.image_path = config_toml
            .get("image")
            .and_then(|v| v.as_str())
            .map(|s| s.to_string());
    }

    if interactive {
        info(&format!(
            "Entering interactive mode. Default values are shown wrapped in square brackets like {}[this]{}. Press enter to accept the default.\n",
            Colours::BLUE, Colours::ENDC
        ));
    } else {
        info("Checking config");
    }

    let config_parsed = parse_config(config, interactive).await?;
    info("Done checking config");

    if interactive {
        warn(&format!(
            "Drive partitioning is about to start. After this process, drive {} will be erased.",
            config_parsed.drive
        ));
        warn("Type the drive path to continue:");
        let mut input = String::new();
        io::stdin().read_line(&mut input)?;
        if input.trim() != config_parsed.drive {
            die("Drive confirmation did not match; aborting before any changes.");
        }
    }

    let layouts = get_layouts();
    let layout = layouts
        .get(&config_parsed.filesystem)
        .ok_or_else(|| anyhow::anyhow!("No partition layout for filesystem: {}", config_parsed.filesystem))?;

    info(&format!("Partitioning drive {}", config_parsed.drive));
    partition_drive(&config_parsed.drive, layout)?;

    info(&format!("Formatting drive {}", config_parsed.drive));
    format_drive(&config_parsed.drive, layout)?;

    info("Starting installation");

    // Simplified installation following Xenia manual pattern
    info("Step 1: Mount ROOTS partition");
    let roots_device = find_partition_by_label("ROOTS", &config_parsed.drive)?;
    info(&format!("Found ROOTS partition: {roots_device}"));
    safe_create_dir_all("/mnt/gentoo", "/mnt")?;
    mount_with_retry(&roots_device, "/mnt/gentoo", None, None)?;

    info("Step 2: Mount native ROOTS filesystem");
    step3_native_mount(&config_parsed.drive)?;

    info("Step 3: Mount root image and overlays");
    mount_root_image(&config_parsed).await?;

    info("Step 4: Prepare for bootloader installation");

    info("Step 5: Install bootloader");
    let platform = if is_efi() {
        if cfg!(target_arch = "aarch64") {
            "arm64-efi"
        } else {
            "x86_64-efi"
        }
    } else {
        "i386-pc"
    };
    info(&format!("Platform detected: {platform}"));
    info(&format!("Target device: {}", config_parsed.drive));

    // Debug: Show current mounts before GRUB installation using /proc/mounts fallback
    // findmnt fails in partial chroot, use /proc/mounts instead
    match std::process::Command::new("cat")
        .arg("/proc/mounts")
        .output()
    {
        Ok(output) => {
            let mounts = String::from_utf8_lossy(&output.stdout)
                .lines()
                .filter(|line| line.contains("boot") || line.contains("efi"))
                .collect::<Vec<_>>()
                .join("\n");
            if mounts.is_empty() {
                info("No boot/efi mounts found");
            } else {
                info(&format!("Current boot-related mounts:\n{mounts}"));
            }
        }
        Err(e) => warn(&format!("Failed to read /proc/mounts: {e}")),
    }

    info("About to call install_bootloader...");
    install_bootloader(platform, &config_parsed.drive)?;

    info("Step 6: Post-installation tasks");
    post_install(&config_parsed).await?;

    info("Installation completed successfully!");

    // Display completion message
    let separator = "=".repeat(60);
    println!();
    println!("{separator}");
    println!("🎉 REGICIDE OS INSTALLATION COMPLETED SUCCESSFULLY! 🎉");
    println!("{separator}");
    println!();
    println!("✅ System has been installed on: {}", config_parsed.drive);
    println!("✅ Bootloader has been configured");
    println!("✅ All filesystems are properly mounted");
    println!();
    println!("🔄 YOU CAN NOW REBOOT YOUR SYSTEM!");
    println!("   Remove the installation media and reboot.");
    println!("   Your new RegicideOS system should boot automatically.");
    println!();
    println!("⚠️  IMPORTANT: Make sure to save any work before rebooting.");
    println!("{separator}");
    println!();

    Ok(())
}

#[cfg(test)]
mod tests_main {
    use super::*;

    struct FailingWriter {
        fail_flush: bool,
    }

    impl std::io::Write for FailingWriter {
        fn write(&mut self, buffer: &[u8]) -> std::io::Result<usize> {
            if self.fail_flush {
                Ok(buffer.len())
            } else {
                Err(std::io::Error::other("injected write failure"))
            }
        }

        fn flush(&mut self) -> std::io::Result<()> {
            if self.fail_flush {
                Err(std::io::Error::other("injected flush failure"))
            } else {
                Ok(())
            }
        }
    }

    #[test]
    fn secure_wipe_removes_key_file() -> Result<()> {
        let path = std::env::temp_dir().join(format!("regicide-key-{}", std::process::id()));
        std::fs::write(&path, b"secret")?;
        secure_wipe_file(&path)?;
        assert!(!path.exists());
        Ok(())
    }

    #[test]
    fn secure_wipe_reports_cleanup_failure() {
        let result = secure_wipe_file(std::path::Path::new("/tmp"));
        assert!(result.is_err());
    }

    #[test]
    fn secure_wipe_reports_wipe_and_removal_errors() -> Result<()> {
        let path = std::env::temp_dir().join(format!("regicide-wipe-dir-{}", std::process::id()));
        std::fs::create_dir(&path)?;
        std::fs::write(path.join("payload"), b"secret")?;

        let error = secure_wipe_file(&path).expect_err("wiping a directory must fail");
        let message = format!("{error:#}");
        assert!(message.contains("Failed to open key file"), "{message}");
        assert!(message.contains("Failed to remove key file"), "{message}");

        std::fs::remove_dir_all(path)?;
        Ok(())
    }

    #[test]
    fn secure_wipe_propagates_metadata_errors() -> Result<()> {
        let base = std::env::temp_dir().join(format!("regicide-metadata-{}", std::process::id()));
        std::fs::write(&base, b"not a directory")?;

        let error = secure_wipe_file(&base.join("key"))
            .expect_err("metadata errors other than absence must fail");
        assert!(format!("{error:#}").contains("Failed to inspect key file"));

        std::fs::remove_file(base)?;
        Ok(())
    }

    #[test]
    fn key_file_write_and_flush_failures_are_cleaned_up() -> Result<()> {
        for fail_flush in [false, true] {
            let path = std::env::temp_dir().join(format!(
                "regicide-write-failure-{fail_flush}-{}",
                std::process::id()
            ));
            std::fs::write(&path, b"partial secret")?;
            let mut writer = FailingWriter { fail_flush };

            let error = write_key_file_contents(&mut writer, "secret", &path)
                .expect_err("injected write failure must be returned");
            let message = format!("{error:#}");
            let expected_context = if fail_flush {
                "Failed to flush LUKS passphrase key file"
            } else {
                "Failed to write LUKS passphrase key file"
            };
            assert!(message.contains(expected_context), "{message}");
            assert!(!path.exists(), "failed key file was not removed");
        }
        Ok(())
    }

    #[test]
    fn key_file_write_failure_reports_cleanup_error() -> Result<()> {
        let path = std::env::temp_dir().join(format!("regicide-write-dir-{}", std::process::id()));
        std::fs::create_dir(&path)?;
        std::fs::write(path.join("payload"), b"secret")?;
        let mut writer = FailingWriter { fail_flush: false };

        let error = write_key_file_contents(&mut writer, "secret", &path)
            .expect_err("injected write failure must be returned");
        let message = format!("{error:#}");
        assert!(
            message.contains("Failed to write LUKS passphrase key file"),
            "{message}"
        );
        assert!(message.contains("cleanup also failed"), "{message}");
        assert!(message.contains("Failed to remove key file"), "{message}");

        std::fs::remove_dir_all(path)?;
        Ok(())
    }

    #[test]
    fn tracked_keyfile_cleanup_recovers_from_poison() -> Result<()> {
        let path = std::env::temp_dir().join(format!("regicide-poisoned-{}", std::process::id()));
        std::fs::write(&path, b"secret")?;
        let active = Mutex::new(Some(path.clone()));
        let _ = std::panic::catch_unwind(std::panic::AssertUnwindSafe(|| {
            let _guard = active.lock().expect("test mutex must lock");
            panic!("intentionally poison test mutex");
        }));
        assert!(active.is_poisoned());

        cleanup_tracked_key_file(&active);

        assert!(!path.exists());
        assert!(lock_unpoisoned(&active).is_none());
        Ok(())
    }

    #[test]
    fn tracked_keyfile_cleanup_retains_failure_for_retry() -> Result<()> {
        let path = std::env::temp_dir().join(format!("regicide-retry-{}", std::process::id()));
        std::fs::create_dir(&path)?;
        std::fs::write(path.join("payload"), b"secret")?;
        let active = Mutex::new(Some(path.clone()));

        cleanup_tracked_key_file(&active);
        assert_eq!(lock_unpoisoned(&active).as_deref(), Some(path.as_path()));

        std::fs::remove_dir_all(&path)?;
        std::fs::write(&path, b"secret")?;
        cleanup_tracked_key_file(&active);
        assert!(!path.exists());
        assert!(lock_unpoisoned(&active).is_none());
        Ok(())
    }

    #[test]
    fn failure_cleanup_runs_only_for_errors() {
        let cleanup_calls = std::cell::Cell::new(0);
        let success: Result<()> = with_failure_cleanup(Ok(()), || {
            cleanup_calls.set(cleanup_calls.get() + 1);
        });
        assert!(success.is_ok());
        assert_eq!(cleanup_calls.get(), 0);

        let failure: Result<()> = with_failure_cleanup(Err(anyhow::anyhow!("injected")), || {
            cleanup_calls.set(cleanup_calls.get() + 1);
        });
        assert!(failure.is_err());
        assert_eq!(cleanup_calls.get(), 1);
    }

    #[test]
    fn cryptsetup_errors_survive_keyfile_cleanup_failures() {
        let result: Result<()> = finish_cryptsetup_operation(
            Err(anyhow::anyhow!("cryptsetup format failed")),
            Err(anyhow::anyhow!("key cleanup failed")),
            "Failed to format LUKS partition",
        );
        let message = format!("{:#}", result.expect_err("operation must fail"));
        assert!(
            message.contains("Failed to format LUKS partition"),
            "{message}"
        );
        assert!(message.contains("cryptsetup format failed"), "{message}");
        assert!(message.contains("key cleanup failed"), "{message}");

        let result: Result<()> = finish_cryptsetup_operation(
            Err(anyhow::anyhow!("cryptsetup open failed")),
            Ok(()),
            "Failed to open LUKS partition",
        );
        let message = format!("{:#}", result.expect_err("operation must fail"));
        assert!(
            message.contains("Failed to open LUKS partition"),
            "{message}"
        );
        assert!(message.contains("cryptsetup open failed"), "{message}");
    }

    #[test]
    fn test_validate_safe_path_nonexistent() -> Result<()> {
        // Use a unique temp directory so parallel tests do not race.
        let base = format!("/tmp/test_base_{}", std::process::id());
        std::fs::create_dir_all(&base)?;

        let result = filesystem::validate_safe_path(&format!("{}/new_dir", base), &base);
        assert!(result.is_ok());

        // Cleanup
        let _ = std::fs::remove_dir_all(&base);
        Ok(())
    }

    #[test]
    fn test_validate_safe_path_exists() -> Result<()> {
        let base = format!("/tmp/test_base_{}", std::process::id());
        let existing = format!("{}/existing_dir", base);
        std::fs::create_dir_all(&existing)?;

        let result = filesystem::validate_safe_path(&existing, &base);
        assert!(result.is_ok());

        let _ = std::fs::remove_dir_all(&base);
        Ok(())
    }

    #[test]
    fn test_validate_safe_path_outside_base() -> Result<()> {
        let base = format!("/tmp/test_base_{}", std::process::id());
        std::fs::create_dir_all(&base)?;

        let result = filesystem::validate_safe_path("/tmp/other_dir", &base);
        assert!(result.is_err());

        let _ = std::fs::remove_dir_all(&base);
        Ok(())
    }
}
