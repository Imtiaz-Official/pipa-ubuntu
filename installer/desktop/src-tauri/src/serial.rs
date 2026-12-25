use crate::models::ProbeInfo;
use crate::partition::parse_probe_lines;
use base64::engine::general_purpose::STANDARD as B64;
use base64::Engine;
use flate2::read::GzDecoder;
use sha2::{Digest, Sha256};
use std::collections::HashSet;
use std::fs::{self, File};
use std::io::Write;
use std::path::Path;
use std::time::{Duration, Instant};

#[cfg(windows)]
use std::ffi::OsStr;
#[cfg(windows)]
use std::os::windows::ffi::OsStrExt;

pub fn unpack_chunk_header(hdr: &[u8]) -> Result<(usize, u32), String> {
    if hdr.len() != 10 || &hdr[0..2] != b"CK" {
        return Err(format!("Invalid chunk header: {:?}", hdr));
    }
    let len = u32::from_be_bytes([hdr[2], hdr[3], hdr[4], hdr[5]]) as usize;
    let crc = u32::from_be_bytes([hdr[6], hdr[7], hdr[8], hdr[9]]);
    Ok((len, crc))
}

#[cfg(windows)]
pub fn discover_serial_ports(include_generic_usb: bool) -> Vec<String> {
    use winreg::enums::HKEY_LOCAL_MACHINE;
    use winreg::RegKey;

    let hklm = RegKey::predef(HKEY_LOCAL_MACHINE);
    let mut active_usbser: Vec<String> = Vec::new();
    let mut active_all: HashSet<String> = HashSet::new();

    // Fast path: check active serial endpoints first (~0.05 ms).
    // When no usbser gadget/modem is active, avoid scanning HKLM\...\Enum\USB.
    if let Ok(sc) = hklm.open_subkey(r"HARDWARE\DEVICEMAP\SERIALCOMM") {
        for (dev_name, val) in sc.enum_values().flatten() {
            let port_val = val.to_string();
            if port_val.is_empty() {
                continue;
            }
            active_all.insert(port_val.clone());
            let dlow = dev_name.to_ascii_lowercase();
            if dlow.contains("bthmodem") {
                continue;
            }
            if dlow.contains("usbser") {
                active_usbser.push(port_val);
            }
        }
    }

    if active_all.is_empty() || (!include_generic_usb && active_usbser.is_empty()) {
        return Vec::new();
    }

    let mut gadget_ports: Vec<String> = Vec::new();
    if let Ok(usb_key) = hklm.open_subkey(r"SYSTEM\CurrentControlSet\Enum\USB") {
        for dev_id in usb_key.enum_keys().flatten() {
            if !dev_id.to_ascii_uppercase().contains("VID_0525") {
                continue;
            }
            if let Ok(vid_key) = usb_key.open_subkey(&dev_id) {
                for inst_id in vid_key.enum_keys().flatten() {
                    if let Ok(dp) = vid_key.open_subkey(format!(r"{}\Device Parameters", inst_id)) {
                        if let Ok(port_name) = dp.get_value::<String, _>("PortName") {
                            if port_name.to_ascii_uppercase().starts_with("COM")
                                && active_all.contains(&port_name)
                                && !gadget_ports.contains(&port_name)
                            {
                                gadget_ports.push(port_name);
                            }
                        }
                    }
                }
            }
        }
    }

    if include_generic_usb {
        for p in active_usbser {
            if !gadget_ports.contains(&p) {
                gadget_ports.push(p);
            }
        }
    }
    gadget_ports
}

#[cfg(unix)]
pub fn discover_serial_ports(include_generic_usb: bool) -> Vec<String> {
    if cfg!(target_os = "macos") {
        let mut ports = Vec::new();
        if let Ok(entries) = fs::read_dir("/dev") {
            for e in entries.flatten() {
                let name = e.file_name().to_string_lossy().to_string();
                if name.starts_with("cu.usbmodem") {
                    ports.push(format!("/dev/{}", name));
                }
            }
        }
        ports.sort();
        return ports;
    }

    let mut verified = Vec::new();
    let mut generic = Vec::new();
    if let Ok(entries) = fs::read_dir("/dev") {
        for e in entries.flatten() {
            let name = e.file_name().to_string_lossy().to_string();
            if !name.starts_with("ttyACM") {
                continue;
            }
            let dev_path = format!("/dev/{}", name);
            let vid_path = format!("/sys/class/tty/{}/device/../idVendor", name);
            if let Ok(vid) = fs::read_to_string(&vid_path) {
                if vid.trim().eq_ignore_ascii_case("0525") {
                    verified.push(dev_path);
                    continue;
                }
            }
            generic.push(dev_path);
        }
    }
    verified.sort();
    generic.sort();
    if include_generic_usb || verified.is_empty() {
        verified.extend(generic);
    }
    verified
}

// ============================================================================
// Native Cross-Platform Serial Transport
// ============================================================================

#[cfg(windows)]
pub struct SerialPort {
    port: String,
    handle: windows_sys::Win32::Foundation::HANDLE,
}

#[cfg(windows)]
unsafe impl Send for SerialPort {}

#[cfg(windows)]
impl SerialPort {
    pub fn open(port: &str) -> Result<Self, String> {
        Self::open_with_timeouts(port, 250, 30000)
    }

    pub fn open_with_timeouts(port: &str, read_ms: u32, write_ms: u32) -> Result<Self, String> {
        use windows_sys::Win32::Foundation::{GetLastError, GENERIC_READ, GENERIC_WRITE, INVALID_HANDLE_VALUE};
        use windows_sys::Win32::Storage::FileSystem::{CreateFileW, OPEN_EXISTING};
        use windows_sys::Win32::Devices::Communication::{
            GetCommState, PurgeComm, SetCommState, SetCommTimeouts, SetupComm, COMMTIMEOUTS, DCB,
            PURGE_RXABORT, PURGE_RXCLEAR, PURGE_TXABORT, PURGE_TXCLEAR,
        };

        let full = if port.starts_with(r"\\.\") {
            port.to_string()
        } else {
            format!(r"\\.\{}", port)
        };
        let wide: Vec<u16> = OsStr::new(&full)
            .encode_wide()
            .chain(std::iter::once(0))
            .collect();

        let h = unsafe {
            CreateFileW(
                wide.as_ptr(),
                GENERIC_READ | GENERIC_WRITE,
                0,
                std::ptr::null(),
                OPEN_EXISTING,
                0,
                std::ptr::null_mut(),
            )
        };
        if h.is_null() || h == INVALID_HANDLE_VALUE {
            let err = unsafe { GetLastError() };
            return Err(format!("Failed to open {} (Win32 error {})", port, err));
        }

        unsafe {
            let mut dcb: DCB = std::mem::zeroed();
            dcb.DCBlength = std::mem::size_of::<DCB>() as u32;
            GetCommState(h, &mut dcb);
            dcb.BaudRate = 115200;
            dcb.ByteSize = 8;
            dcb.Parity = 0;
            dcb.StopBits = 0;
            // fBinary=1, fDtrControl=1, fRtsControl=1
            dcb._bitfield = 0x0001 | (1 << 4) | (1 << 12);
            SetCommState(h, &dcb);

            let to = COMMTIMEOUTS {
                ReadIntervalTimeout: 30,
                ReadTotalTimeoutMultiplier: 0,
                ReadTotalTimeoutConstant: read_ms,
                WriteTotalTimeoutMultiplier: 0,
                WriteTotalTimeoutConstant: write_ms,
            };
            SetCommTimeouts(h, &to);
            SetupComm(h, 4 * 1024 * 1024, 4 * 1024 * 1024);
            PurgeComm(h, PURGE_RXABORT | PURGE_RXCLEAR | PURGE_TXABORT | PURGE_TXCLEAR);
        }

        Ok(Self {
            port: port.to_string(),
            handle: h,
        })
    }

    pub fn write_all(&mut self, data: &[u8]) -> Result<(), String> {
        use windows_sys::Win32::Foundation::GetLastError;
        use windows_sys::Win32::Storage::FileSystem::WriteFile;

        let mut off = 0;
        while off < data.len() {
            let mut written = 0u32;
            let ok = unsafe {
                WriteFile(
                    self.handle,
                    data[off..].as_ptr(),
                    (data.len() - off) as u32,
                    &mut written,
                    std::ptr::null_mut(),
                )
            };
            if ok == 0 {
                let err = unsafe { GetLastError() };
                return Err(format!("WriteFile failed on {} (err={})", self.port, err));
            }
            if written == 0 {
                return Err(format!("WriteFile wrote 0 bytes on {}", self.port));
            }
            off += written as usize;
        }
        Ok(())
    }

    pub fn read_some(&mut self, max_bytes: usize, timeout: Duration) -> Result<Vec<u8>, String> {
        use windows_sys::Win32::Foundation::GetLastError;
        use windows_sys::Win32::Storage::FileSystem::ReadFile;
        use windows_sys::Win32::Devices::Communication::ClearCommError;

        let deadline = Instant::now() + timeout;
        let mut buf = vec![0u8; max_bytes];
        while Instant::now() < deadline {
            let mut errs = 0u32;
            let mut got = 0u32;
            unsafe { ClearCommError(self.handle, &mut errs, std::ptr::null_mut()) };
            let ok = unsafe {
                ReadFile(
                    self.handle,
                    buf.as_mut_ptr(),
                    max_bytes as u32,
                    &mut got,
                    std::ptr::null_mut(),
                )
            };
            if ok == 0 {
                let err = unsafe { GetLastError() };
                return Err(format!("ReadFile failed on {} (err={})", self.port, err));
            }
            if got > 0 {
                buf.truncate(got as usize);
                return Ok(buf);
            }
        }
        Ok(Vec::new())
    }
}

#[cfg(windows)]
impl Drop for SerialPort {
    fn drop(&mut self) {
        unsafe {
            windows_sys::Win32::Foundation::CloseHandle(self.handle);
        }
    }
}

#[cfg(unix)]
pub struct SerialPort {
    port: String,
    fd: libc::c_int,
}

#[cfg(unix)]
impl SerialPort {
    pub fn open(port: &str) -> Result<Self, String> {
        Self::open_with_timeouts(port, 200, 5000)
    }

    pub fn open_with_timeouts(port: &str, _read_ms: u32, _write_ms: u32) -> Result<Self, String> {
        use std::ffi::CString;
        let cpath = CString::new(port).map_err(|e| e.to_string())?;
        let fd = unsafe { libc::open(cpath.as_ptr(), libc::O_RDWR | libc::O_NOCTTY | libc::O_NONBLOCK) };
        if fd < 0 {
            return Err(format!("Failed to open {}: {}", port, std::io::Error::last_os_error()));
        }
        unsafe {
            let mut t: libc::termios = std::mem::zeroed();
            libc::tcgetattr(fd, &mut t);
            libc::cfmakeraw(&mut t);
            t.c_cflag |= libc::CS8 | libc::CREAD | libc::CLOCAL;
            t.c_cc[libc::VMIN] = 0;
            t.c_cc[libc::VTIME] = 2;
            libc::tcsetattr(fd, libc::TCSANOW, &t);
            libc::tcflush(fd, libc::TCIOFLUSH);
        }
        Ok(Self {
            port: port.to_string(),
            fd,
        })
    }

    pub fn write_all(&mut self, data: &[u8]) -> Result<(), String> {
        let mut off = 0;
        while off < data.len() {
            let n = unsafe { libc::write(self.fd, data[off..].as_ptr() as *const _, data.len() - off) };
            if n < 0 {
                return Err(format!("write failed on {}: {}", self.port, std::io::Error::last_os_error()));
            }
            off += n as usize;
        }
        Ok(())
    }

    pub fn read_some(&mut self, max_bytes: usize, timeout: Duration) -> Result<Vec<u8>, String> {
        let deadline = Instant::now() + timeout;
        let mut buf = vec![0u8; max_bytes];
        while Instant::now() < deadline {
            let rem = deadline.saturating_duration_since(Instant::now());
            let wait_ms = rem.min(Duration::from_millis(250));
            let mut rfds: libc::fd_set = unsafe { std::mem::zeroed() };
            unsafe {
                libc::FD_ZERO(&mut rfds);
                libc::FD_SET(self.fd, &mut rfds);
            }
            let mut tv = libc::timeval {
                tv_sec: wait_ms.as_secs() as _,
                tv_usec: wait_ms.subsec_micros() as _,
            };
            let sel = unsafe { libc::select(self.fd + 1, &mut rfds, std::ptr::null_mut(), std::ptr::null_mut(), &mut tv) };
            if sel > 0 {
                let n = unsafe { libc::read(self.fd, buf.as_mut_ptr() as *mut _, max_bytes) };
                if n > 0 {
                    buf.truncate(n as usize);
                    return Ok(buf);
                }
            }
        }
        Ok(Vec::new())
    }
}

#[cfg(unix)]
impl Drop for SerialPort {
    fn drop(&mut self) {
        unsafe { libc::close(self.fd) };
    }
}

impl SerialPort {
    pub fn read_exact(&mut self, n: usize, timeout: Duration) -> Result<Vec<u8>, String> {
        let deadline = Instant::now() + timeout;
        let mut out = Vec::with_capacity(n);
        while out.len() < n {
            let rem = deadline.saturating_duration_since(Instant::now());
            if rem.is_zero() {
                return Err(format!(
                    "Timed out reading {} bytes from {} (got {})",
                    n,
                    self.port,
                    out.len()
                ));
            }
            let chunk = self.read_some(n - out.len(), rem.min(Duration::from_secs(1)))?;
            out.extend_from_slice(&chunk);
        }
        Ok(out)
    }

    pub fn read_line(&mut self, timeout: Duration) -> Result<String, String> {
        let deadline = Instant::now() + timeout;
        let mut buf = Vec::new();
        loop {
            let rem = deadline.saturating_duration_since(Instant::now());
            if rem.is_zero() {
                return Err(format!("Timed out waiting for line from {}", self.port));
            }
            let ch = self.read_some(1, rem.min(Duration::from_millis(500)))?;
            if ch.is_empty() {
                continue;
            }
            if ch[0] == b'\r' {
                continue;
            }
            if ch[0] == b'\n' {
                return Ok(String::from_utf8_lossy(&buf).to_string());
            }
            buf.push(ch[0]);
        }
    }

    pub fn drain(&mut self) {
        while let Ok(v) = self.read_some(4096, Duration::from_millis(50)) {
            if v.is_empty() {
                break;
            }
        }
    }
}

// ============================================================================
// High-Level Pipa Installer Agent Client
// ============================================================================

pub const RECLAIM_CONFIRM_TOKEN: &str = "PIPA_RESTORE_STOCK";

pub(crate) fn validate_reclaim_token(confirm_token: &str) -> Result<(), String> {
    if confirm_token != RECLAIM_CONFIRM_TOKEN {
        return Err(format!(
            "Refusing to send RECLAIM without {} token.",
            RECLAIM_CONFIRM_TOKEN
        ));
    }
    Ok(())
}

/// Fast non-blocking probe (<200 ms) distinguishing the RAM-only `pipa-installer-boot.img`
/// agent from booted Fedora Linux (`CONFIG_USB_G_SERIAL=y` sharing VID_0525).
pub fn probe_installer_ping(port: &str) -> bool {
    let Ok(mut ser) = SerialPort::open_with_timeouts(port, 120, 100) else {
        return false;
    };
    ser.drain();
    if ser.write_all(b"PING\n").is_err() {
        return false;
    }
    if let Ok(line) = ser.read_line(Duration::from_millis(220)) {
        return line.starts_with("OK PONG");
    }
    false
}

const FAST_CHUNK_BYTES: usize = 2 * 1024 * 1024;
const FAST_ZERO_COALESCE_MAX: u64 = 128 * 1024 * 1024;

fn is_all_zero(data: &[u8]) -> bool {
    let rem_len = data.len() % 8;
    let (head, tail) = data.split_at(data.len() - rem_len);
    head.chunks_exact(8)
        .all(|c| u64::from_ne_bytes(c.try_into().unwrap()) == 0)
        && tail.iter().all(|&b| b == 0)
}

fn read_full_chunk(file: &mut File, buf: &mut [u8]) -> Result<usize, String> {
    use std::io::Read;
    let mut got = 0usize;
    while got < buf.len() {
        let n = file.read(&mut buf[got..]).map_err(|e| e.to_string())?;
        if n == 0 {
            break;
        }
        got += n;
    }
    Ok(got)
}

pub(crate) fn pong_supports_flash_fast(line: &str) -> bool {
    line.split_whitespace().any(|tok| {
        tok == "FLASHFAST"
            || tok
                .strip_prefix("CAPS=")
                .is_some_and(|caps| caps.split(',').any(|c| c == "FLASHFAST"))
    })
}

pub(crate) fn pack_flash_frame(data: &[u8]) -> Vec<u8> {
    if !data.is_empty() && is_all_zero(data) {
        let len = data.len() as u32;
        let inv = !len;
        let mut frame = Vec::with_capacity(10);
        frame.extend_from_slice(b"ZF");
        frame.extend_from_slice(&len.to_be_bytes());
        frame.extend_from_slice(&inv.to_be_bytes());
        return frame;
    }
    let len = data.len() as u32;
    let crc = if data.is_empty() {
        0
    } else {
        crc32fast::hash(data)
    };
    let mut frame = Vec::with_capacity(10 + data.len());
    frame.extend_from_slice(b"CK");
    frame.extend_from_slice(&len.to_be_bytes());
    frame.extend_from_slice(&crc.to_be_bytes());
    frame.extend_from_slice(data);
    frame
}

pub(crate) fn pack_fast_zero_frame(zlen: u64) -> Vec<u8> {
    let wlen = (zlen >> 32) as u32;
    let olen = zlen as u32;
    let tag = !olen;
    let mut frame = Vec::with_capacity(14);
    frame.extend_from_slice(b"Z4");
    frame.extend_from_slice(&wlen.to_be_bytes());
    frame.extend_from_slice(&olen.to_be_bytes());
    frame.extend_from_slice(&tag.to_be_bytes());
    frame
}

pub(crate) fn pack_fast_frame(data: &[u8]) -> Vec<u8> {
    if data.is_empty() {
        let mut frame = Vec::with_capacity(14);
        frame.extend_from_slice(b"CK");
        frame.extend_from_slice(&0u32.to_be_bytes());
        frame.extend_from_slice(&0u32.to_be_bytes());
        frame.extend_from_slice(&0u32.to_be_bytes());
        return frame;
    }
    if is_all_zero(data) {
        return pack_fast_zero_frame(data.len() as u64);
    }

    let olen = data.len() as u32;
    let crc = crc32fast::hash(data);
    let mut encoder = flate2::write::DeflateEncoder::new(
        Vec::with_capacity(data.len() / 2),
        flate2::Compression::fast(),
    );
    if encoder.write_all(data).is_ok() {
        if let Ok(comp) = encoder.finish() {
            if !comp.is_empty() && comp.len() < data.len() * 9 / 10 {
                let wlen = comp.len() as u32;
                let mut frame = Vec::with_capacity(14 + comp.len());
                frame.extend_from_slice(b"DF");
                frame.extend_from_slice(&wlen.to_be_bytes());
                frame.extend_from_slice(&olen.to_be_bytes());
                frame.extend_from_slice(&crc.to_be_bytes());
                frame.extend_from_slice(&comp);
                return frame;
            }
        }
    }

    let mut frame = Vec::with_capacity(14 + data.len());
    frame.extend_from_slice(b"CK");
    frame.extend_from_slice(&olen.to_be_bytes());
    frame.extend_from_slice(&olen.to_be_bytes());
    frame.extend_from_slice(&crc.to_be_bytes());
    frame.extend_from_slice(data);
    frame
}

pub struct PipaAgentClient {
    ser: SerialPort,
    supports_flash_fast: Option<bool>,
}

impl PipaAgentClient {
    pub fn connect(port: &str) -> Result<Self, String> {
        Ok(Self {
            ser: SerialPort::open(port)?,
            supports_flash_fast: None,
        })
    }

    pub fn supports_flash_fast(&self) -> bool {
        self.supports_flash_fast.unwrap_or(false)
    }

    pub fn ping(&mut self, retries: usize) -> Result<String, String> {
        for _ in 0..retries {
            self.ser.drain();
            self.ser.write_all(b"PING\n")?;
            if let Ok(line) = self.ser.read_line(Duration::from_millis(2500)) {
                if line.starts_with("OK PONG") {
                    self.supports_flash_fast = Some(pong_supports_flash_fast(&line));
                    return Ok(line);
                }
            }
            std::thread::sleep(Duration::from_millis(250));
        }
        Err("No PIPA-INSTALLER response on serial port".into())
    }

    pub fn probe(&mut self) -> Result<ProbeInfo, String> {
        self.ser.drain();
        self.ser.write_all(b"PROBE\n")?;
        let mut lines = Vec::new();
        let mut started = false;
        let deadline = Instant::now() + Duration::from_secs(20);
        while Instant::now() < deadline {
            let line = self.ser.read_line(Duration::from_secs(5))?;
            if line == "BEGIN" {
                started = true;
                continue;
            }
            if line == "END" {
                break;
            }
            if started {
                lines.push(line);
            }
        }
        if !started {
            return Err("PROBE did not receive BEGIN/END block from installer agent.".into());
        }
        Ok(parse_probe_lines(&lines))
    }

    pub fn backup<F>(
        &mut self,
        target: &str,
        dest_file: &Path,
        mut progress_cb: F,
    ) -> Result<(u64, String), String>
    where
        F: FnMut(u64, u64, f64),
    {
        self.ser.drain();
        self.ser
            .write_all(format!("BACKUP {}\n", target).as_bytes())?;
        let hdr_line = self.ser.read_line(Duration::from_secs(30))?;
        if hdr_line.starts_with("ERR") {
            return Err(format!("Tablet refused BACKUP {}: {}", target, hdr_line));
        }
        let parts: Vec<&str> = hdr_line.split_whitespace().collect();
        if parts.len() < 5 || parts[0] != "STREAM_BEGIN" {
            return Err(format!("Unexpected BACKUP header: {:?}", hdr_line));
        }
        let expected_bytes = parts[2].parse::<u64>().unwrap_or(0);
        let expected_sha = parts[3].to_ascii_lowercase();
        if parts[4] != "gzip" {
            return Err(format!("Unsupported backup codec: {}", parts[4]));
        }

        if let Some(parent) = dest_file.parent() {
            fs::create_dir_all(parent).map_err(|e| e.to_string())?;
        }
        let part_path = dest_file.with_extension("part");

        // Receive all CRC32-verified compressed chunks into an in-memory buffer first
        // (<= boot_a compressed ~120 MB, dtbo_a ~10 MB) or stream straight into temp .gz
        let gz_path = dest_file.with_extension("gz.part");
        let mut gz_file = File::create(&gz_path).map_err(|e| e.to_string())?;

        self.ser.write_all(b"N")?;
        let t0 = Instant::now();
        let mut comp_total = 0u64;

        loop {
            let mut retries = 0usize;
            let (len, payload) = loop {
                let res = (|| -> Result<(usize, Vec<u8>), String> {
                    let hdr = self.ser.read_exact(10, Duration::from_secs(20))?;
                    let (l, exp_crc) = unpack_chunk_header(&hdr)?;
                    let pay = if l > 0 {
                        self.ser.read_exact(l, Duration::from_secs(20))?
                    } else {
                        Vec::new()
                    };
                    let act_crc = if l > 0 {
                        crc32fast::hash(&pay)
                    } else {
                        0
                    };
                    if act_crc != exp_crc {
                        return Err(format!(
                            "CRC mismatch (expected {:#x}, got {:#x})",
                            exp_crc, act_crc
                        ));
                    }
                    Ok((l, pay))
                })();

                match res {
                    Ok(v) => break v,
                    Err(e) => {
                        retries += 1;
                        if retries > 5 {
                            let _ = self.ser.write_all(b"A");
                            let _ = fs::remove_file(&gz_path);
                            return Err(format!("Backup transfer failed for {}: {}", target, e));
                        }
                        self.ser.drain();
                        self.ser.write_all(b"R")?;
                    }
                }
            };

            if len == 0 {
                break;
            }
            gz_file.write_all(&payload).map_err(|e| e.to_string())?;
            comp_total += len as u64;
            let elapsed = t0.elapsed().as_secs_f64().max(0.05);
            let mbps = (comp_total as f64 / 1_048_576.0) / elapsed;
            // Approximate raw progress before final decompress
            let est_raw = comp_total.min(expected_bytes);
            progress_cb(est_raw, expected_bytes.max(1), mbps);
            self.ser.write_all(b"N")?;
        }
        gz_file.flush().map_err(|e| e.to_string())?;
        drop(gz_file);

        // Decompress & compute exact SHA-256
        let gz_in = File::open(&gz_path).map_err(|e| e.to_string())?;
        let mut dec = GzDecoder::new(gz_in);
        let mut out_f = File::create(&part_path).map_err(|e| e.to_string())?;
        let mut hasher = Sha256::new();
        let mut raw_written = 0u64;
        let mut buf = [0u8; 65536];
        loop {
            let n = std::io::Read::read(&mut dec, &mut buf).map_err(|e| e.to_string())?;
            if n == 0 {
                break;
            }
            out_f.write_all(&buf[..n]).map_err(|e| e.to_string())?;
            hasher.update(&buf[..n]);
            raw_written += n as u64;
        }
        out_f.flush().map_err(|e| e.to_string())?;
        drop(out_f);
        let _ = fs::remove_file(&gz_path);

        let actual_sha = format!("{:x}", hasher.finalize());
        if raw_written != expected_bytes || actual_sha != expected_sha {
            let _ = fs::remove_file(&part_path);
            return Err(format!(
                "SHA-256 verification failed for {}! bytes={}/{}, sha={} != {}",
                target,
                raw_written,
                expected_bytes,
                &actual_sha[..12.min(actual_sha.len())],
                &expected_sha[..12.min(expected_sha.len())]
            ));
        }

        fs::rename(&part_path, dest_file).map_err(|e| e.to_string())?;
        let elapsed = t0.elapsed().as_secs_f64().max(0.05);
        let raw_mbps = (raw_written as f64 / 1_048_576.0) / elapsed;
        progress_cb(raw_written, expected_bytes, raw_mbps);
        Ok((raw_written, actual_sha))
    }

    pub fn repartition(
        &mut self,
        fedora_gib: u64,
        include_esp: bool,
        confirm_token: &str,
    ) -> Result<String, String> {
        if confirm_token != "PIPA_WIPE_USERDATA" {
            return Err("Refusing to send REPART without PIPA_WIPE_USERDATA token.".into());
        }
        let esp_flag = if include_esp { 1 } else { 0 };
        self.ser.drain();
        self.ser.write_all(
            format!("REPART {} {} {}\n", fedora_gib, esp_flag, confirm_token).as_bytes(),
        )?;
        let reply = self.ser.read_line(Duration::from_secs(60))?;
        if !reply.starts_with("OK ") {
            return Err(format!("Repartition failed on tablet: {}", reply));
        }
        Ok(reply)
    }

    pub fn reclaim_stock_layout(&mut self, confirm_token: &str) -> Result<String, String> {
        validate_reclaim_token(confirm_token)?;
        self.ser.drain();
        self.ser
            .write_all(format!("RECLAIM {}\n", confirm_token).as_bytes())?;
        let reply = self.ser.read_line(Duration::from_secs(60))?;
        if !reply.starts_with("OK ") {
            return Err(format!("Stock layout reclaim failed on tablet: {}", reply));
        }
        Ok(reply)
    }

    pub fn provision(&mut self, env_content: &str) -> Result<String, String> {
        let b64 = B64.encode(env_content.as_bytes());
        self.ser.drain();
        self.ser
            .write_all(format!("PROVISION {}\n", b64).as_bytes())?;
        let reply = self.ser.read_line(Duration::from_secs(30))?;
        if !reply.starts_with("OK ") {
            return Err(format!("First-boot provisioning failed: {}", reply));
        }
        Ok(reply)
    }

    pub fn flash_linux<F>(&mut self, root_img: &Path, mut progress_cb: F) -> Result<String, String>
    where
        F: FnMut(u64, u64, f64),
    {
        let use_fast = match self.supports_flash_fast {
            Some(v) => v,
            None => {
                let _ = self.ping(1);
                self.supports_flash_fast.unwrap_or(false)
            }
        };
        if use_fast {
            return self.flash_linux_fast(root_img, progress_cb);
        }

        let total_bytes = std::fs::metadata(root_img)
            .map_err(|e| format!("Failed reading {}: {}", root_img.display(), e))?
            .len();
        if total_bytes == 0 {
            return Err("root.img is empty".into());
        }

        self.ser.drain();
        self.ser
            .write_all(format!("FLASH_LINUX {}\n", total_bytes).as_bytes())?;
        let hdr = self.ser.read_line(Duration::from_secs(30))?;
        if !hdr.starts_with("READY_FLASH") {
            return Err(format!("Tablet refused FLASH_LINUX: {}", hdr));
        }
        let ready = self.ser.read_line(Duration::from_secs(30))?;
        if ready != "READY" {
            return Err(format!("pipa_io recv not ready: {}", ready));
        }

        let mut f = File::open(root_img).map_err(|e| e.to_string())?;
        let mut buf = vec![0u8; 65536];
        let mut sent = 0u64;
        let t0 = Instant::now();

        loop {
            let got = read_full_chunk(&mut f, &mut buf)?;
            if got == 0 {
                break;
            }

            let frame = pack_flash_frame(&buf[..got]);
            let mut ok_chunk = false;
            for _ in 0..6 {
                self.ser.write_all(&frame)?;
                let ack = self.ser.read_exact(1, Duration::from_secs(30))?;
                if ack[0] == b'N' {
                    ok_chunk = true;
                    break;
                }
                if ack[0] != b'R' {
                    return Err(format!(
                        "FLASH_LINUX aborted at {} bytes (ack={:?})",
                        sent, ack[0] as char
                    ));
                }
            }
            if !ok_chunk {
                return Err(format!("FLASH_LINUX exceeded retries at {} bytes", sent));
            }
            sent += got as u64;
            let el = t0.elapsed().as_secs_f64().max(0.05);
            let mbps = (sent as f64 / 1_048_576.0) / el;
            progress_cb(sent, total_bytes, mbps);
        }

        let eof_frame = pack_flash_frame(&[]);
        self.ser.write_all(&eof_frame)?;
        let end_ack = self.ser.read_exact(1, Duration::from_secs(60))?;
        if end_ack[0] != b'O' {
            return Err(format!("FLASH_LINUX EOF failed (ack={:?})", end_ack[0] as char));
        }

        let reply = self.ser.read_line(Duration::from_secs(180))?;
        if !reply.starts_with("OK FLASHED") {
            return Err(format!("FLASH_LINUX verification/e2fsck failed: {}", reply));
        }
        Ok(reply)
    }

    pub fn flash_linux_fast<F>(
        &mut self,
        root_img: &Path,
        mut progress_cb: F,
    ) -> Result<String, String>
    where
        F: FnMut(u64, u64, f64),
    {
        let total_bytes = std::fs::metadata(root_img)
            .map_err(|e| format!("Failed reading {}: {}", root_img.display(), e))?
            .len();
        if total_bytes == 0 {
            return Err("root.img is empty".into());
        }

        self.ser.drain();
        self.ser
            .write_all(format!("FLASH_LINUX_FAST {}\n", total_bytes).as_bytes())?;
        let hdr = self.ser.read_line(Duration::from_secs(30))?;
        if !hdr.starts_with("READY_FLASH_FAST") {
            return Err(format!("Tablet refused FLASH_LINUX_FAST: {}", hdr));
        }
        let ready = self.ser.read_line(Duration::from_secs(30))?;
        if ready != "READY_FAST" {
            return Err(format!("pipa_io recvfast not ready: {}", ready));
        }

        let mut f = File::open(root_img).map_err(|e| e.to_string())?;
        let t0 = Instant::now();

        std::thread::scope(|s| -> Result<(), String> {
            let (tx, rx) = std::sync::mpsc::sync_channel::<Result<(Vec<u8>, u64), String>>(2);

            s.spawn(move || {
                let mut buf = vec![0u8; FAST_CHUNK_BYTES];
                let mut pending_zeros: u64 = 0;

                loop {
                    match read_full_chunk(&mut f, &mut buf) {
                        Err(e) => {
                            let _ = tx.send(Err(e));
                            break;
                        }
                        Ok(0) => {
                            if pending_zeros > 0 {
                                let _ = tx.send(Ok((
                                    pack_fast_zero_frame(pending_zeros),
                                    pending_zeros,
                                )));
                            }
                            break;
                        }
                        Ok(got) => {
                            let chunk = &buf[..got];
                            if is_all_zero(chunk) {
                                pending_zeros += got as u64;
                                if pending_zeros >= FAST_ZERO_COALESCE_MAX {
                                    if tx
                                        .send(Ok((
                                            pack_fast_zero_frame(pending_zeros),
                                            pending_zeros,
                                        )))
                                        .is_err()
                                    {
                                        break;
                                    }
                                    pending_zeros = 0;
                                }
                            } else {
                                if pending_zeros > 0 {
                                    if tx
                                        .send(Ok((
                                            pack_fast_zero_frame(pending_zeros),
                                            pending_zeros,
                                        )))
                                        .is_err()
                                    {
                                        break;
                                    }
                                    pending_zeros = 0;
                                }
                                let frame = pack_fast_frame(chunk);
                                if tx.send(Ok((frame, got as u64))).is_err() {
                                    break;
                                }
                            }
                        }
                    }
                }
            });

            let send_res: Result<(), String> = (|| {
                let mut sent = 0u64;
                for item in rx.iter() {
                    let (frame, raw_bytes) = item?;
                    let mut ok_chunk = false;
                    for _ in 0..6 {
                        self.ser.write_all(&frame)?;
                        let ack = self.ser.read_exact(1, Duration::from_secs(60))?;
                        if ack[0] == b'N' {
                            ok_chunk = true;
                            break;
                        }
                        if ack[0] != b'R' {
                            return Err(format!(
                                "FLASH_LINUX_FAST aborted at {} bytes (ack={:?})",
                                sent, ack[0] as char
                            ));
                        }
                    }
                    if !ok_chunk {
                        return Err(format!(
                            "FLASH_LINUX_FAST exceeded retries at {} bytes",
                            sent
                        ));
                    }
                    sent += raw_bytes;
                    let el = t0.elapsed().as_secs_f64().max(0.05);
                    let mbps = (sent as f64 / 1_048_576.0) / el;
                    progress_cb(sent, total_bytes, mbps);
                }
                Ok(())
            })();

            // Close receiver before scope joins the producer so early errors never block tx.send.
            drop(rx);
            send_res
        })?;

        let eof_frame = pack_fast_frame(&[]);
        self.ser.write_all(&eof_frame)?;
        let end_ack = self.ser.read_exact(1, Duration::from_secs(60))?;
        if end_ack[0] != b'O' {
            return Err(format!(
                "FLASH_LINUX_FAST EOF failed (ack={:?})",
                end_ack[0] as char
            ));
        }

        let reply = self.ser.read_line(Duration::from_secs(180))?;
        if !reply.starts_with("OK FLASHED") {
            return Err(format!(
                "FLASH_LINUX_FAST verification/e2fsck failed: {}",
                reply
            ));
        }
        Ok(reply)
    }

    pub fn reboot(&mut self, mode: &str) -> Result<String, String> {
        self.ser.drain();
        self.ser
            .write_all(format!("REBOOT {}\n", mode).as_bytes())?;
        Ok(self
            .ser
            .read_line(Duration::from_secs(5))
            .unwrap_or_else(|_| format!("OK REBOOTING {}", mode)))
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn test_chunk_header_decode() {
        let payload = b"hello pipa backup";
        let crc = crc32fast::hash(payload);
        let mut hdr = Vec::from(&b"CK"[..]);
        hdr.extend_from_slice(&(payload.len() as u32).to_be_bytes());
        hdr.extend_from_slice(&crc.to_be_bytes());
        let (len, parsed) = unpack_chunk_header(&hdr).unwrap();
        assert_eq!(len, payload.len());
        assert_eq!(parsed, crc);
        assert!(unpack_chunk_header(b"BADHEADER!").is_err());
    }

    #[test]
    fn test_reclaim_stock_layout_requires_token() {
        assert!(validate_reclaim_token("PIPA_RESTORE_STOCK").is_ok());
        assert!(validate_reclaim_token("").is_err());
        assert!(validate_reclaim_token("PIPA_WIPE_USERDATA").is_err());
        assert!(validate_reclaim_token("pipa_restore_stock").is_err());
    }

    #[test]
    fn test_pack_flash_frame_zero_and_data() {
        let zeros = vec![0u8; 65536];
        let zf = pack_flash_frame(&zeros);
        assert_eq!(&zf[0..2], b"ZF");
        assert_eq!(zf.len(), 10);
        assert_eq!(u32::from_be_bytes([zf[2], zf[3], zf[4], zf[5]]), 65536);
        assert_eq!(u32::from_be_bytes([zf[6], zf[7], zf[8], zf[9]]), !65536u32);

        let data = b"fedora_pipa_ext4";
        let ck = pack_flash_frame(data);
        assert_eq!(&ck[0..2], b"CK");
        assert_eq!(ck.len(), 10 + data.len());
        assert_eq!(u32::from_be_bytes([ck[2], ck[3], ck[4], ck[5]]), data.len() as u32);
        assert_eq!(
            u32::from_be_bytes([ck[6], ck[7], ck[8], ck[9]]),
            crc32fast::hash(data)
        );
        assert_eq!(&ck[10..], data);

        let eof = pack_flash_frame(&[]);
        assert_eq!(&eof[0..2], b"CK");
        assert_eq!(eof.len(), 10);
        assert_eq!(u32::from_be_bytes([eof[2], eof[3], eof[4], eof[5]]), 0);
    }

    #[test]
    fn test_pack_fast_frame_z4_df_ck_eof() {
        use flate2::read::DeflateDecoder;
        use std::io::Read;

        // 1. Z4 zero-fill frame via pack_fast_frame (2 MiB zeros) and pack_fast_zero_frame (128 MiB + >4 GiB)
        let zeros = vec![0u8; FAST_CHUNK_BYTES];
        let z4 = pack_fast_frame(&zeros);
        assert_eq!(z4.len(), 14);
        assert_eq!(&z4[0..2], b"Z4");
        assert_eq!(u32::from_be_bytes([z4[2], z4[3], z4[4], z4[5]]), 0);
        assert_eq!(
            u32::from_be_bytes([z4[6], z4[7], z4[8], z4[9]]),
            FAST_CHUNK_BYTES as u32
        );
        assert_eq!(
            u32::from_be_bytes([z4[10], z4[11], z4[12], z4[13]]),
            !(FAST_CHUNK_BYTES as u32)
        );

        let big_zlen: u64 = (5u64 << 32) | 0x0800_0000u64;
        let z4_big = pack_fast_zero_frame(big_zlen);
        assert_eq!(z4_big.len(), 14);
        assert_eq!(&z4_big[0..2], b"Z4");
        assert_eq!(u32::from_be_bytes([z4_big[2], z4_big[3], z4_big[4], z4_big[5]]), 5);
        assert_eq!(
            u32::from_be_bytes([z4_big[6], z4_big[7], z4_big[8], z4_big[9]]),
            0x0800_0000
        );
        assert_eq!(
            u32::from_be_bytes([z4_big[10], z4_big[11], z4_big[12], z4_big[13]]),
            !0x0800_0000u32
        );

        // 2. DF raw deflate frame + DeflateDecoder round-trip
        let compressible: Vec<u8> = b"ubuntu_pipa_ext4_block_data_0123456789abcdef"
            .iter()
            .copied()
            .cycle()
            .take(128 * 1024)
            .collect();
        let df = pack_fast_frame(&compressible);
        assert_eq!(&df[0..2], b"DF");
        let df_wlen = u32::from_be_bytes([df[2], df[3], df[4], df[5]]) as usize;
        let df_olen = u32::from_be_bytes([df[6], df[7], df[8], df[9]]) as usize;
        let df_tag = u32::from_be_bytes([df[10], df[11], df[12], df[13]]);
        assert_eq!(df_olen, compressible.len());
        assert!(df_wlen > 0 && df_wlen < compressible.len() * 9 / 10);
        assert_eq!(df.len(), 14 + df_wlen);
        assert_eq!(df_tag, crc32fast::hash(&compressible));

        let mut dec = DeflateDecoder::new(&df[14..]);
        let mut round_trip = Vec::new();
        dec.read_to_end(&mut round_trip).unwrap();
        assert_eq!(round_trip, compressible);

        // 3. CK raw fallback frame for incompressible data
        let mut state: u64 = 0x9E37_79B9_7F4A_7C15;
        let mut incompressible = vec![0u8; 64 * 1024];
        for b in &mut incompressible {
            state ^= state << 13;
            state ^= state >> 7;
            state ^= state << 17;
            *b = (state >> 24) as u8;
        }
        let ck = pack_fast_frame(&incompressible);
        assert_eq!(&ck[0..2], b"CK");
        assert_eq!(
            u32::from_be_bytes([ck[2], ck[3], ck[4], ck[5]]) as usize,
            incompressible.len()
        );
        assert_eq!(
            u32::from_be_bytes([ck[6], ck[7], ck[8], ck[9]]) as usize,
            incompressible.len()
        );
        assert_eq!(
            u32::from_be_bytes([ck[10], ck[11], ck[12], ck[13]]),
            crc32fast::hash(&incompressible)
        );
        assert_eq!(ck.len(), 14 + incompressible.len());
        assert_eq!(&ck[14..], &incompressible[..]);

        // 4. EOF frame
        let eof = pack_fast_frame(&[]);
        assert_eq!(eof.len(), 14);
        assert_eq!(&eof[0..2], b"CK");
        assert_eq!(&eof[2..14], &[0u8; 12]);
    }

    #[test]
    fn test_pong_supports_flash_fast() {
        assert!(pong_supports_flash_fast(
            "OK PONG PIPA-INSTALLER v3 CAPS=FLASH64 FLASHFAST"
        ));
        assert!(pong_supports_flash_fast(
            "OK PONG PIPA-INSTALLER v3 CAPS=FLASH64,FLASHFAST"
        ));
        assert!(!pong_supports_flash_fast(
            "OK PONG PIPA-INSTALLER v2 CAPS=FLASH64"
        ));
        assert!(!pong_supports_flash_fast("OK PONG PIPA-INSTALLER v1"));
    }
}
