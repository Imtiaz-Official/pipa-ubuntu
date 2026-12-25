/*
 * pipa_io.c — Minimal static helper for pipa-installer-boot.img
 *
 * Subcommands:
 *   pipa_io raw <tty>                Configure <tty> in 8N1 raw mode (CLOCAL, ~HUPCL)
 *   pipa_io getline <tty>            Read one newline-terminated line byte-by-byte to stdout
 *   pipa_io stream <tty>             Stream stdin over <tty> in 4 KiB CRC32 flow-controlled chunks
 *   pipa_io recv <tty> <out> [bytes] Receive legacy v2 FLASH_LINUX stream
 *   pipa_io recvfast <tty> <out> [bytes] Receive v3 FLASH_LINUX_FAST stream (2-4 MiB DF/CK/Z4 + BLKZEROOUT)
 *   pipa_io reboot [bootloader|system]  Cleanly invoke LINUX_REBOOT_CMD_RESTART2 / RESTART
 */
#define _GNU_SOURCE
#define _FILE_OFFSET_BITS 64
#include <errno.h>
#include <fcntl.h>
#include <linux/fs.h>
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
#define FAST_BUF_CAP (4u * 1024u * 1024u)

static uint32_t crc_tab[256];
static int crc_tab_ready;

static void init_crc_tab(void) {
    if (crc_tab_ready) return;
    for (uint32_t i = 0; i < 256u; i++) {
        uint32_t c = i;
        for (int b = 0; b < 8; b++)
            c = (c >> 1) ^ (0xEDB88320u & (uint32_t)(-(int32_t)(c & 1u)));
        crc_tab[i] = c;
    }
    crc_tab_ready = 1;
}

static uint32_t crc32_ieee(const uint8_t *data, size_t len) {
    init_crc_tab();
    uint32_t crc = 0xFFFFFFFFu;
    size_t i = 0;
    while (i < len && ((uintptr_t)(data + i) & 3u)) {
        crc = crc_tab[(crc ^ data[i]) & 0xFFu] ^ (crc >> 8);
        i++;
    }
    while (i + 4u <= len) {
        uint32_t w;
        memcpy(&w, data + i, 4);
        crc ^= w;
        crc = crc_tab[crc & 0xFFu] ^ (crc >> 8);
        crc = crc_tab[crc & 0xFFu] ^ (crc >> 8);
        crc = crc_tab[crc & 0xFFu] ^ (crc >> 8);
        crc = crc_tab[crc & 0xFFu] ^ (crc >> 8);
        i += 4u;
    }
    while (i < len) {
        crc = crc_tab[(crc ^ data[i]) & 0xFFu] ^ (crc >> 8);
        i++;
    }
    return ~crc;
}

/* Fast RFC 1951 raw DEFLATE decompressor with 8-bit Huffman LUT. */
struct inf_tree {
    uint16_t counts[16];
    uint16_t symbols[288];
    uint16_t fast[256];
};

struct inf_state {
    const uint8_t *src;
    uint32_t src_len;
    uint32_t pos;
    uint32_t bitbuf;
    unsigned bitcnt;
    uint8_t *dst;
    uint32_t dst_cap;
    uint32_t out;
};

static inline void inf_refill(struct inf_state *s) {
    while (s->bitcnt <= 24u && s->pos < s->src_len) {
        s->bitbuf |= (uint32_t)s->src[s->pos++] << s->bitcnt;
        s->bitcnt += 8u;
    }
}

static int inf_get_bits(struct inf_state *s, unsigned n, uint32_t *val) {
    while (s->bitcnt < n) {
        if (s->pos >= s->src_len) return -1;
        s->bitbuf |= (uint32_t)s->src[s->pos++] << s->bitcnt;
        s->bitcnt += 8u;
    }
    *val = s->bitbuf & ((1u << n) - 1u);
    s->bitbuf >>= n;
    s->bitcnt -= n;
    return 0;
}

static int inf_build_tree(struct inf_tree *t, const uint8_t *lengths, unsigned num_syms) {
    uint16_t offs[16];
    unsigned i, sum = 0;

    memset(t->counts, 0, sizeof(t->counts));
    memset(t->fast, 0, sizeof(t->fast));
    for (i = 0; i < num_syms; i++) {
        if (lengths[i] > 15u) return -1;
        t->counts[lengths[i]]++;
    }
    if (t->counts[0] == num_syms) return 0;
    for (i = 1u; i < 16u; i++) {
        offs[i] = (uint16_t)sum;
        sum += t->counts[i];
    }
    if (sum > 288u) return -2;
    for (i = 0; i < num_syms; i++) {
        uint8_t l = lengths[i];
        if (l) t->symbols[offs[l]++] = (uint16_t)i;
    }
    unsigned idx = 0, code = 0, len;
    for (len = 1u; len <= 8u; len++) {
        unsigned cnt = t->counts[len];
        for (unsigned k = 0; k < cnt; k++) {
            unsigned c = code + k;
            unsigned rev = 0, b, fill;
            for (b = 0; b < len; b++) {
                if (c & (1u << (len - 1u - b))) rev |= 1u << b;
            }
            fill = 1u << len;
            for (b = rev; b < 256u; b += fill)
                t->fast[b] = (uint16_t)((len << 12) | t->symbols[idx + k]);
        }
        idx += cnt;
        code = (code + cnt) << 1;
    }
    return 0;
}

static inline int inf_decode_sym(struct inf_state *s, const struct inf_tree *t, int *sym) {
    inf_refill(s);
    uint16_t entry = t->fast[s->bitbuf & 0xFFu];
    if (entry && (unsigned)(entry >> 12) <= s->bitcnt) {
        unsigned l = entry >> 12;
        s->bitbuf >>= l;
        s->bitcnt -= l;
        *sym = (int)(entry & 0x1FFu);
        return 0;
    }
    int code = 0, first = 0, index = 0;
    for (unsigned len = 1u; len <= 15u; len++) {
        uint32_t bit = 0;
        if (inf_get_bits(s, 1u, &bit) != 0) return -1;
        code |= (int)bit;
        int count = t->counts[len];
        if (code - count < first) {
            *sym = t->symbols[index + (code - first)];
            return 0;
        }
        index += count;
        first = (first + count) << 1;
        code <<= 1;
    }
    return -2;
}

static void inf_build_fixed(struct inf_tree *lt, struct inf_tree *dt) {
    uint8_t lengths[288];
    unsigned i;
    for (i = 0; i < 144u; i++) lengths[i] = 8u;
    for (; i < 256u; i++) lengths[i] = 9u;
    for (; i < 280u; i++) lengths[i] = 7u;
    for (; i < 288u; i++) lengths[i] = 8u;
    inf_build_tree(lt, lengths, 288u);
    for (i = 0; i < 32u; i++) lengths[i] = 5u;
    inf_build_tree(dt, lengths, 32u);
}

static int inf_decode_dyn(struct inf_state *s, struct inf_tree *lt, struct inf_tree *dt) {
    static const uint8_t order[19] = {
        16, 17, 18, 0, 8, 7, 9, 6, 10, 5, 11, 4, 12, 3, 13, 2, 14, 1, 15
    };
    static struct inf_tree ct;
    uint8_t clen[19], lengths[288 + 32];
    uint32_t hlit = 0, hdist = 0, hclen = 0;
    if (inf_get_bits(s, 5u, &hlit) || inf_get_bits(s, 5u, &hdist) || inf_get_bits(s, 4u, &hclen))
        return -1;
    hlit += 257u; hdist += 1u; hclen += 4u;
    if (hlit > 286u || hdist > 30u || hclen > 19u) return -2;
    memset(clen, 0, sizeof(clen));
    for (unsigned i = 0; i < hclen; i++) {
        uint32_t v = 0;
        if (inf_get_bits(s, 3u, &v)) return -3;
        clen[order[i]] = (uint8_t)v;
    }
    if (inf_build_tree(&ct, clen, 19u)) return -4;
    unsigned total = hlit + hdist, i = 0;
    while (i < total) {
        int sym = 0;
        uint32_t rep = 0;
        uint8_t val = 0;
        if (inf_decode_sym(s, &ct, &sym)) return -5;
        if (sym < 16) { lengths[i++] = (uint8_t)sym; continue; }
        if (sym == 16) { if (i == 0 || inf_get_bits(s, 2u, &rep)) return -6; rep += 3u; val = lengths[i - 1u]; }
        else if (sym == 17) { if (inf_get_bits(s, 3u, &rep)) return -7; rep += 3u; }
        else if (sym == 18) { if (inf_get_bits(s, 7u, &rep)) return -8; rep += 11u; }
        else return -9;
        if (i + rep > total) return -10;
        while (rep--) lengths[i++] = val;
    }
    if (inf_build_tree(lt, lengths, hlit) || inf_build_tree(dt, lengths + hlit, hdist)) return -11;
    return 0;
}

static int inf_block(struct inf_state *s, const struct inf_tree *lt, const struct inf_tree *dt) {
    static const uint16_t lbase[29] = {
        3,4,5,6,7,8,9,10,11,13,15,17,19,23,27,31,35,43,51,59,67,83,99,115,131,163,195,227,258
    };
    static const uint8_t lebits[29] = {
        0,0,0,0,0,0,0,0,1,1,1,1,2,2,2,2,3,3,3,3,4,4,4,4,5,5,5,5,0
    };
    static const uint16_t dbase[30] = {
        1,2,3,4,5,7,9,13,17,25,33,49,65,97,129,193,257,385,513,769,1025,1537,2049,3073,4097,6145,8193,12289,16385,24577
    };
    static const uint8_t debits[30] = {
        0,0,0,0,1,1,2,2,3,3,4,4,5,5,6,6,7,7,8,8,9,9,10,10,11,11,12,12,13,13
    };
    for (;;) {
        int sym = 0;
        if (inf_decode_sym(s, lt, &sym)) return -1;
        if (sym < 256) {
            if (s->out >= s->dst_cap) return -2;
            s->dst[s->out++] = (uint8_t)sym;
        } else if (sym == 256) {
            return 0;
        } else {
            uint32_t idx = (uint32_t)(sym - 257), extra = 0;
            if (idx >= 29u) return -3;
            if (lebits[idx] && inf_get_bits(s, lebits[idx], &extra)) return -4;
            uint32_t len = lbase[idx] + extra;
            int dsym = 0;
            if (inf_decode_sym(s, dt, &dsym) || (uint32_t)dsym >= 30u) return -5;
            extra = 0;
            if (debits[dsym] && inf_get_bits(s, debits[dsym], &extra)) return -6;
            uint32_t dist = dbase[dsym] + extra;
            if (dist == 0 || dist > s->out || s->out + len > s->dst_cap) return -7;
            uint8_t *d = s->dst + s->out;
            const uint8_t *sp = d - dist;
            if (dist >= len) {
                memcpy(d, sp, len);
            } else {
                for (uint32_t k = 0; k < len; k++) d[k] = sp[k];
            }
            s->out += len;
        }
    }
}

static int deflate_raw_decompress(const uint8_t *src, uint32_t src_len,
                                  uint8_t *dst, uint32_t dst_cap, uint32_t *out_len) {
    static struct inf_tree lt, dt;
    struct inf_state s;
    uint32_t bfinal = 0;
    memset(&s, 0, sizeof(s));
    s.src = src; s.src_len = src_len; s.dst = dst; s.dst_cap = dst_cap;
    do {
        uint32_t btype = 0;
        if (inf_get_bits(&s, 1u, &bfinal) || inf_get_bits(&s, 2u, &btype)) return -1;
        if (btype == 0u) {
            uint32_t len, nlen;
            if (s.bitcnt >= 8u) s.pos -= s.bitcnt / 8u;
            s.bitbuf = 0; s.bitcnt = 0;
            if (s.pos + 4u > s.src_len) return -2;
            len = (uint32_t)s.src[s.pos] | ((uint32_t)s.src[s.pos + 1u] << 8);
            nlen = (uint32_t)s.src[s.pos + 2u] | ((uint32_t)s.src[s.pos + 3u] << 8);
            s.pos += 4u;
            if ((len ^ 0xFFFFu) != nlen || s.pos + len > s.src_len || s.out + len > s.dst_cap) return -3;
            memcpy(s.dst + s.out, s.src + s.pos, len);
            s.pos += len; s.out += len;
        } else if (btype == 1u) {
            inf_build_fixed(&lt, &dt);
            if (inf_block(&s, &lt, &dt)) return -4;
        } else if (btype == 2u) {
            if (inf_decode_dyn(&s, &lt, &dt) || inf_block(&s, &lt, &dt)) return -5;
        } else {
            return -6;
        }
    } while (!bfinal);
    *out_len = s.out;
    return 0;
}

static int setup_raw_tty(int fd) {
    struct termios t;
    if (!isatty(fd)) return 0;
    if (tcgetattr(fd, &t) != 0) return -1;
    cfmakeraw(&t);
    t.c_cflag |= (CLOCAL | CREAD);
    t.c_cflag &= ~HUPCL;
    t.c_cc[VMIN] = 1;
    t.c_cc[VTIME] = 0;
    if (tcsetattr(fd, TCSANOW, &t) != 0) return -1;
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
    hdr[0] = 'C'; hdr[1] = 'K';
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
    if (fd < 0) return -1;
    if (setup_raw_tty(fd) != 0) {
        close(fd);
        return -1;
    }
    int flags = fcntl(fd, F_GETFL, 0);
    if (flags >= 0) fcntl(fd, F_SETFL, flags & ~O_NONBLOCK);
    return fd;
}

static int cmd_raw(const char *tty) {
    int fd = open_raw_tty(tty);
    if (fd < 0) { perror("open tty"); return 1; }
    if (isatty(fd)) tcflush(fd, TCIOFLUSH);
    close(fd);
    return 0;
}

static int cmd_getline(const char *tty) {
    int fd = open_raw_tty(tty);
    if (fd < 0) return 1;
    static char line[65536];
    size_t pos = 0;
    for (;;) {
        uint8_t ch = 0;
        ssize_t n = read(fd, &ch, 1);
        if (n < 0) {
            if (errno == EINTR) continue;
            close(fd); return 1;
        }
        if (n == 0) { close(fd); return 1; }
        if (ch == '\r') continue;
        if (ch == '\n') {
            line[pos] = '\0';
            puts(line);
            fflush(stdout);
            close(fd);
            return 0;
        }
        if (pos + 1 < sizeof(line)) line[pos++] = (char)ch;
    }
}

static int cmd_stream(const char *tty, const char *header) {
    int fd = open_raw_tty(tty);
    if (fd < 0) { perror("open tty"); return 1; }
    if (header && header[0] != '\0') {
        if (write_all(fd, (const uint8_t *)header, strlen(header)) != 0 ||
            write_all(fd, (const uint8_t *)"\n", 1) != 0) {
            close(fd); return 1;
        }
    }
    uint8_t buf[CHUNK_MAX];
    uint32_t last_len = 0, last_crc = 0;
    int have_last = 0;
    for (;;) {
        fd_set rfds;
        FD_ZERO(&rfds); FD_SET(fd, &rfds);
        struct timeval tv = { 30, 0 };
        int sel = select(fd + 1, &rfds, NULL, NULL, &tv);
        if (sel < 0) { if (errno == EINTR) continue; close(fd); return 1; }
        if (sel == 0) { close(fd); return 3; }
        uint8_t cmd = 0;
        if (read(fd, &cmd, 1) <= 0) { close(fd); return 1; }
        if (cmd == 'A') { close(fd); return 2; }
        if (cmd == 'R' && have_last) {
            if (send_chunk(fd, buf, last_len, last_crc) != 0) { close(fd); return 1; }
        } else if (cmd == 'N' || (cmd == 'R' && !have_last)) {
            size_t got = 0;
            while (got < CHUNK_MAX) {
                ssize_t in = read(STDIN_FILENO, buf + got, CHUNK_MAX - got);
                if (in < 0) { if (errno == EINTR) continue; close(fd); return 1; }
                if (in == 0) break;
                got += (size_t)in;
            }
            last_len = (uint32_t)got;
            last_crc = (got > 0) ? crc32_ieee(buf, got) : 0u;
            have_last = 1;
            if (send_chunk(fd, buf, last_len, last_crc) != 0) { close(fd); return 1; }
            if (got == 0) {
                if (isatty(fd)) tcdrain(fd);
                close(fd); return 0;
            }
        }
    }
}

static int read_exact_tty(int fd, uint8_t *buf, size_t len) {
    size_t off = 0;
    while (off < len) {
        fd_set rfds;
        FD_ZERO(&rfds); FD_SET(fd, &rfds);
        struct timeval tv = { 30, 0 };
        int sel = select(fd + 1, &rfds, NULL, NULL, &tv);
        if (sel < 0) { if (errno == EINTR) continue; return -1; }
        if (sel == 0) return -2;
        ssize_t n = read(fd, buf + off, len - off);
        if (n < 0) { if (errno == EINTR) continue; return -1; }
        if (n == 0) return -1;
        off += (size_t)n;
    }
    return 0;
}

static uint32_t rd32_be(const uint8_t *p) {
    return ((uint32_t)p[0] << 24) | ((uint32_t)p[1] << 16) |
           ((uint32_t)p[2] << 8) | (uint32_t)p[3];
}

static int cmd_recv(const char *tty, const char *out_path, const char *total_str) {
    uint64_t expected_total = total_str ? strtoull(total_str, NULL, 10) : 0;
    int tty_fd = open_raw_tty(tty);
    if (tty_fd < 0) { perror("open tty"); return 1; }
    int out_fd = open(out_path, O_WRONLY | O_CREAT, 0644);
    if (out_fd < 0) { perror("open out"); close(tty_fd); return 1; }

    static uint8_t buf[65536];
    static uint8_t zeros[65536];
    memset(zeros, 0, sizeof(zeros));

    if (write_all(tty_fd, (const uint8_t *)"READY\n", 6) != 0) {
        close(out_fd); close(tty_fd); return 1;
    }

    uint64_t written_total = 0;
    for (;;) {
        uint8_t hdr[10];
        if (read_exact_tty(tty_fd, hdr, sizeof(hdr)) != 0) { close(out_fd); close(tty_fd); return 1; }
        uint32_t len = rd32_be(hdr + 2), tag = rd32_be(hdr + 6);

        if (hdr[0] == 'Z' && hdr[1] == 'F' && tag == (~len)) {
            uint64_t rem = len;
            while (rem > 0) {
                size_t step = rem > sizeof(zeros) ? sizeof(zeros) : (size_t)rem;
                if (write_all(out_fd, zeros, step) != 0) {
                    const uint8_t fail = 'A'; (void)write_all(tty_fd, &fail, 1);
                    close(out_fd); close(tty_fd); return 1;
                }
                rem -= step;
            }
            written_total += len;
            const uint8_t next = 'N';
            if (write_all(tty_fd, &next, 1) != 0) { close(out_fd); close(tty_fd); return 1; }
            continue;
        }
        if (hdr[0] != 'C' || hdr[1] != 'K' || len > sizeof(buf)) {
            const uint8_t retry = 'R'; (void)write_all(tty_fd, &retry, 1); continue;
        }
        if (len == 0) {
            fsync(out_fd); close(out_fd);
            if (expected_total > 0 && written_total != expected_total) {
                const uint8_t fail = 'A'; (void)write_all(tty_fd, &fail, 1);
                if (isatty(tty_fd)) tcdrain(tty_fd);
                close(tty_fd); return 2;
            }
            const uint8_t done = 'O'; (void)write_all(tty_fd, &done, 1);
            if (isatty(tty_fd)) tcdrain(tty_fd);
            close(tty_fd); return 0;
        }
        if (read_exact_tty(tty_fd, buf, len) != 0) { close(out_fd); close(tty_fd); return 1; }
        if (crc32_ieee(buf, len) != tag) {
            const uint8_t retry = 'R';
            if (write_all(tty_fd, &retry, 1) != 0) { close(out_fd); close(tty_fd); return 1; }
            continue;
        }
        if (write_all(out_fd, buf, len) != 0) {
            const uint8_t fail = 'A'; (void)write_all(tty_fd, &fail, 1);
            close(out_fd); close(tty_fd); return 1;
        }
        written_total += len;
        const uint8_t next = 'N';
        if (write_all(tty_fd, &next, 1) != 0) { close(out_fd); close(tty_fd); return 1; }
    }
}

/*
 * Fast v3 receiver: 14-byte header [op(2), wire_len(4), orig_len(4), tag(4)]:
 *   "Z4": zero-fill coalesced run (wire_len = hi32, orig_len = lo32, tag = ~orig_len)
 *   "DF": raw DEFLATE stream -> inflate -> verify CRC32 -> write
 *   "CK": uncompressed raw chunk -> verify CRC32 -> write (wire_len=0 signals EOF)
 */
static int cmd_recv_fast(const char *tty, const char *out_path, const char *total_str) {
    uint64_t expected_total = total_str ? strtoull(total_str, NULL, 10) : 0;
    int tty_fd = open_raw_tty(tty);
    if (tty_fd < 0) { perror("open tty"); return 1; }
    int out_fd = open(out_path, O_WRONLY | O_CREAT, 0644);
    if (out_fd < 0) { perror("open out"); close(tty_fd); return 1; }

    uint8_t *in_buf = malloc(FAST_BUF_CAP);
    uint8_t *out_buf = malloc(FAST_BUF_CAP);
    uint8_t *zeros = calloc(1u, 1024u * 1024u);
    if (!in_buf || !out_buf || !zeros) {
        free(in_buf); free(out_buf); free(zeros);
        close(out_fd); close(tty_fd); return 1;
    }

    if (write_all(tty_fd, (const uint8_t *)"READY_FAST\n", 11) != 0) {
        free(in_buf); free(out_buf); free(zeros);
        close(out_fd); close(tty_fd); return 1;
    }

    uint64_t written_total = 0;
    for (;;) {
        uint8_t hdr[14];
        if (read_exact_tty(tty_fd, hdr, sizeof(hdr)) != 0) {
            free(in_buf); free(out_buf); free(zeros);
            close(out_fd); close(tty_fd); return 1;
        }
        uint32_t wlen = rd32_be(hdr + 2);
        uint32_t olen = rd32_be(hdr + 6);
        uint32_t tag  = rd32_be(hdr + 10);

        if (hdr[0] == 'Z' && hdr[1] == '4' && tag == (~olen)) {
            uint64_t zlen = ((uint64_t)wlen << 32) | (uint64_t)olen;
            int zeroed = 0;
#ifdef BLKZEROOUT
            if (zlen > 0 && (written_total % 4096u) == 0 && (zlen % 4096u) == 0) {
                uint64_t range[2] = { written_total, zlen };
                if (ioctl(out_fd, BLKZEROOUT, range) == 0 &&
                    lseek(out_fd, (off_t)(written_total + zlen), SEEK_SET) == (off_t)(written_total + zlen)) {
                    zeroed = 1;
                }
            }
#endif
            if (!zeroed) {
                uint64_t rem = zlen;
                while (rem > 0) {
                    size_t step = rem > (1024u * 1024u) ? (1024u * 1024u) : (size_t)rem;
                    if (write_all(out_fd, zeros, step) != 0) {
                        const uint8_t fail = 'A'; (void)write_all(tty_fd, &fail, 1);
                        free(in_buf); free(out_buf); free(zeros);
                        close(out_fd); close(tty_fd); return 1;
                    }
                    rem -= step;
                }
            }
            written_total += zlen;
            const uint8_t next = 'N';
            if (write_all(tty_fd, &next, 1) != 0) {
                free(in_buf); free(out_buf); free(zeros);
                close(out_fd); close(tty_fd); return 1;
            }
            continue;
        }

        if (hdr[0] == 'C' && hdr[1] == 'K' && wlen == 0 && olen == 0) {
            fsync(out_fd);
            close(out_fd);
            free(in_buf); free(out_buf); free(zeros);
            if (expected_total > 0 && written_total != expected_total) {
                const uint8_t fail = 'A'; (void)write_all(tty_fd, &fail, 1);
                if (isatty(tty_fd)) tcdrain(tty_fd);
                close(tty_fd); return 2;
            }
            const uint8_t done = 'O';
            (void)write_all(tty_fd, &done, 1);
            if (isatty(tty_fd)) tcdrain(tty_fd);
            close(tty_fd);
            return 0;
        }

        int is_df = (hdr[0] == 'D' && hdr[1] == 'F');
        int is_ck = (hdr[0] == 'C' && hdr[1] == 'K');
        if ((!is_df && !is_ck) || wlen == 0 || wlen > FAST_BUF_CAP || olen == 0 || olen > FAST_BUF_CAP) {
            const uint8_t retry = 'R';
            (void)write_all(tty_fd, &retry, 1);
            continue;
        }

        if (read_exact_tty(tty_fd, in_buf, wlen) != 0) {
            free(in_buf); free(out_buf); free(zeros);
            close(out_fd); close(tty_fd); return 1;
        }

        uint8_t *wptr = in_buf;
        uint32_t actual_len = wlen;
        if (is_df) {
            if (deflate_raw_decompress(in_buf, wlen, out_buf, FAST_BUF_CAP, &actual_len) != 0 ||
                actual_len != olen) {
                const uint8_t retry = 'R';
                if (write_all(tty_fd, &retry, 1) != 0) {
                    free(in_buf); free(out_buf); free(zeros);
                    close(out_fd); close(tty_fd); return 1;
                }
                continue;
            }
            wptr = out_buf;
        }

        if (crc32_ieee(wptr, actual_len) != tag) {
            const uint8_t retry = 'R';
            if (write_all(tty_fd, &retry, 1) != 0) {
                free(in_buf); free(out_buf); free(zeros);
                close(out_fd); close(tty_fd); return 1;
            }
            continue;
        }

        if (write_all(out_fd, wptr, actual_len) != 0) {
            const uint8_t fail = 'A'; (void)write_all(tty_fd, &fail, 1);
            free(in_buf); free(out_buf); free(zeros);
            close(out_fd); close(tty_fd); return 1;
        }
        written_total += actual_len;
        const uint8_t next = 'N';
        if (write_all(tty_fd, &next, 1) != 0) {
            free(in_buf); free(out_buf); free(zeros);
            close(out_fd); close(tty_fd); return 1;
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
        fprintf(stderr, "Usage: pipa_io <raw|getline|stream|recv|recvfast|reboot> [arg]\n");
        return 1;
    }
    if (strcmp(argv[1], "raw") == 0 && argc >= 3) return cmd_raw(argv[2]);
    if (strcmp(argv[1], "getline") == 0 && argc >= 3) return cmd_getline(argv[2]);
    if (strcmp(argv[1], "stream") == 0 && argc >= 3) return cmd_stream(argv[2], argc >= 4 ? argv[3] : NULL);
    if (strcmp(argv[1], "recv") == 0 && argc >= 5) return cmd_recv(argv[2], argv[3], argv[4]);
    if (strcmp(argv[1], "recvfast") == 0 && argc >= 5) return cmd_recv_fast(argv[2], argv[3], argv[4]);
    if (strcmp(argv[1], "reboot") == 0) return cmd_reboot(argc >= 3 ? argv[2] : "system");
    fprintf(stderr, "Unknown command: %s\n", argv[1]);
    return 1;
}
