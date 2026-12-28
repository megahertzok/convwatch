/* cwtones: finds MDC-1200 data bursts and two-tone (Quick Call II) pages in analog audio.
 * Reads 48 kHz mono 16-bit samples on stdin, writes one JSON line per find on stdout.
 *   {"t":"mdc","op":1,"arg":128,"unit":4660}      plus "extra":"8 hex digits" for double packets
 *   {"t":"qc2","a":349.0,"b":433.7}               or {"t":"tone","a":1050.0} for one long tone
 */
#include <math.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#define RATE 48000
#define BIT 40
#define PHASES 10

/* ---- MDC-1200: 1200 bit/s, 1200 Hz for "same as the last bit", 1800 Hz for "changed" */
static const uint64_t SYNC = 0x07092A446FULL, MASK40 = 0xFFFFFFFFFFULL;
typedef struct { uint64_t sr; int last, want, inv, n, second; uint8_t raw[112], first[7]; } mdc_phase;
static mdc_phase ph[PHASES];
static float bufs[4][BIT], sum[4];
static long pos, mute_until;

static int popcount40(uint64_t v) { return __builtin_popcountll(v & MASK40); }

static uint16_t crc(const uint8_t* d, int n) {
    uint16_t c = 0;
    for (int i = 0; i < n; i++)
        for (int j = 0; j < 8; j++) { /* least significant bit first */
            int bit = (c >> 15) ^ (d[i] >> j & 1);
            c = (uint16_t)(c << 1);
            if (bit) c ^= 0x1021;
        }
    uint16_t r = 0;
    for (int j = 0; j < 16; j++) if (c >> j & 1) r |= (uint16_t)(0x8000 >> j);
    return r ^ 0xFFFF;
}

static int unpack(const uint8_t* raw, uint8_t* d) { /* undo the interleave, correct errors, check the CRC */
    int k = 0, m = 0;
    memset(d, 0, 14);
    for (int i = 0; i < 14; i++)
        for (int j = 0; j < 8; j++) {
            if (raw[k]) d[i] |= (uint8_t)(1 << j);
            k += 16;
            if (k > 111) k = ++m;
        }
    int csr[7] = {0}, syn = 0;
    for (int i = 0; i < 7; i++)
        for (int j = 0; j < 8; j++) {
            for (int z = 6; z > 0; z--) csr[z] = csr[z - 1];
            csr[0] = d[i] >> j & 1;
            syn = (syn << 1) | ((csr[0] + csr[2] + csr[5] + csr[6] + (d[i + 7] >> j & 1)) & 1);
            if (!!(syn & 0x80) + !!(syn & 0x20) + !!(syn & 4) + !!(syn & 2) >= 3) {
                int fj = j - 7, fi = i;
                syn ^= 0xA6;
                if (fj < 0) { fi--; fj += 8; }
                if (fi >= 0) d[fi] ^= (uint8_t)(1 << fj);
            }
        }
    return crc(d, 4) == (d[4] | d[5] << 8);
}

static void mdc_done(mdc_phase* p) {
    uint8_t d[14];
    int ok = unpack(p->raw, d);
    if (!p->second && ok && (d[0] == 0x35 || d[0] == 0x55)) {
        memcpy(p->first, d, 7);
        p->second = 1;
        p->n = 0;
        return;
    }
    const uint8_t* f = p->second ? p->first : d;
    if ((ok || p->second) && pos > mute_until) {
        printf("{\"t\":\"mdc\",\"op\":%d,\"arg\":%d,\"unit\":%d", f[0], f[1], f[2] << 8 | f[3]);
        if (p->second && ok) printf(",\"extra\":\"%02X%02X%02X%02X\"", d[0], d[1], d[2], d[3]);
        printf("}\n");
        fflush(stdout);
        mute_until = pos + RATE / 4;
    }
    p->want = p->second = 0;
}

static void mdc_sample(float x) {
    static float osc[80][4]; /* both tones repeat every 80 samples */
    if (osc[0][0] == 0)
        for (int k = 0; k < 80; k++) {
            osc[k][0] = (float)cos(2 * M_PI * 1200 * k / RATE);
            osc[k][1] = (float)sin(2 * M_PI * 1200 * k / RATE);
            osc[k][2] = (float)cos(2 * M_PI * 1800 * k / RATE);
            osc[k][3] = (float)sin(2 * M_PI * 1800 * k / RATE);
        }
    int i = (int)(pos % BIT);
    const float* w = osc[pos % 80];
    float v[4] = {x * w[0], x * w[1], x * w[2], x * w[3]};
    for (int k = 0; k < 4; k++) { sum[k] += v[k] - bufs[k][i]; bufs[k][i] = v[k]; }
    if (pos % (BIT / PHASES) == 0) {
        mdc_phase* p = &ph[(pos / (BIT / PHASES)) % PHASES];
        p->last ^= sum[2] * sum[2] + sum[3] * sum[3] > sum[0] * sum[0] + sum[1] * sum[1];
        if (p->want) {
            p->raw[p->n++] = (uint8_t)(p->last ^ p->inv);
            if (p->n == 112) mdc_done(p);
        } else {
            p->sr = p->sr << 1 | (unsigned)p->last;
            int e = popcount40(p->sr ^ SYNC);
            if (e <= 2 || e >= 38) { p->want = 1; p->inv = e >= 38; p->n = 0; p->sr = 0; }
        }
    }
    if (pos % RATE == 0) for (int k = 0; k < 4; k++) { sum[k] = 0; for (int j = 0; j < BIT; j++) sum[k] += bufs[k][j]; }
    pos++;
}

/* ---- Two-tone paging */
#define HOP 400  /* 50 ms at 8 kHz */
#define WIN 800
static const float REEDS[] = {288.5, 296.5, 304.7, 313.0, 321.7, 330.5, 339.6, 349.0, 358.6, 368.5, 378.6, 389.0, 399.8, 410.8, 422.1,
    433.7, 445.7, 457.9, 470.5, 483.5, 496.8, 510.5, 524.6, 539.0, 553.9, 569.1, 584.8, 600.9, 617.4, 634.5, 651.9, 669.9, 688.3,
    707.3, 726.8, 746.8, 767.4, 788.5, 810.2, 832.5, 855.5, 879.0, 903.2, 928.1, 953.7, 979.9, 1006.9, 1034.7, 1063.2, 1092.4, 1122.5,
    1153.4, 1185.2, 1217.8, 1251.4, 1285.8, 1321.2, 1357.6, 1395.0, 1433.4, 1472.9, 1513.5, 1555.2, 1598.0, 1642.0, 1687.2, 1733.7,
    1781.5, 1830.5, 1881.0, 1930.2, 1989.0, 2043.8, 2094.5, 2155.6, 2212.2, 2271.7, 2334.6, 2401.0, 2468.2};
static float hist[WIN], dec;
static int hn, dc, since;
static struct { float f; int n; } cur, prev;
static int gap;

static double snap(double f) {
    double best = 0;
    for (unsigned k = 0; k < sizeof REEDS / sizeof *REEDS; k++) if (fabs(REEDS[k] - f) < fabs(best - f)) best = REEDS[k];
    return fabs(best - f) < f * 0.006 ? best : round(f);
}

static float find_tone(void) { /* the frequency when the window holds one clean tone, else 0 */
    double e = 0, bestp = 0;
    int bestk = 0;
    static double pw[520];
    static float hann[WIN], h[WIN];
    if (hann[WIN / 2] == 0) for (int k = 0; k < WIN; k++) hann[k] = (float)(0.5 - 0.5 * cos(2 * M_PI * k / WIN));
    for (int k = 0; k < WIN; k++) { e += hist[k] * hist[k]; h[k] = hist[k] * hann[k]; }
    if (e / WIN < 1e-5) return 0;
    for (int f = 270; f < 2600; f += 5) { /* coarse Goertzel scan; the window is 10 Hz wide */
        double w = 2 * M_PI * f / 8000, c = 2 * cos(w), a = 0, b = 0;
        for (int k = 0; k < WIN; k++) { double t = h[k] + c * a - b; b = a; a = t; }
        double p = a * a + b * b - c * a * b;
        pw[f / 5] = p;
        if (p > bestp) { bestp = p; bestk = f / 5; }
    }
    if (bestk <= 54 || bestk >= 519) return 0;
    if (bestp / (e * WIN * 0.125) < 0.75) return 0; /* a Hann window keeps 1/4 of a pure tone's peak power */
    double l = log(pw[bestk - 1] + 1e-12), m = log(bestp), r = log(pw[bestk + 1] + 1e-12);
    return (float)(5 * (bestk + 0.5 * (l - r) / (l - 2 * m + r)));
}

static void finish(void) { /* the current tone just ended */
    double a = prev.n * .05, b = cur.n * .05;
    if (prev.n && a >= .6 && a <= 1.6 && b >= 1.6 && b <= 5.5) {
        printf("{\"t\":\"qc2\",\"a\":%.1f,\"b\":%.1f}\n", snap(prev.f), snap(cur.f));
        fflush(stdout);
        prev.n = 0;
    } else if (b >= 5) {
        printf("{\"t\":\"tone\",\"a\":%.1f}\n", snap(cur.f));
        fflush(stdout);
        prev.n = 0;
    } else {
        prev = cur;
    }
    cur.n = 0;
    gap = 0;
}

static void tone_sample(float x) {
    dec += x;
    if (++dc < 6) return;
    memmove(hist, hist + 1, (WIN - 1) * sizeof *hist);
    hist[WIN - 1] = dec / 6;
    dc = 0;
    dec = 0;
    if (hn < WIN) hn++;
    if (++since < HOP || hn < WIN) return;
    since = 0;
    float f = find_tone();
    if (cur.n && f > 0 && fabsf(f - cur.f) < cur.f * 0.012f) {
        cur.f += (f - cur.f) / (float)++cur.n;
        gap = 0;
        return;
    }
    if (cur.n && ++gap < (f > 0 ? 2 : 4)) return; /* ride through a short fade */
    if (cur.n) finish();
    else if (prev.n && ++gap > 6) prev.n = gap = 0;
    if (f > 0) { cur.f = f; cur.n = 1; gap = 0; }
}

int main(void) {
    static int16_t b[960];
    size_t n;
    while ((n = fread(b, 2, 960, stdin)) > 0)
        for (size_t k = 0; k < n; k++) { float x = b[k] / 32768.0f; mdc_sample(x); tone_sample(x); }
    if (cur.n) finish();
    return 0;
}
