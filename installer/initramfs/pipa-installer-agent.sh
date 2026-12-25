#!/bin/busybox sh
#
# pipa-installer-agent.sh — RAM-only Zero-TWRP installer init for Xiaomi Pad 6 (pipa)
# Runs as /init inside pipa-installer-boot.img and speaks a deterministic
# protocol over USB serial gadget (/dev/ttyGS0) while displaying live status on /dev/tty0.
#

export PATH="/bin:/sbin:/usr/bin:/usr/sbin"

mount -t proc proc /proc 2>/dev/null || true
mount -t sysfs sysfs /sys 2>/dev/null || true
mount -t devtmpfs devtmpfs /dev 2>/dev/null || true
mkdir -p /tmp /run /mnt/linux
mount -t tmpfs tmpfs /tmp 2>/dev/null || true
mount -t tmpfs tmpfs /run 2>/dev/null || true

TTY_FB="/dev/tty0"
TTY_USB="/dev/ttyGS0"

# Silence noisy kernel logs on screen so status text stays readable
echo 1 > /proc/sys/kernel/printk 2>/dev/null || true

screen() {
    if [ -c "$TTY_FB" ]; then
        printf '%s\n' "$*" > "$TTY_FB" 2>/dev/null || true
    fi
}

usb_send() {
    printf '%s\n' "$*" > "$TTY_USB"
}

screen ""
screen "========================================================"
screen "  PIPA DUAL-BOOT INSTALLER (RAM-ONLY / ZERO-TWRP)"
screen "  Xiaomi Pad 6 (sm8250-xiaomi-pipa) — Ubuntu 26.04"
screen "========================================================"
screen "Waiting for UFS storage (/dev/sda) and USB serial..."

# Wait up to 15s for UFS /dev/sda
i=0
while [ ! -b /dev/sda ] && [ "$i" -lt 150 ]; do
    usleep 100000 2>/dev/null || sleep 1
    i=$((i + 1))
done

# Wait up to 20s for USB serial gadget /dev/ttyGS0
i=0
while [ ! -c "$TTY_USB" ] && [ "$i" -lt 200 ]; do
    usleep 100000 2>/dev/null || sleep 1
    i=$((i + 1))
done

if [ ! -b /dev/sda ]; then
    screen "[ERROR] /dev/sda not found!"
else
    screen "[OK] UFS disk /dev/sda ready."
fi

if [ ! -c "$TTY_USB" ]; then
    screen "[ERROR] /dev/ttyGS0 not found! Is USB connected to PC?"
    while true; do sleep 5; done
fi

pipa_io raw "$TTY_USB"
# Keep /dev/ttyGS0 open on FD 3 across commands so kernel u_serial never discards
# incoming PC bytes between command responses.
exec 3<>"$TTY_USB"
screen "[OK] USB serial /dev/ttyGS0 ready. Waiting for PC wizard..."

# Dynamically resolve any partition across all UFS LUNs (sda..sdf) via sysfs uevent
find_part_dev() {
    target="$1"
    for uev in /sys/class/block/sd*/uevent; do
        [ -f "$uev" ] || continue
        pname=""
        dname=""
        while IFS='=' read -r k v; do
            case "$k" in
                PARTNAME) pname="$v" ;;
                DEVNAME) dname="$v" ;;
            esac
        done < "$uev"
        if [ "$pname" = "$target" ] && [ -n "$dname" ]; then
            printf '/dev/%s\n' "$dname"
            return 0
        fi
    done
    return 1
}

# Re-read partition table on /dev/sda safely
reread_sda() {
    blockdev --rereadpt /dev/sda 2>/dev/null || partprobe /dev/sda 2>/dev/null || true
    usleep 300000 2>/dev/null || sleep 1
}

handle_probe() {
    screen "[CMD] PROBE (read-only partition inspection)"
    disk_bytes="$(blockdev --getsize64 /dev/sda 2>/dev/null || echo 0)"
    sector_bytes="$(cat /sys/block/sda/queue/logical_block_size 2>/dev/null || echo 4096)"
    total_sectors=$((disk_bytes / sector_bytes))

    boot_a="$(find_part_dev boot_a || true)"
    dtbo_a="$(find_part_dev dtbo_a || true)"
    boot_b="$(find_part_dev boot_b || true)"
    dtbo_b="$(find_part_dev dtbo_b || true)"
    ud_dev="$(find_part_dev userdata || true)"
    lx_dev="$(find_part_dev linux || true)"
    esp_dev="$(find_part_dev esp || true)"

    dtbo_state() {
        d="$1"
        if [ -z "$d" ] || [ ! -b "$d" ]; then
            echo "unknown"
            return
        fi
        if [ "$(dd if="$d" bs=64 count=1 2>/dev/null | tr -d '\0' | wc -c)" -gt 0 ]; then
            echo "stock"
        else
            echo "empty"
        fi
    }

    dtbo_a_state="$(dtbo_state "$dtbo_a")"
    dtbo_b_state="$(dtbo_state "$dtbo_b")"

    if sgdisk -v /dev/sda >/dev/null 2>&1; then
        sg_ok="OK"
    else
        sg_ok="WARN"
    fi

    {
        echo "BEGIN"
        echo "VERSION=1"
        echo "DISK=/dev/sda"
        echo "DISK_BYTES=${disk_bytes}"
        echo "SECTOR_BYTES=${sector_bytes}"
        echo "TOTAL_SECTORS=${total_sectors}"
        echo "SGDISK_VERIFY=${sg_ok}"
        echo "BOOT_A_DEV=${boot_a}"
        echo "DTBO_A_DEV=${dtbo_a}"
        echo "BOOT_B_DEV=${boot_b}"
        echo "DTBO_B_DEV=${dtbo_b}"
        echo "USERDATA_DEV=${ud_dev}"
        echo "LINUX_DEV=${lx_dev}"
        echo "ESP_DEV=${esp_dev}"
        echo "DTBO_A_STATE=${dtbo_a_state}"
        echo "DTBO_B_STATE=${dtbo_b_state}"

        for pdir in /sys/class/block/sda[0-9]*; do
            [ -d "$pdir" ] || continue
            pnum=""
            pname=""
            dname=""
            while IFS='=' read -r k v; do
                case "$k" in
                    PARTN) pnum="$v" ;;
                    PARTNAME) pname="$v" ;;
                    DEVNAME) dname="$v" ;;
                esac
            done < "$pdir/uevent"
            pstart="$(cat "$pdir/start" 2>/dev/null || echo 0)"
            psize="$(cat "$pdir/size" 2>/dev/null || echo 0)"
            echo "PART=${pnum}:${pname}:${pstart}:${psize}:/dev/${dname}"
        done
        echo "END"
    } > "$TTY_USB"
}

handle_backup() {
    what="$1"
    src=""
    tmpfile=""
    case "$what" in
        gpt_sda)
            tmpfile="/tmp/gpt_sda.bin"
            rm -f "$tmpfile"
            if ! sgdisk --backup="$tmpfile" /dev/sda >/dev/null 2>&1; then
                usb_send "ERR sgdisk backup failed"
                return
            fi
            src="$tmpfile"
            ;;
        boot_a)
            src="$(find_part_dev boot_a || true)"
            ;;
        dtbo_a)
            src="$(find_part_dev dtbo_a || true)"
            ;;
        boot_b)
            src="$(find_part_dev boot_b || true)"
            ;;
        dtbo_b)
            src="$(find_part_dev dtbo_b || true)"
            ;;
        *)
            usb_send "ERR unknown backup target: $what"
            return
            ;;
    esac

    if [ -z "$src" ] || [ ! -e "$src" ]; then
        usb_send "ERR source device not found for $what"
        return
    fi

    screen "[CMD] BACKUP ${what} (${src})..."
    if [ -b "$src" ]; then
        raw_bytes="$(blockdev --getsize64 "$src")"
    else
        raw_bytes="$(stat -c%s "$src")"
    fi
    raw_sha="$(sha256sum "$src" | awk '{print $1}')"

    if gzip -1 -c "$src" | pipa_io stream "$TTY_USB" "STREAM_BEGIN ${what} ${raw_bytes} ${raw_sha} gzip"; then
        screen "[OK] BACKUP ${what} complete (${raw_bytes} bytes)"
    else
        screen "[ERR] BACKUP ${what} stream failed"
    fi
    [ -n "$tmpfile" ] && rm -f "$tmpfile"
}

handle_repart() {
    fedora_gib="$1"
    include_esp="$2"
    token="$3"

    if [ "$token" != "PIPA_WIPE_USERDATA" ]; then
        usb_send "ERR missing confirmation token PIPA_WIPE_USERDATA"
        return
    fi

    # Numeric sanity checks
    case "$fedora_gib" in
        ''|*[!0-9]*) usb_send "ERR invalid fedora_gib: $fedora_gib"; return ;;
    esac
    if [ "$fedora_gib" -lt 24 ]; then
        usb_send "ERR fedora_gib must be at least 24"
        return
    fi
    if [ "$include_esp" != "0" ] && [ "$include_esp" != "1" ]; then
        usb_send "ERR include_esp must be 0 or 1"
        return
    fi

    # Abort if anything on /dev/sda is mounted
    if grep -q '^/dev/sda' /proc/mounts 2>/dev/null; then
        usb_send "ERR /dev/sda partition is currently mounted"
        return
    fi

    # Abort if linux already exists
    if find_part_dev linux >/dev/null 2>&1; then
        usb_send "ERR linux partition already exists; refusing to repartition"
        return
    fi

    # Locate userdata and verify it is the LAST partition on /dev/sda
    ud_num=""
    ud_start_512=""
    max_num=0
    max_start=0
    for pdir in /sys/class/block/sda[0-9]*; do
        [ -d "$pdir" ] || continue
        pnum=""
        pname=""
        while IFS='=' read -r k v; do
            case "$k" in
                PARTN) pnum="$v" ;;
                PARTNAME) pname="$v" ;;
            esac
        done < "$pdir/uevent"
        pstart="$(cat "$pdir/start" 2>/dev/null || echo 0)"
        if [ "$pnum" -gt "$max_num" ]; then max_num="$pnum"; fi
        if [ "$pstart" -gt "$max_start" ]; then max_start="$pstart"; fi
        if [ "$pname" = "userdata" ]; then
            ud_num="$pnum"
            ud_start_512="$pstart"
        fi
    done

    if [ -z "$ud_num" ]; then
        usb_send "ERR userdata partition not found on /dev/sda"
        return
    fi
    if [ "$ud_num" -ne "$max_num" ] || [ "$ud_start_512" -ne "$max_start" ]; then
        usb_send "ERR userdata (part $ud_num) is not the last partition on /dev/sda"
        return
    fi

    disk_bytes="$(blockdev --getsize64 /dev/sda)"
    sector_bytes="$(cat /sys/block/sda/queue/logical_block_size 2>/dev/null || echo 4096)"
    mult=$((sector_bytes / 512))
    if [ "$((ud_start_512 % mult))" -ne 0 ]; then
        usb_send "ERR userdata start sector ($ud_start_512) not aligned to logical sector ($sector_bytes)"
        return
    fi

    ud_start_lba=$((ud_start_512 / mult))
    total_lba=$((disk_bytes / sector_bytes))
    align_lba=$((1048576 / sector_bytes))   # 1 MiB in logical sectors (256 on 4K UFS)
    tail_lba=$((4 * align_lba))             # 4 MiB tail safety margin for backup GPT
    last_usable_lba=$(((total_lba - tail_lba) / align_lba * align_lba - 1))

    fedora_lba=$((fedora_gib * 1024 * align_lba))
    esp_lba=0
    if [ "$include_esp" = "1" ]; then
        esp_lba=$((128 * align_lba))
    fi
    min_android_lba=$((24 * 1024 * align_lba))

    linux_start_lba=$((((last_usable_lba + 1 - fedora_lba) / align_lba) * align_lba))
    if [ "$include_esp" = "1" ]; then
        esp_start_lba=$((linux_start_lba - esp_lba))
        ud_end_lba=$((esp_start_lba - 1))
    else
        esp_start_lba=0
        ud_end_lba=$((linux_start_lba - 1))
    fi

    if [ "$((ud_end_lba - ud_start_lba + 1))" -lt "$min_android_lba" ]; then
        usb_send "ERR requested fedora_gib ($fedora_gib GiB) leaves less than 24 GiB for Android"
        return
    fi

    # Capture original userdata type GUID so HyperOS recognizes it identically
    ud_type_guid="$(sgdisk -i "$ud_num" /dev/sda 2>/dev/null | awk '/Partition GUID code:/ {print $4}')"
    [ -z "$ud_type_guid" ] && ud_type_guid="1B81E7E6-F50D-419B-A739-2AEEF8DA3335"

    screen "[CMD] REPART /dev/sda: Android + Fedora ${fedora_gib} GiB (ESP=${include_esp})"
    screen "      userdata #${ud_num}: LBA ${ud_start_lba}..${ud_end_lba}"
    if [ "$include_esp" = "1" ]; then
        esp_num=$((ud_num + 1))
        lx_num=$((ud_num + 2))
        screen "      esp      #${esp_num}: LBA ${esp_start_lba}..$((linux_start_lba - 1))"
        screen "      linux    #${lx_num}: LBA ${linux_start_lba}..${last_usable_lba}"
        if ! sgdisk \
            -d "$ud_num" \
            -n "${ud_num}:${ud_start_lba}:${ud_end_lba}" -c "${ud_num}:userdata" -t "${ud_num}:${ud_type_guid}" \
            -n "${esp_num}:${esp_start_lba}:$((linux_start_lba - 1))" -c "${esp_num}:esp" -t "${esp_num}:EF00" \
            -n "${lx_num}:${linux_start_lba}:${last_usable_lba}" -c "${lx_num}:linux" -t "${lx_num}:8300" \
            /dev/sda >/tmp/sgdisk.log 2>&1; then
            usb_send "ERR sgdisk failed: $(tr '\n' ' ' < /tmp/sgdisk.log)"
            return
        fi
    else
        lx_num=$((ud_num + 1))
        screen "      linux    #${lx_num}: LBA ${linux_start_lba}..${last_usable_lba}"
        if ! sgdisk \
            -d "$ud_num" \
            -n "${ud_num}:${ud_start_lba}:${ud_end_lba}" -c "${ud_num}:userdata" -t "${ud_num}:${ud_type_guid}" \
            -n "${lx_num}:${linux_start_lba}:${last_usable_lba}" -c "${lx_num}:linux" -t "${lx_num}:8300" \
            /dev/sda >/tmp/sgdisk.log 2>&1; then
            usb_send "ERR sgdisk failed: $(tr '\n' ' ' < /tmp/sgdisk.log)"
            return
        fi
    fi

    if ! sgdisk -v /dev/sda >/tmp/sgverify.log 2>&1; then
        usb_send "ERR sgdisk verify failed: $(tr '\n' ' ' < /tmp/sgverify.log)"
        return
    fi

    sync
    reread_sda

    if [ "$include_esp" = "1" ]; then
        esp_dev="$(find_part_dev esp || true)"
        if [ -n "$esp_dev" ] && [ -b "$esp_dev" ]; then
            mkfs.vfat -F 32 -n PIPAESP "$esp_dev" >/dev/null 2>&1 || true
        fi
    fi

    screen "[OK] REPART completed cleanly!"
    usb_send "OK REPART_DONE ud=${ud_num}:${ud_start_lba}-${ud_end_lba} linux=${lx_num}:${linux_start_lba}-${last_usable_lba}"
}

handle_reclaim() {
    token="$1"

    if [ "$token" != "PIPA_RESTORE_STOCK" ]; then
        usb_send "ERR missing confirmation token PIPA_RESTORE_STOCK"
        return
    fi

    # Abort if anything on /dev/sda is mounted
    if grep -q '^/dev/sda' /proc/mounts 2>/dev/null; then
        usb_send "ERR /dev/sda partition is currently mounted"
        return
    fi

    # Locate userdata and optional esp/linux partitions on /dev/sda
    ud_num=""
    ud_start_512=""
    esp_num=""
    lx_num=""
    for pdir in /sys/class/block/sda[0-9]*; do
        [ -d "$pdir" ] || continue
        pnum=""
        pname=""
        while IFS='=' read -r k v; do
            case "$k" in
                PARTN) pnum="$v" ;;
                PARTNAME) pname="$v" ;;
            esac
        done < "$pdir/uevent"
        pstart="$(cat "$pdir/start" 2>/dev/null || echo 0)"
        case "$pname" in
            userdata)
                ud_num="$pnum"
                ud_start_512="$pstart"
                ;;
            esp)
                esp_num="$pnum"
                ;;
            linux)
                lx_num="$pnum"
                ;;
        esac
    done

    if [ -z "$ud_num" ]; then
        usb_send "ERR userdata partition not found on /dev/sda"
        return
    fi

    # Safety invariant: every partition following userdata must strictly be esp or linux
    for pdir in /sys/class/block/sda[0-9]*; do
        [ -d "$pdir" ] || continue
        pnum=""
        pname=""
        while IFS='=' read -r k v; do
            case "$k" in
                PARTN) pnum="$v" ;;
                PARTNAME) pname="$v" ;;
            esac
        done < "$pdir/uevent"
        pstart="$(cat "$pdir/start" 2>/dev/null || echo 0)"
        if [ "$pnum" -gt "$ud_num" ] || [ "$pstart" -gt "$ud_start_512" ]; then
            if [ "$pname" != "esp" ] && [ "$pname" != "linux" ]; then
                usb_send "ERR unexpected partition after userdata: ${pname:-unknown} (part $pnum)"
                return
            fi
        fi
    done

    disk_bytes="$(blockdev --getsize64 /dev/sda)"
    sector_bytes="$(cat /sys/block/sda/queue/logical_block_size 2>/dev/null || echo 4096)"
    mult=$((sector_bytes / 512))
    if [ "$((ud_start_512 % mult))" -ne 0 ]; then
        usb_send "ERR userdata start sector ($ud_start_512) not aligned to logical sector ($sector_bytes)"
        return
    fi

    ud_start_lba=$((ud_start_512 / mult))
    total_lba=$((disk_bytes / sector_bytes))
    align_lba=$((1048576 / sector_bytes))   # 1 MiB in logical sectors (256 on 4K UFS)
    tail_lba=$((4 * align_lba))             # 4 MiB tail safety margin for backup GPT
    last_usable_lba=$(((total_lba - tail_lba) / align_lba * align_lba - 1))

    # Preserve original userdata type GUID
    ud_type_guid="$(sgdisk -i "$ud_num" /dev/sda 2>/dev/null | awk '/Partition GUID code:/ {print $4}')"
    [ -z "$ud_type_guid" ] && ud_type_guid="1B81E7E6-F50D-419B-A739-2AEEF8DA3335"

    screen "[CMD] RECLAIM /dev/sda: restoring userdata #${ud_num} (${ud_start_lba}..${last_usable_lba})"

    set --
    [ -n "$lx_num" ] && set -- "$@" -d "$lx_num"
    [ -n "$esp_num" ] && set -- "$@" -d "$esp_num"
    set -- "$@" -d "$ud_num" \
        -n "${ud_num}:${ud_start_lba}:${last_usable_lba}" \
        -c "${ud_num}:userdata" \
        -t "${ud_num}:${ud_type_guid}" \
        /dev/sda

    if ! sgdisk "$@" >/tmp/sgdisk.log 2>&1; then
        usb_send "ERR sgdisk failed: $(tr '\n' ' ' < /tmp/sgdisk.log)"
        return
    fi

    if ! sgdisk -v /dev/sda >/tmp/sgverify.log 2>&1; then
        usb_send "ERR sgdisk verify failed: $(tr '\n' ' ' < /tmp/sgverify.log)"
        return
    fi

    sync
    reread_sda

    screen "[OK] RECLAIM completed cleanly!"
    usb_send "OK RECLAIM_DONE ud=${ud_num}:${ud_start_lba}-${last_usable_lba}"
}

handle_provision() {
    b64_payload="$1"
    if [ -z "$b64_payload" ]; then
        usb_send "ERR empty provision payload"
        return
    fi

    reread_sda
    lx_dev="$(find_part_dev linux || true)"
    if [ -z "$lx_dev" ] || [ ! -b "$lx_dev" ]; then
        usb_send "ERR linux partition not found"
        return
    fi

    screen "[CMD] PROVISION /etc/pipa-firstboot.env on ${lx_dev}..."
    mkdir -p /mnt/linux
    if ! mount -t ext4 "$lx_dev" /mnt/linux 2>/tmp/mnt.err; then
        usb_send "ERR mount ${lx_dev} failed: $(tr '\n' ' ' < /tmp/mnt.err)"
        return
    fi

    mkdir -p /mnt/linux/etc
    if ! printf '%s' "$b64_payload" | base64 -d > /mnt/linux/etc/pipa-firstboot.env 2>/tmp/b64.err; then
        umount /mnt/linux 2>/dev/null || true
        usb_send "ERR base64 decode failed"
        return
    fi
    chmod 600 /mnt/linux/etc/pipa-firstboot.env
    sync
    umount /mnt/linux

    e2fsck -p "$lx_dev" >/dev/null 2>&1 || true
    sync
    screen "[OK] PROVISION written to /etc/pipa-firstboot.env"
    usb_send "OK PROVISIONED ${lx_dev}"
}

handle_flash_linux() {
    total_bytes="$1"
    case "$total_bytes" in
        ''|*[!0-9]*)
            usb_send "ERR invalid FLASH_LINUX byte count"
            return
            ;;
    esac
    if [ "$total_bytes" -le 0 ]; then
        usb_send "ERR invalid FLASH_LINUX byte count"
        return
    fi

    reread_sda
    lx_dev="$(find_part_dev linux || true)"
    if [ -z "$lx_dev" ] || [ ! -b "$lx_dev" ]; then
        usb_send "ERR linux partition not found"
        return
    fi
    if grep -q "^${lx_dev}[[:space:]]" /proc/mounts 2>/dev/null; then
        usb_send "ERR ${lx_dev} is mounted"
        return
    fi
    part_bytes="$(blockdev --getsize64 "$lx_dev" 2>/dev/null || echo 0)"
    if [ "$part_bytes" -lt "$total_bytes" ]; then
        usb_send "ERR linux partition (${part_bytes} B) smaller than image (${total_bytes} B)"
        return
    fi

    screen "[CMD] FLASH_LINUX ${lx_dev} (${total_bytes} bytes, 64-bit USB stream)..."
    usb_send "READY_FLASH ${total_bytes}"
    pipa_io recv "$TTY_USB" "$lx_dev" "$total_bytes"
    rc=$?
    if [ "$rc" -ne 0 ]; then
        screen "[ERR] FLASH_LINUX transfer failed (rc=${rc})"
        usb_send "ERR FLASH_LINUX failed rc=${rc}"
        return
    fi

    sync
    screen "[CMD] Running e2fsck -fy on ${lx_dev}..."
    e2fsck -fy "$lx_dev" >/tmp/fsck.log 2>&1
    f_rc=$?
    sync
    if [ "$f_rc" -gt 1 ]; then
        usb_send "ERR e2fsck failed (rc=${f_rc})"
        return
    fi
    screen "[OK] FLASH_LINUX verified cleanly on ${lx_dev}."
    usb_send "OK FLASHED ${lx_dev} bytes=${total_bytes}"
}

handle_flash_linux_fast() {
    total_bytes="$1"
    case "$total_bytes" in
        ''|*[!0-9]*)
            usb_send "ERR invalid FLASH_LINUX_FAST byte count"
            return
            ;;
    esac
    if [ "$total_bytes" -le 0 ]; then
        usb_send "ERR invalid FLASH_LINUX_FAST byte count"
        return
    fi

    reread_sda
    lx_dev="$(find_part_dev linux || true)"
    if [ -z "$lx_dev" ] || [ ! -b "$lx_dev" ]; then
        usb_send "ERR linux partition not found"
        return
    fi
    if grep -q "^${lx_dev}[[:space:]]" /proc/mounts 2>/dev/null; then
        usb_send "ERR ${lx_dev} is mounted"
        return
    fi
    part_bytes="$(blockdev --getsize64 "$lx_dev" 2>/dev/null || echo 0)"
    if [ "$part_bytes" -lt "$total_bytes" ]; then
        usb_send "ERR linux partition (${part_bytes} B) smaller than image (${total_bytes} B)"
        return
    fi

    screen "[CMD] FLASH_LINUX_FAST ${lx_dev} (${total_bytes} bytes, compressed/zero-skip DMA)..."
    usb_send "READY_FLASH_FAST ${total_bytes}"
    pipa_io recvfast "$TTY_USB" "$lx_dev" "$total_bytes"
    rc=$?
    if [ "$rc" -ne 0 ]; then
        screen "[ERR] FLASH_LINUX_FAST transfer failed (rc=${rc})"
        usb_send "ERR FLASH_LINUX_FAST failed rc=${rc}"
        return
    fi

    sync
    screen "[CMD] Running e2fsck -fy on ${lx_dev}..."
    e2fsck -fy "$lx_dev" >/tmp/fsck.log 2>&1
    f_rc=$?
    sync
    if [ "$f_rc" -gt 1 ]; then
        usb_send "ERR e2fsck failed (rc=${f_rc})"
        return
    fi
    screen "[OK] FLASH_LINUX_FAST verified cleanly on ${lx_dev}."
    usb_send "OK FLASHED ${lx_dev} bytes=${total_bytes}"
}

handle_reboot() {
    mode="$1"
    [ -z "$mode" ] && mode="bootloader"
    screen "[CMD] REBOOT -> ${mode}"
    usb_send "OK REBOOTING ${mode}"
    usleep 500000 2>/dev/null || sleep 1
    pipa_io reboot "$mode"
    # Fallback
    reboot -f
}

# Main command loop
while true; do
    line="$(pipa_io getline "$TTY_USB" 2>/dev/null)" || {
        usleep 200000 2>/dev/null || sleep 1
        continue
    }
    [ -z "$line" ] && continue

    # Split into up to 4 whitespace-separated tokens
    set -- $line
    cmd="$1"
    arg1="${2:-}"
    arg2="${3:-}"
    arg3="${4:-}"

    case "$cmd" in
        PING|HELLO)
            screen "[CMD] ${cmd}"
            usb_send "OK PONG PIPA-INSTALLER v3 CAPS=FLASH64 FLASHFAST"
            ;;
        PROBE)
            handle_probe
            ;;
        BACKUP)
            handle_backup "$arg1"
            ;;
        REPART)
            handle_repart "$arg1" "$arg2" "$arg3"
            ;;
        RECLAIM)
            handle_reclaim "$arg1"
            ;;
        PROVISION)
            handle_provision "$arg1"
            ;;
        FLASH_LINUX)
            handle_flash_linux "$arg1"
            ;;
        FLASH_LINUX_FAST)
            handle_flash_linux_fast "$arg1"
            ;;
        REBOOT)
            handle_reboot "$arg1"
            ;;
        *)
            usb_send "ERR unknown command: $cmd"
            ;;
    esac
done
