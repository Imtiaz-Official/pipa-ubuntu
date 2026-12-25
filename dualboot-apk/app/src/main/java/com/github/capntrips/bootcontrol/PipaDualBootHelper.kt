package com.github.capntrips.bootcontrol

import android.content.Context
import android.net.Uri
import com.topjohnwu.superuser.Shell
import java.io.BufferedInputStream
import java.io.File
import java.util.TimeZone
import java.util.zip.ZipInputStream

data class PipaDualBootStatus(
    val hasLinuxPartition: Boolean = false,
    val linuxSizeGiB: String = "N/A",
    val linuxBytes: Long = 0L,
    val hasEspPartition: Boolean = false,
    val espBytes: Long = 0L,
    val totalSdaBytes: Long = 0L,
    val userdataPartNum: Int = 34,
    val userdataStartBytes: Long = 0L,
    val userdataBytes: Long = 0L,
    val dataUsedBytes: Long = 0L,
    val discoveredZips: List<String> = emptyList(),
    val backupPath: String = "/sdcard/Download/PipaDualBoot",
    val hasBackup: Boolean = false,
    val activeSlotSuffix: String = "_a",
    val inactiveSlotSuffix: String = "_b",
    val activeSlotLabel: String = "Slot A",
    val inactiveSlotLabel: String = "Slot B"
)

data class PipaProvisionConfig(
    val username: String = "user",
    val password: String = "",
    val rootPassword: String = "",
    val hostname: String = "pipa-ubuntu",
    val autoLogin: Boolean = false,
    val timezone: String = TimeZone.getDefault().id,
    val wifiSsid: String = "",
    val wifiPassword: String = ""
)

data class RepartitionPlan(
    val valid: Boolean,
    val summary: String,
    val script: String,
    val userdataPartNum: Int,
    val androidGiB: Double,
    val fedoraGiB: Double,
    val espMiB: Int
)

data class FlashProgress(
    val stage: String,
    val fraction: Float? = null,
    val detail: String = ""
)

object PipaDualBootHelper {
    private const val BACKUP_DIR = "/sdcard/Download/PipaDualBoot"
    private const val LINUX_MNT = "/data/local/tmp/pipa_linux_mnt"
    private const val ONE_GB_DEC = 1_000_000_000.0
    private const val ONE_GIB = 1024.0 * 1024.0 * 1024.0

    fun shQuote(value: String): String = "'" + value.replace("'", "'\\''") + "'"

    fun formatGiB(bytes: Long): String =
        if (bytes > 0L) String.format("%.1f GiB", bytes.toDouble() / ONE_GIB) else "N/A"

    fun activeSlotSuffix(): String {
        val raw = Shell.cmd("getprop ro.boot.slot_suffix").exec().out.firstOrNull()?.trim()
        return if (raw == "_b") "_b" else "_a"
    }

    fun inactiveSlotSuffix(active: String = activeSlotSuffix()): String =
        if (active == "_b") "_a" else "_b"

    fun slotLabel(suffix: String): String =
        if (suffix == "_b") "Slot B" else "Slot A"

    fun probe(): PipaDualBootStatus {
        val active = activeSlotSuffix()
        val inactive = inactiveSlotSuffix(active)
        val res = Shell.cmd(
            "if [ -e /dev/block/by-name/linux ]; then echo LINUX_OK; blockdev --getsize64 /dev/block/by-name/linux 2>/dev/null || echo 0; else echo LINUX_NO; echo 0; fi",
            "if [ -e /dev/block/by-name/esp ]; then echo ESP_OK; blockdev --getsize64 /dev/block/by-name/esp 2>/dev/null || echo 0; elif [ -e /dev/block/by-name/fedora_esp ]; then echo ESP_OK; blockdev --getsize64 /dev/block/by-name/fedora_esp 2>/dev/null || echo 0; else echo ESP_NO; echo 0; fi",
            "if [ -s $BACKUP_DIR/boot${active}.img ] && [ -s $BACKUP_DIR/dtbo${active}.img ]; then echo BAK_OK; elif [ -s $BACKUP_DIR/boot_a.img ] && [ -s $BACKUP_DIR/dtbo_a.img ]; then echo BAK_OK; else echo BAK_NO; fi",
            "cat /sys/class/block/sda/size 2>/dev/null || echo 0",
            "UD=\$(basename \$(readlink -f /dev/block/by-name/userdata 2>/dev/null)); echo \"\$UD\"; cat \"/sys/class/block/\$UD/start\" 2>/dev/null || echo 0; cat \"/sys/class/block/\$UD/size\" 2>/dev/null || echo 0",
            "df -k /data 2>/dev/null | tail -n 1 | tr -s ' ' | cut -d' ' -f3",
            "ls -1 /sdcard/Download/*.zip 2>/dev/null || true"
        ).exec()
        val lines = res.out
        val hasLinux = lines.getOrNull(0) == "LINUX_OK"
        val linuxBytes = lines.getOrNull(1)?.trim()?.toLongOrNull() ?: 0L
        val hasEsp = lines.getOrNull(2) == "ESP_OK"
        val espBytes = lines.getOrNull(3)?.trim()?.toLongOrNull() ?: 0L
        val hasBackup = lines.getOrNull(4) == "BAK_OK"
        val sdaSectors = lines.getOrNull(5)?.trim()?.toLongOrNull() ?: 0L
        val udDevName = lines.getOrNull(6)?.trim().orEmpty()
        val udNum = udDevName.removePrefix("sda").toIntOrNull() ?: 34
        val udStartSectors = lines.getOrNull(7)?.trim()?.toLongOrNull() ?: 0L
        val udSizeSectors = lines.getOrNull(8)?.trim()?.toLongOrNull() ?: 0L
        val dataUsedKb = lines.getOrNull(9)?.trim()?.toLongOrNull() ?: 0L
        val zips = lines.drop(10).map { it.trim() }.filter { it.endsWith(".zip") }

        return PipaDualBootStatus(
            hasLinuxPartition = hasLinux,
            linuxSizeGiB = formatGiB(linuxBytes),
            linuxBytes = linuxBytes,
            hasEspPartition = hasEsp,
            espBytes = espBytes,
            totalSdaBytes = sdaSectors * 512L,
            userdataPartNum = udNum,
            userdataStartBytes = udStartSectors * 512L,
            userdataBytes = udSizeSectors * 512L,
            dataUsedBytes = dataUsedKb * 1024L,
            discoveredZips = zips,
            backupPath = BACKUP_DIR,
            hasBackup = hasBackup,
            activeSlotSuffix = active,
            inactiveSlotSuffix = inactive,
            activeSlotLabel = slotLabel(active),
            inactiveSlotLabel = slotLabel(inactive)
        )
    }

    fun buildRepartitionPlan(
        status: PipaDualBootStatus,
        fedoraGiB: Int,
        includeEsp: Boolean
    ): RepartitionPlan {
        val totalBytes = status.totalSdaBytes
        val udStart = status.userdataStartBytes
        val pNum = status.userdataPartNum
        if (totalBytes <= 0L || udStart <= 0L || udStart >= totalBytes) {
            return RepartitionPlan(
                valid = false,
                summary = "Unable to read /dev/block/sda geometry.",
                script = "# Partition geometry unavailable; run: parted /dev/block/sda print",
                userdataPartNum = pNum,
                androidGiB = 0.0,
                fedoraGiB = fedoraGiB.toDouble(),
                espMiB = if (includeEsp) 128 else 0
            )
        }
        val espBytes = if (includeEsp) 134_217_728L else 0L
        val fedoraBytes = fedoraGiB.toLong() * 1024L * 1024L * 1024L
        val availableRegion = totalBytes - udStart - espBytes
        if (fedoraBytes + (20L * 1024L * 1024L * 1024L) > availableRegion) {
            return RepartitionPlan(
                valid = false,
                summary = "Requested $fedoraGiB GiB leaves less than 20 GiB for Android userdata.",
                script = "# Choose a smaller Ubuntu size.",
                userdataPartNum = pNum,
                androidGiB = 0.0,
                fedoraGiB = fedoraGiB.toDouble(),
                espMiB = if (includeEsp) 128 else 0
            )
        }

        // Preserve userdata's exact byte start offset so partition 33 (rescue) is never overlapped,
        // and align new split boundaries strictly to 1 MiB (1,048,576 B) for 4096B UFS sectors.
        val mib = 1_048_576L
        val udStartB = udStart
        val totalEndB = ((totalBytes - (4L * mib)) / mib) * mib
        val fedoraB = (fedoraBytes / mib) * mib
        val espB = if (includeEsp) 128L * mib else 0L
        val udEndB = ((totalEndB - fedoraB - espB) / mib) * mib
        val espEndB = udEndB + espB
        val androidGiB = (udEndB - udStartB).toDouble() / ONE_GIB

        val espPartNum = pNum + 1
        val linuxPartNum = if (includeEsp) pNum + 2 else pNum + 1

        val sb = StringBuilder()
        sb.appendLine("#!/sbin/sh")
        sb.appendLine("# Run ONLY inside TWRP/OrangeFox recovery (NOT booted Android)!")
        sb.appendLine("# WARNING: Recreating userdata WIPES Android /data. Copy /sdcard/Download/PipaDualBoot/ to PC FIRST!")
        sb.appendLine("set -e")
        sb.appendLine("if grep -q '/dev/block/sda$pNum ' /proc/mounts 2>/dev/null; then umount -f /data 2>/dev/null || true; fi")
        sb.appendLine("parted /dev/block/sda unit B print")
        sb.appendLine("parted -s /dev/block/sda rm $pNum")
        sb.appendLine("parted -s /dev/block/sda mkpart userdata ext4 ${udStartB}B ${udEndB - 1L}B")
        if (includeEsp) {
            sb.appendLine("parted -s /dev/block/sda mkpart esp fat32 ${udEndB}B ${espEndB - 1L}B")
            sb.appendLine("parted -s /dev/block/sda set $espPartNum esp on")
            sb.appendLine("parted -s /dev/block/sda mkpart linux ext4 ${espEndB}B ${totalEndB - 1L}B")
            sb.appendLine("parted -s /dev/block/sda name $espPartNum esp")
        } else {
            sb.appendLine("parted -s /dev/block/sda mkpart linux ext4 ${udEndB}B ${totalEndB - 1L}B")
        }
        sb.appendLine("parted -s /dev/block/sda name $pNum userdata")
        sb.appendLine("parted -s /dev/block/sda name $linuxPartNum linux")
        sb.appendLine("parted /dev/block/sda unit GB print")

        val summary = buildString {
            append("Partition $pNum (userdata): ${String.format("%.1f", androidGiB)} GiB")
            if (includeEsp) append(" + esp: 128 MiB")
            append(" + linux: $fedoraGiB.0 GiB")
        }

        return RepartitionPlan(
            valid = true,
            summary = summary,
            script = sb.toString().trimEnd(),
            userdataPartNum = pNum,
            androidGiB = androidGiB,
            fedoraGiB = fedoraGiB.toDouble(),
            espMiB = if (includeEsp) 128 else 0
        )
    }

    fun exportRepartitionScript(script: String): Pair<Boolean, String> {
        val outPath = "$BACKUP_DIR/repartition_twrp.sh"
        val res = Shell.cmd(
            "mkdir -p $BACKUP_DIR",
            "cat <<'PIPA_EOF' > $outPath\n$script\nPIPA_EOF",
            "chmod +x $outPath"
        ).exec()
        return if (res.isSuccess) {
            true to "Exported script to $outPath"
        } else {
            false to (res.err.joinToString("\n").ifBlank { res.out.joinToString("\n") })
        }
    }

    fun validateProvisionConfig(config: PipaProvisionConfig): String? {
        val user = config.username.trim()
        if (!Regex("^[a-z_][a-z0-9_-]{0,31}$").matches(user)) {
            return "Username must start with a-z/_ and contain only lowercase letters, digits, '-' or '_'."
        }
        val host = config.hostname.trim()
        if (host.isNotEmpty() && !Regex("^[a-zA-Z0-9][a-zA-Z0-9.-]{0,62}$").matches(host)) {
            return "Hostname may contain only letters, digits, '.' and '-'."
        }
        return null
    }

    fun writeFirstBootConfig(config: PipaProvisionConfig): Pair<Boolean, String> {
        validateProvisionConfig(config)?.let { return false to it }
        if (!probe().hasLinuxPartition) {
            return false to "Linux partition (/dev/block/by-name/linux) not found."
        }
        val envContent = buildString {
            appendLine("PIPA_USERNAME=${shQuote(config.username.trim())}")
            appendLine("PIPA_PASSWORD=${shQuote(config.password)}")
            appendLine("PIPA_ROOT_PASSWORD=${shQuote(config.rootPassword)}")
            appendLine("PIPA_HOSTNAME=${shQuote(config.hostname.trim())}")
            appendLine("PIPA_AUTOLOGIN=${if (config.autoLogin) "'1'" else "'0'"}")
            appendLine("PIPA_TIMEZONE=${shQuote(config.timezone.trim())}")
            appendLine("PIPA_WIFI_SSID=${shQuote(config.wifiSsid.trim())}")
            appendLine("PIPA_WIFI_PASS=${shQuote(config.wifiPassword)}")
        }
        val res = Shell.cmd(
            "mkdir -p $LINUX_MNT",
            "umount $LINUX_MNT 2>/dev/null || true",
            "if ! mount -t ext4 -o rw /dev/block/by-name/linux $LINUX_MNT 2>&1; then " +
                "echo 'MOUNT_FAIL: Android kernel cannot mount this ext4 partition (rebuild Ubuntu with ^orphan_file or boot Ubuntu with defaults).'; exit 2; fi",
            "mkdir -p $LINUX_MNT/etc",
            "cat <<'PIPA_ENV_EOF' > $LINUX_MNT/etc/pipa-firstboot.env\n$envContent\nPIPA_ENV_EOF",
            "chmod 600 $LINUX_MNT/etc/pipa-firstboot.env",
            "sync",
            "umount $LINUX_MNT || umount -l $LINUX_MNT"
        ).exec()
        val combined = (res.out + res.err).joinToString("\n").trim()
        return if (res.isSuccess) {
            true to "Saved first-boot account/device setup to /etc/pipa-firstboot.env on linux partition."
        } else {
            Shell.cmd("umount -l $LINUX_MNT 2>/dev/null || true").exec()
            false to combined.ifBlank { "Failed to write first-boot config." }
        }
    }

    fun flashFedoraFromZip(
        context: Context,
        zipPath: String?,
        zipUri: Uri?,
        clearDtboB: Boolean,
        config: PipaProvisionConfig,
        applyFirstBoot: Boolean,
        onProgress: (FlashProgress) -> Unit
    ): Pair<Boolean, String> {
        val status = probe()
        val targetSuffix = status.inactiveSlotSuffix
        if (!status.hasLinuxPartition || status.linuxBytes <= 0L) {
            return false to "Linux partition (/dev/block/by-name/linux) is missing."
        }
        if (applyFirstBoot) {
            validateProvisionConfig(config)?.let { return false to it }
        }

        if (zipUri != null) {
            val res = flashFromUri(context, zipUri, status.linuxBytes, targetSuffix, onProgress)
            if (!res.first) return res
        } else if (!zipPath.isNullOrBlank()) {
            val res = flashFromRootPath(zipPath, status.linuxBytes, targetSuffix, onProgress)
            if (!res.first) return res
        } else {
            return false to "Select a pipa-ubuntu-*.zip or pipa-fedora-*.zip file first."
        }

        if (clearDtboB) {
            onProgress(FlashProgress("Clearing dtbo${targetSuffix} (prevents stock DTBO conflict)...", 0.92f))
            val dtboRes = Shell.cmd(
                "SZ=\$(blockdev --getsize64 /dev/block/by-name/dtbo${targetSuffix} 2>/dev/null || echo 33554432)",
                "CNT=\$((SZ / 4096))",
                "dd if=/dev/zero of=/dev/block/by-name/dtbo${targetSuffix} bs=4096 count=\"\$CNT\" conv=fsync 2>&1"
            ).exec()
            if (!dtboRes.isSuccess) {
                return false to "boot${targetSuffix}/linux flashed, but dtbo${targetSuffix} erase failed: ${(dtboRes.err + dtboRes.out).joinToString(" ")}"
            }
        }

        if (applyFirstBoot) {
            onProgress(FlashProgress("Writing Ubuntu ID/password & Wi-Fi config...", 0.96f))
            val cfgRes = writeFirstBootConfig(config)
            if (!cfgRes.first) {
                return false to "Images flashed cleanly, but provisioning config note: ${cfgRes.second}"
            }
        }

        onProgress(FlashProgress("Done! Ready to switch & reboot to Ubuntu.", 1.0f))
        return true to "Flashed boot${targetSuffix} + linux${if (clearDtboB) " + cleared dtbo${targetSuffix}" else ""}${if (applyFirstBoot) " + applied user config" else ""}."
    }

    private fun flashFromRootPath(
        zipPath: String,
        linuxBytes: Long,
        targetSuffix: String,
        onProgress: (FlashProgress) -> Unit
    ): Pair<Boolean, String> {
        val qPath = shQuote(zipPath)
        onProgress(FlashProgress("Checking zip contents...", 0.05f, zipPath))
        val listRes = Shell.cmd("unzip -l $qPath 2>&1").exec()
        if (!listRes.isSuccess) {
            return false to "Cannot inspect zip: ${(listRes.err + listRes.out).joinToString(" ")}"
        }
        var bootEntry: String? = null
        var rootEntry: String? = null
        var rootEntrySize = 0L
        for (line in listRes.out) {
            val parts = line.trim().split(Regex("\\s+"))
            if (parts.size >= 4 && parts[0].toLongOrNull() != null) {
                val sz = parts[0].toLong()
                val name = parts.last()
                if (name == "boot.img" || name.endsWith("/boot.img")) bootEntry = name
                if (name == "root.img" || name.endsWith("/root.img")) {
                    rootEntry = name
                    rootEntrySize = sz
                }
            }
        }
        if (bootEntry == null || rootEntry == null) {
            return false to "Zip must contain both boot.img and root.img."
        }
        if (rootEntrySize > linuxBytes) {
            return false to "root.img (${formatGiB(rootEntrySize)}) exceeds linux partition (${formatGiB(linuxBytes)})."
        }

        onProgress(FlashProgress("Flashing boot.img to boot${targetSuffix}...", 0.12f))
        val bootRes = Shell.cmd(
            "unzip -p $qPath ${shQuote(bootEntry)} | dd of=/dev/block/by-name/boot${targetSuffix} bs=4096 conv=fsync 2>&1"
        ).exec()
        if (!bootRes.isSuccess) {
            return false to "Failed flashing boot${targetSuffix}: ${(bootRes.err + bootRes.out).joinToString(" ")}"
        }

        onProgress(FlashProgress("Writing root.img (${formatGiB(rootEntrySize)}) to linux...", 0.20f, "Do not reboot"))
        val rootRes = Shell.cmd(
            "unzip -p $qPath ${shQuote(rootEntry)} | dd of=/dev/block/by-name/linux bs=4194304 conv=fsync 2>&1"
        ).exec()
        if (!rootRes.isSuccess) {
            return false to "Failed flashing linux: ${(rootRes.err + rootRes.out).joinToString(" ")}"
        }
        return true to "OK"
    }

    private fun flashFromUri(
        context: Context,
        uri: Uri,
        linuxBytes: Long,
        targetSuffix: String,
        onProgress: (FlashProgress) -> Unit
    ): Pair<Boolean, String> {
        val resolver = context.contentResolver
        var flashedBoot = false
        var flashedRoot = false

        onProgress(FlashProgress("Scanning zip entries...", 0.05f))
        val rawIn = resolver.openInputStream(uri) ?: return false to "Cannot open selected zip URI."
        ZipInputStream(BufferedInputStream(rawIn, 65536)).use { zis ->
            var entry = zis.nextEntry
            while (entry != null) {
                val baseName = entry.name.substringAfterLast('/')
                if (!entry.isDirectory && baseName == "boot.img") {
                    onProgress(FlashProgress("Flashing boot.img to boot${targetSuffix}...", 0.12f))
                    val bootTmp = File(context.cacheDir, "pipa_boot_tmp.img")
                    bootTmp.outputStream().use { out -> zis.copyTo(out, 65536) }
                    val res = Shell.cmd(
                        "dd if=${shQuote(bootTmp.absolutePath)} of=/dev/block/by-name/boot${targetSuffix} bs=4096 conv=fsync 2>&1"
                    ).exec()
                    bootTmp.delete()
                    if (!res.isSuccess) {
                        return false to "Failed flashing boot${targetSuffix}: ${(res.err + res.out).joinToString(" ")}"
                    }
                    flashedBoot = true
                } else if (!entry.isDirectory && baseName == "root.img") {
                    val total = entry.size
                    if (total > 0 && total > linuxBytes) {
                        return false to "root.img (${formatGiB(total)}) exceeds linux partition (${formatGiB(linuxBytes)})."
                    }
                    val proc = ProcessBuilder("su", "-c", "dd of=/dev/block/by-name/linux bs=1048576 conv=fsync")
                        .redirectErrorStream(true)
                        .start()
                    val buf = ByteArray(1048576)
                    var written = 0L
                    proc.outputStream.use { pOut ->
                        while (true) {
                            val n = zis.read(buf)
                            if (n <= 0) break
                            if (written + n > linuxBytes) {
                                proc.destroy()
                                return false to "root.img exceeds linux partition capacity (${formatGiB(linuxBytes)})."
                            }
                            pOut.write(buf, 0, n)
                            written += n
                            val pct = if (total > 0) 0.15f + (written.toFloat() / total.toFloat()) * 0.75f else null
                            val detail = "${written / (1024 * 1024)} MiB" +
                                if (total > 0) " / ${total / (1024 * 1024)} MiB" else ""
                            onProgress(FlashProgress("Writing root.img to linux...", pct, detail))
                        }
                    }
                    val ddOut = proc.inputStream.bufferedReader().readText()
                    val exit = proc.waitFor()
                    if (exit != 0) {
                        return false to "dd failed (exit $exit): $ddOut"
                    }
                    flashedRoot = true
                }
                zis.closeEntry()
                entry = zis.nextEntry
            }
        }
        if (!flashedBoot || !flashedRoot) {
            return false to "Selected zip is missing boot.img ($flashedBoot) or root.img ($flashedRoot)."
        }
        return true to "OK"
    }

    fun backupBootAndDtbo(): Pair<Boolean, String> {
        val active = activeSlotSuffix()
        val res = Shell.cmd(
            "mkdir -p $BACKUP_DIR",
            "dd if=/dev/block/by-name/boot${active} of=$BACKUP_DIR/boot${active}.img bs=4096 2>&1",
            "dd if=/dev/block/by-name/dtbo${active} of=$BACKUP_DIR/dtbo${active}.img bs=4096 2>&1"
        ).exec()
        return if (res.isSuccess) {
            true to "Saved boot${active}.img & dtbo${active}.img to $BACKUP_DIR"
        } else {
            false to (res.err.joinToString("\n").ifBlank { res.out.joinToString("\n") })
        }
    }

    fun rebootSystem() {
        Shell.cmd("/system/bin/svc power reboot || /system/bin/reboot").submit()
    }
}
