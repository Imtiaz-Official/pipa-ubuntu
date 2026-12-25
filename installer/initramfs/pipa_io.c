/*
 * pipa_io.c — Minimal static helper for pipa-installer-boot.img
 *
 * Subcommands:
 *   pipa_io raw <tty>                Configure <tty> in 8N1 raw mode (CLOCAL, ~HUPCL)
 *   pipa_io getline <tty>            Read one newline-terminated line byte-by-byte to stdout
 *   pipa_io stream <tty>             Stream stdin over <tty> in 4 KiB CRC32 flow-controlled chunks
 *   pipa_io reboot [bootloader|system]  Cleanly invoke LINUX_REBOOT_CMD_RESTART2 / RESTART
 */
#define _GNU_SOURCE
#include <errno.h>
#include <fcntl.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/ioctl.h>
#include <sys/reboot.h>
#include <sys/select.h>
#include <sys/syscall.h>
#include <termios.h>
#include <unistd.h>

#ifndef LINUX_REBOOT_MAGIC1
#define LINUX_REBOOT_MAGIC1 0xfee1dead
#endif
#ifndef LINUX_REBOOT_MAGIC2
#define LINUX_REBOOT_MAGIC2 672274793
#endif
#ifndef LINUX_REBOOT_CMD_RESTART
#define LINUX_REBOOT_CMD_RESTART 0x01234567
#endif
#ifndef LINUX_REBOOT_CMD_RESTART2
#define LINUX_REBOOT_CMD_RESTART2 0xa1b2c3d4
#endif

#define CHUNK_MAX 4096

static uint32_t crc32_ieee(const uint8_t *data, size_t len) {
    uint32_t crc = 0xFFFFFFFFu;
    for (size_t i = 0; i < len; i++) {
        crc ^= data[i];
        for (int b = 0; b < 8; b++) {
            uint32_t mask = -(crc & 1u);
            crc = (crc >> 1) ^ (0xEDB88320u & mask);
        }
    }
    return ~crc;
}

static int setup_raw_tty(int fd) {
    struct termios t;
    if (tcgetattr(fd, &t) != 0) {
        return -1;
    }
    cfmakeraw(&t);
    t.c_cflag |= (CLOCAL | CREAD);
    t.c_cflag &= ~HUPCL;
    t.c_cc[VMIN] = 1;
    t.c_cc[VTIME] = 0;
    if (tcsetattr(fd, TCSANOW, &t) != 0) {
        return -1;
    }
    return 0;
}

static int write_all(int fd, const uint8_t *buf, size_t len) {
    size_t off = 0;
    while (off < len) {
        ssize_t n = write(fd, buf + off, len - off);
        if (n < 0) {
            if (errno == EINTR) continue;
            return -1;
        }
        if (n == 0) return -1;
        off += (size_t)n;
    }
    return 0;
}

static int send_chunk(int fd, const uint8_t *buf, uint32_t len, uint32_t crc) {
    uint8_t hdr[10];
    hdr[0] = 'C';
    hdr[1] = 'K';
    hdr[2] = (uint8_t)((len >> 24) & 0xFF);
    hdr[3] = (uint8_t)((len >> 16) & 0xFF);
    hdr[4] = (uint8_t)((len >> 8) & 0xFF);
    hdr[5] = (uint8_t)(len & 0xFF);
    hdr[6] = (uint8_t)((crc >> 24) & 0xFF);
    hdr[7] = (uint8_t)((crc >> 16) & 0xFF);
    hdr[8] = (uint8_t)((crc >> 8) & 0xFF);
    hdr[9] = (uint8_t)(crc & 0xFF);
    if (write_all(fd, hdr, sizeof(hdr)) != 0) return -1;
    if (len > 0 && write_all(fd, buf, len) != 0) return -1;
    return 0;
}

static int open_raw_tty(const char *tty) {
    int fd = open(tty, O_RDWR | O_NOCTTY | O_NONBLOCK);
    if (fd < 0) {
        return -1;
    }
    if (setup_raw_tty(fd) != 0) {
        close(fd);
        return -1;
    }
    int flags = fcntl(fd, F_GETFL, 0);
    if (flags >= 0) {
        fcntl(fd, F_SETFL, flags & ~O_NONBLOCK);
    }
    return fd;
}

static int cmd_raw(const char *tty) {
    int fd = open_raw_tty(tty);
    if (fd < 0) {
        perror("open tty");
        return 1;
    }
    tcflush(fd, TCIOFLUSH);
    close(fd);
    return 0;
}

static int cmd_getline(const char *tty) {
    int fd = open_raw_tty(tty);
    if (fd < 0) {
        return 1;
    }

    static char line[65536];
    size_t pos = 0;
    for (;;) {
        uint8_t ch = 0;
        ssize_t n = read(fd, &ch, 1);
        if (n < 0) {
            if (errno == EINTR) continue;
            close(fd);
            return 1;
        }
        if (n == 0) {
            close(fd);
            return 1;
        }
        if (ch == '\r') continue;
        if (ch == '\n') {
            line[pos] = '\0';
            puts(line);
            fflush(stdout);
            close(fd);
            return 0;
        }
        if (pos + 1 < sizeof(line)) {
            line[pos++] = (char)ch;
        }
    }
}

static int cmd_stream(const char *tty, const char *header) {
    int fd = open_raw_tty(tty);
    if (fd < 0) {
        perror("open tty");
        return 1;
    }

    if (header && header[0] != '\0') {
        size_t hlen = strlen(header);
        if (write_all(fd, (const uint8_t *)header, hlen) != 0 ||
            write_all(fd, (const uint8_t *)"\n", 1) != 0) {
            close(fd);
            return 1;
        }
    }

    uint8_t buf[CHUNK_MAX];
    uint32_t last_len = 0;
    uint32_t last_crc = 0;
    int have_last = 0;

    for (;;) {
        fd_set rfds;
        FD_ZERO(&rfds);
        FD_SET(fd, &rfds);
        struct timeval tv;
        tv.tv_sec = 30;
        tv.tv_usec = 0;

        int sel = select(fd + 1, &rfds, NULL, NULL, &tv);
        if (sel < 0) {
            if (errno == EINTR) continue;
            close(fd);
            return 1;
        }
        if (sel == 0) {
            close(fd);
            return 3; /* timeout */
        }

        uint8_t cmd = 0;
        ssize_t rn = read(fd, &cmd, 1);
        if (rn <= 0) {
            close(fd);
            return 1;
        }

        if (cmd == 'A') {
            close(fd);
            return 2;
        } else if (cmd == 'R' && have_last) {
            if (send_chunk(fd, buf, last_len, last_crc) != 0) {
                close(fd);
                return 1;
            }
        } else if (cmd == 'N' || (cmd == 'R' && !have_last)) {
            size_t got = 0;
            while (got < CHUNK_MAX) {
                ssize_t in = read(STDIN_FILENO, buf + got, CHUNK_MAX - got);
                if (in < 0) {
                    if (errno == EINTR) continue;
                    close(fd);
                    return 1;
                }
                if (in == 0) break;
                got += (size_t)in;
            }
            last_len = (uint32_t)got;
            last_crc = (got > 0) ? crc32_ieee(buf, got) : 0u;
            have_last = 1;
            if (send_chunk(fd, buf, last_len, last_crc) != 0) {
                close(fd);
                return 1;
            }
            if (got == 0) {
                tcdrain(fd);
                close(fd);
                return 0;
            }
        }
    }
}

static int read_exact_tty(int fd, uint8_t *buf, size_t len) {
    size_t off = 0;
    while (off < len) {
        fd_set rfds;
        FD_ZERO(&rfds);
        FD_SET(fd, &rfds);
        struct timeval tv;
        tv.tv_sec = 30;
        tv.tv_usec = 0;
        int sel = select(fd + 1, &rfds, NULL, NULL, &tv);
        if (sel < 0) {
            if (errno == EINTR) continue;
            return -1;
        }
        if (sel == 0) {
            return -2;
        }
        ssize_t n = read(fd, buf + off, len - off);
        if (n < 0) {
            if (errno == EINTR) continue;
            return -1;
        }
        if (n == 0) return -1;
        off += (size_t)n;
    }
    return 0;
}

static int cmd_recv(const char *tty, const char *out_path, const char *total_str) {
    uint64_t expected_total = total_str ? strtoull(total_str, NULL, 10) : 0;
    int tty_fd = open_raw_tty(tty);
    if (tty_fd < 0) {
        perror("open tty");
        return 1;
    }
    int out_fd = open(out_path, O_WRONLY | O_CREAT, 0644);
    if (out_fd < 0) {
        perror("open out");
        close(tty_fd);
        return 1;
    }

    static uint8_t buf[65536];
    static uint8_t zeros[65536];
    memset(zeros, 0, sizeof(zeros));

    if (write_all(tty_fd, (const uint8_t *)"READY\n", 6) != 0) {
        close(out_fd);
        close(tty_fd);
        return 1;
    }

    uint64_t written_total = 0;
    for (;;) {
        uint8_t hdr[10];
        if (read_exact_tty(tty_fd, hdr, sizeof(hdr)) != 0) {
            close(out_fd);
            close(tty_fd);
            return 1;
        }
        uint32_t len = ((uint32_t)hdr[2] << 24) | ((uint32_t)hdr[3] << 16) |
                       ((uint32_t)hdr[4] << 8) | (uint32_t)hdr[5];
        uint32_t tag = ((uint32_t)hdr[6] << 24) | ((uint32_t)hdr[7] << 16) |
                       ((uint32_t)hdr[8] << 8) | (uint32_t)hdr[9];

        if (hdr[0] == 'Z' && hdr[1] == 'F' && tag == (~len)) {
            uint64_t rem = len;
            while (rem > 0) {
                size_t step = rem > sizeof(zeros) ? sizeof(zeros) : (size_t)rem;
                if (write_all(out_fd, zeros, step) != 0) {
                    const uint8_t fail = 'A';
                    (void)write_all(tty_fd, &fail, 1);
                    close(out_fd);
                    close(tty_fd);
                    return 1;
                }
                rem -= step;
            }
            written_total += len;
            const uint8_t next = 'N';
            if (write_all(tty_fd, &next, 1) != 0) {
                close(out_fd);
                close(tty_fd);
                return 1;
            }
            continue;
        }

        if (hdr[0] != 'C' || hdr[1] != 'K' || len > sizeof(buf)) {
            const uint8_t retry = 'R';
            (void)write_all(tty_fd, &retry, 1);
            continue;
        }
        if (len == 0) {
            fsync(out_fd);
            close(out_fd);
            if (expected_total > 0 && written_total != expected_total) {
                const uint8_t fail = 'A';
                (void)write_all(tty_fd, &fail, 1);
                tcdrain(tty_fd);
                close(tty_fd);
                return 2;
            }
            const uint8_t done = 'O';
            (void)write_all(tty_fd, &done, 1);
            tcdrain(tty_fd);
            close(tty_fd);
            return 0;
        }
        if (read_exact_tty(tty_fd, buf, len) != 0) {
            close(out_fd);
            close(tty_fd);
            return 1;
        }
        if (crc32_ieee(buf, len) != tag) {
            const uint8_t retry = 'R';
            if (write_all(tty_fd, &retry, 1) != 0) {
                close(out_fd);
                close(tty_fd);
                return 1;
            }
            continue;
        }
        if (write_all(out_fd, buf, len) != 0) {
            const uint8_t fail = 'A';
            (void)write_all(tty_fd, &fail, 1);
            close(out_fd);
            close(tty_fd);
            return 1;
        }
        written_total += len;
        const uint8_t next = 'N';
        if (write_all(tty_fd, &next, 1) != 0) {
            close(out_fd);
            close(tty_fd);
            return 1;
        }
    }
}

static int cmd_reboot(const char *mode) {
    sync();
    usleep(250000);
    sync();
    if (!mode || mode[0] == '\0' || strcmp(mode, "system") == 0) {
        syscall(SYS_reboot, LINUX_REBOOT_MAGIC1, LINUX_REBOOT_MAGIC2,
                LINUX_REBOOT_CMD_RESTART, NULL);
    } else {
        syscall(SYS_reboot, LINUX_REBOOT_MAGIC1, LINUX_REBOOT_MAGIC2,
                LINUX_REBOOT_CMD_RESTART2, mode);
    }
    perror("SYS_reboot");
    return 1;
}

int main(int argc, char **argv) {
    if (argc < 2) {
        fprintf(stderr, "Usage: pipa_io <raw|getline|stream|recv|reboot> [arg]\n");
        return 1;
    }
    if (strcmp(argv[1], "raw") == 0 && argc >= 3) {
        return cmd_raw(argv[2]);
    }
    if (strcmp(argv[1], "getline") == 0 && argc >= 3) {
        return cmd_getline(argv[2]);
    }
    if (strcmp(argv[1], "stream") == 0 && argc >= 3) {
        return cmd_stream(argv[2], argc >= 4 ? argv[3] : NULL);
    }
    if (strcmp(argv[1], "recv") == 0 && argc >= 5) {
        return cmd_recv(argv[2], argv[3], argv[4]);
    }
    if (strcmp(argv[1], "reboot") == 0) {
        return cmd_reboot(argc >= 3 ? argv[2] : "system");
    }
    fprintf(stderr, "Unknown command: %s\n", argv[1]);
    return 1;
}
