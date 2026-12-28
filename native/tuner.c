/* cwtuner: one RTL-SDR, several channels.
 *
 * Channels are grouped into "stops". A stop is one tuning of the dongle, and every channel in it is received at once.
 * With one stop nothing is ever missed. With more, the dongle hops between them, stays on any stop with a signal, and
 * moves on after the hang time. Each channel comes out as 48 kHz complex 16-bit samples on its own local TCP port.
 *
 *   cwtuner -d <index|serial> -s <rate> -g <dB, 0 auto> -p <ppm> -b <bias 0|1> -m <margin dB> -w <hang ms> -q <ms> -x <s>
 *           -c <port>:<Hz>:<priority 0|1> ... -t <center Hz>:<channel>,<channel> ...
 *
 * A channel that stays busy for -x seconds is taken for interference: it only counts again once it gets stronger.
 * -q is how often to interrupt a call to check the priority stop (0 never). Status goes to stdout as JSON lines.
 */
#define _GNU_SOURCE
#include <arpa/inet.h>
#include <errno.h>
#include <fcntl.h>
#include <math.h>
#include <pthread.h>
#include <signal.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/socket.h>
#include <time.h>
#include <unistd.h>
#ifndef SIM
#include <rtl-sdr.h>
#endif

#define MAXC 16
#define MID 240000 /* rate between the two filters */
#define OUT 48000
#define N1 64
#define N2 80
#define FFTN 2048
#define FFTAVG 8
#define HOLDBUF (OUT / 4)

typedef struct {
    int port, priority, stop, listener, client;
    double freq;
    float t1r[N1], t1i[N1];     /* first filter, shifted to the channel */
    float h1r[N1 * 2], h1i[N1 * 2], h2r[N2 * 2], h2i[N2 * 2];
    int p1, p2, c1, c2;
    double rot, step;           /* phase left over after the first decimation */
    int16_t held[HOLDBUF * 2];
    int nheld;
    float level;                /* dB above the band's noise */
    int bin;
    float base;                 /* level of a carrier that never stops, which is then ignored */
    double since;               /* when it last went active, 0 when idle */
} chan;

typedef struct {
    double center;
    int ch[MAXC], n, priority;
} stop_t;

static chan C[MAXC];
static stop_t S[MAXC];
static int nc, ns, rate = 1920000, M1, gain, ppm, bias, hang_ms = 1500, prio_ms, stuck_s = 600;
static float margin = 8, t2[N2];
static const char* device = "0";
static volatile sig_atomic_t quit;

static double now_ms(void) {
    struct timespec t;
    clock_gettime(CLOCK_MONOTONIC, &t);
    return t.tv_sec * 1e3 + t.tv_nsec / 1e6;
}

static void on_signal(int s) { (void)s; quit = 1; }

/* ---- sample queue between the USB thread and the worker */
#define QN 64
#define QB 16384
static uint8_t qbuf[QN][QB];
static unsigned qw, qr;
static unsigned long dropped;
static volatile int failed;
static pthread_mutex_t qm = PTHREAD_MUTEX_INITIALIZER;
static pthread_cond_t qc = PTHREAD_COND_INITIALIZER;

static void q_put(const uint8_t* d) {
    pthread_mutex_lock(&qm);
    if (qw - qr < QN) {
        memcpy(qbuf[qw % QN], d, QB);
        qw++;
        pthread_cond_signal(&qc);
    } else {
        dropped++;
    }
    pthread_mutex_unlock(&qm);
}

static int q_get(uint8_t* d) {
    struct timespec t;
    clock_gettime(CLOCK_REALTIME, &t);
    t.tv_sec += 3;
    pthread_mutex_lock(&qm);
    while (qw == qr && !quit && !failed) {
        if (pthread_cond_timedwait(&qc, &qm, &t) == ETIMEDOUT) {
            pthread_mutex_unlock(&qm);
            return 0;
        }
    }
    int ok = qw != qr;
    if (ok) {
        memcpy(d, qbuf[qr % QN], QB);
        qr++;
    }
    pthread_mutex_unlock(&qm);
    return ok;
}

static void q_flush(void) {
    pthread_mutex_lock(&qm);
    qr = qw;
    pthread_mutex_unlock(&qm);
}

/* ---- filters */
static double bessel0(double x) {
    double s = 1, t = 1;
    for (int k = 1; k < 30; k++) {
        t *= (x / (2 * k)) * (x / (2 * k));
        s += t;
    }
    return s;
}

static void lowpass(float* h, int n, double cut) { /* Kaiser window, about 80 dB down */
    double sum = 0, beta = 7.9;
    for (int i = 0; i < n; i++) {
        double x = i - (n - 1) / 2.0, r = 2 * x / (n - 1), s = x == 0 ? 2 * cut : sin(2 * M_PI * cut * x) / (M_PI * x);
        h[i] = (float)(s * bessel0(beta * sqrt(1 - r * r)));
        sum += h[i];
    }
    for (int i = 0; i < n; i++) h[i] /= (float)sum;
}

static void chan_setup(chan* c, double center) {
    float h[N1];
    double off = c->freq - center;
    lowpass(h, N1, 60000.0 / rate);
    for (int i = 0; i < N1; i++) { /* stored newest-first to match the history below */
        double a = 2 * M_PI * off * i / rate;
        c->t1r[i] = (float)(h[i] * cos(a));
        c->t1i[i] = (float)(h[i] * sin(a));
    }
    c->step = fmod(-2 * M_PI * off * M1 / rate, 2 * M_PI);
    c->bin = (int)lrint(off * FFTN / rate);
}

static void chan_reset(chan* c) {
    memset(c->h1r, 0, sizeof c->h1r);
    memset(c->h1i, 0, sizeof c->h1i);
    memset(c->h2r, 0, sizeof c->h2r);
    memset(c->h2i, 0, sizeof c->h2i);
    c->p1 = c->p2 = c->c1 = c->c2 = c->nheld = 0;
    c->rot = 0;
}

static int16_t clip(float v) { return v > 32767 ? 32767 : v < -32768 ? -32768 : (int16_t)v; }

/* One block of input to channel samples. Returns how many complex samples were written. */
static int chan_run(chan* c, const float* xr, const float* xi, int n, int16_t* out) {
    int made = 0;
    for (int k = 0; k < n; k++) {
        c->p1 = c->p1 ? c->p1 - 1 : N1 - 1; /* newest first, stored twice so a filter pass never wraps */
        c->h1r[c->p1] = c->h1r[c->p1 + N1] = xr[k];
        c->h1i[c->p1] = c->h1i[c->p1 + N1] = xi[k];
        if (++c->c1 < M1) continue;
        c->c1 = 0;
        float ar = 0, ai = 0;
        const float *r = c->h1r + c->p1, *i = c->h1i + c->p1;
        for (int j = 0; j < N1; j++) {
            ar += r[j] * c->t1r[j] - i[j] * c->t1i[j];
            ai += r[j] * c->t1i[j] + i[j] * c->t1r[j];
        }
        c->rot += c->step;
        if (c->rot > M_PI) c->rot -= 2 * M_PI;
        else if (c->rot < -M_PI) c->rot += 2 * M_PI;
        float cs = cosf((float)c->rot), sn = sinf((float)c->rot);
        c->p2 = c->p2 ? c->p2 - 1 : N2 - 1;
        c->h2r[c->p2] = c->h2r[c->p2 + N2] = ar * cs - ai * sn;
        c->h2i[c->p2] = c->h2i[c->p2 + N2] = ar * sn + ai * cs;
        if (++c->c2 < MID / OUT) continue;
        c->c2 = 0;
        float br = 0, bi = 0;
        r = c->h2r + c->p2;
        i = c->h2i + c->p2;
        for (int j = 0; j < N2; j++) {
            br += r[j] * t2[j];
            bi += i[j] * t2[j];
        }
        out[2 * made] = clip(br * 32000);
        out[2 * made + 1] = clip(bi * 32000);
        made++;
    }
    return made;
}

/* ---- signal detection: each channel against the median of the whole band, so no training is needed */
static float win[FFTN], psd[FFTN], twr[FFTN / 2], twi[FFTN / 2];
static int psdn;

static void fft(float* r, float* i) {
    for (int a = 1, b = 0; a < FFTN; a++) {
        int bit = FFTN >> 1;
        for (; b & bit; bit >>= 1) b ^= bit;
        b ^= bit;
        if (a < b) {
            float t = r[a]; r[a] = r[b]; r[b] = t;
            t = i[a]; i[a] = i[b]; i[b] = t;
        }
    }
    for (int len = 2; len <= FFTN; len <<= 1) {
        for (int s = 0; s < FFTN; s += len) {
            for (int k = 0; k < len / 2; k++) {
                int t = k * (FFTN / len), a = s + k, b = a + len / 2;
                float vr = r[b] * twr[t] - i[b] * twi[t], vi = r[b] * twi[t] + i[b] * twr[t];
                r[b] = r[a] - vr; i[b] = i[a] - vi;
                r[a] += vr; i[a] += vi;
            }
        }
    }
}

static int cmpf(const void* a, const void* b) {
    float x = *(const float*)a, y = *(const float*)b;
    return (x > y) - (x < y);
}

static void psd_reset(void) { memset(psd, 0, sizeof psd); psdn = 0; }

static void psd_add(const float* xr, const float* xi, int n) {
    static float r[FFTN], i[FFTN];
    for (int s = 0; s + FFTN <= n; s += FFTN) {
        for (int k = 0; k < FFTN; k++) { r[k] = xr[s + k] * win[k]; i[k] = xi[s + k] * win[k]; }
        fft(r, i);
        for (int k = 0; k < FFTN; k++) psd[k] += r[k] * r[k] + i[k] * i[k];
        psdn++;
    }
}

static int measure(stop_t* s, double t) { /* sets each channel's level; returns a bit per active channel, by channel number */
    static float m[FFTN];
    int n = 0, on = 0, edge = FFTN / 10, w = (int)ceil(5000.0 * FFTN / rate);
    for (int k = 0; k < FFTN; k++) {
        int f = k < FFTN / 2 ? k : k - FFTN;
        if (abs(f) < FFTN / 2 - edge && abs(f) > 3) m[n++] = psd[k];
    }
    qsort(m, n, sizeof m[0], cmpf);
    double floor_ = m[n / 2] + 1e-12;
    for (int j = 0; j < s->n; j++) {
        chan* c = &C[s->ch[j]];
        double p = 0;
        for (int b = -w; b <= w; b++) p += psd[(c->bin + b + FFTN) % FFTN];
        c->level = (float)(10 * log10(p / (2 * w + 1) / floor_ + 1e-9));
        if (c->base && c->level < margin / 2) c->base = 0;
        if (c->level <= c->base + margin) { c->since = 0; continue; }
        if (!c->since) c->since = t;
        if (stuck_s && ns > 1 && t - c->since > stuck_s * 1e3) { c->base = c->level; c->since = 0; continue; }
        on |= 1 << s->ch[j];
    }
    return on;
}

/* ---- output */
static void serve(chan* c) {
    int one = 1;
    struct sockaddr_in a = {.sin_family = AF_INET, .sin_port = htons((uint16_t)c->port)};
    a.sin_addr.s_addr = htonl(INADDR_LOOPBACK);
    c->listener = socket(AF_INET, SOCK_STREAM | SOCK_NONBLOCK, 0);
    setsockopt(c->listener, SOL_SOCKET, SO_REUSEADDR, &one, sizeof one);
    if (bind(c->listener, (struct sockaddr*)&a, sizeof a) || listen(c->listener, 1)) {
        fprintf(stderr, "tuner: port %d: %s\n", c->port, strerror(errno));
        exit(3);
    }
    c->client = -1;
}

static void send_out(chan* c, const int16_t* d, int n) {
    int f = accept4(c->listener, NULL, NULL, SOCK_NONBLOCK);
    if (f >= 0) {
        int size = 1 << 20;
        setsockopt(f, SOL_SOCKET, SO_SNDBUF, &size, sizeof size);
        if (c->client >= 0) close(c->client);
        c->client = f;
    }
    if (c->client < 0 || n <= 0) return;
    const char* p = (const char*)d;
    size_t left = (size_t)n * 4;
    while (left) {
        ssize_t w = send(c->client, p, left, MSG_NOSIGNAL);
        if (w > 0) { p += w; left -= (size_t)w; continue; }
        if (w < 0 && errno == EAGAIN && ((size_t)n * 4 - left) % 4 == 0) return; /* decoder is behind: drop, stay aligned */
        if (w < 0 && errno == EAGAIN) { usleep(1000); continue; }
        close(c->client);
        c->client = -1;
        return;
    }
}

static void trail_off(stop_t* s) { /* a little quiet noise, so a decoder left mid-signal closes its call */
    static int16_t z[OUT / 2 * 2];
    for (int k = 0; k < OUT; k++) z[k] = (int16_t)(rand() % 41 - 20);
    for (int j = 0; j < s->n; j++) send_out(&C[s->ch[j]], z, OUT / 2);
}

static void status(int cur, int holding, double cycle) {
    printf("{\"stop\":%d,\"holding\":%s,\"cycle_ms\":%.0f,\"dropped\":%lu,\"levels\":[", cur, holding ? "true" : "false", cycle, dropped);
    for (int k = 0; k < nc; k++) printf("%s%.1f", k ? "," : "", C[k].level);
    printf("],\"stuck\":[");
    for (int k = 0; k < nc; k++) printf("%s%d", k ? "," : "", C[k].base > 0);
    printf("]}\n");
    fflush(stdout);
}

/* ---- the radio */
#ifndef SIM
static rtlsdr_dev_t* dev;
static void on_iq(unsigned char* b, uint32_t n, void* u) {
    (void)u;
    for (uint32_t k = 0; k + QB <= n; k += QB) q_put(b + k);
}
static void* usb(void* u) {
    (void)u;
    if (rtlsdr_read_async(dev, on_iq, NULL, 4, QB) < 0 || !quit) failed = 1;
    failed = 1;
    pthread_cond_signal(&qc);
    return NULL;
}
static void radio_open(void) {
    int i = rtlsdr_get_index_by_serial(device);
    if (i < 0 || (strlen(device) < 3 && atoi(device) < (int)rtlsdr_get_device_count())) i = atoi(device);
    if ((int)rtlsdr_get_device_count() <= i) { fprintf(stderr, "tuner: No supported devices found\n"); exit(2); }
    if (rtlsdr_open(&dev, (uint32_t)i) < 0) { fprintf(stderr, "tuner: cannot open the RTL-SDR (usb_claim_interface or permission)\n"); exit(2); }
    if (rtlsdr_set_sample_rate(dev, (uint32_t)rate) < 0) { fprintf(stderr, "tuner: sample rate refused\n"); exit(2); }
    if (ppm) rtlsdr_set_freq_correction(dev, ppm);
    if (!gain) {
        rtlsdr_set_tuner_gain_mode(dev, 0);
    } else {
        int g[64], n = rtlsdr_get_tuner_gains(dev, g), best = 0;
        for (int k = 1; k < n && k < 64; k++) if (abs(g[k] - gain * 10) < abs(g[best] - gain * 10)) best = k;
        rtlsdr_set_tuner_gain_mode(dev, 1);
        if (n > 0) rtlsdr_set_tuner_gain(dev, g[best]);
    }
    rtlsdr_set_bias_tee(dev, bias);
    rtlsdr_reset_buffer(dev);
}
static void radio_start(void) { pthread_t t; pthread_create(&t, NULL, usb, NULL); }
static void radio_tune(double f) { if (rtlsdr_set_center_freq(dev, (uint32_t)f) < 0) fprintf(stderr, "tuner: retune failed\n"); }
static void radio_close(void) { rtlsdr_cancel_async(dev); usleep(200000); if (bias) rtlsdr_set_bias_tee(dev, 0); rtlsdr_close(dev); }
#else
#include "tuner_sim.h"
#endif

int main(int argc, char** argv) {
    int o;
    while ((o = getopt(argc, argv, "d:s:g:p:b:m:w:q:x:c:t:")) != -1) {
        switch (o) {
        case 'd': device = optarg; break;
        case 's': rate = atoi(optarg); break;
        case 'g': gain = atoi(optarg); break;
        case 'p': ppm = atoi(optarg); break;
        case 'b': bias = atoi(optarg); break;
        case 'm': margin = (float)atof(optarg); break;
        case 'w': hang_ms = atoi(optarg); break;
        case 'q': prio_ms = atoi(optarg); break;
        case 'x': stuck_s = atoi(optarg); break;
        case 'c':
            if (nc >= MAXC || sscanf(optarg, "%d:%lf:%d", &C[nc].port, &C[nc].freq, &C[nc].priority) != 3) return 1;
            nc++;
            break;
        case 't': {
            if (ns >= MAXC) return 1;
            char* p = strchr(optarg, ':');
            if (!p) return 1;
            S[ns].center = atof(optarg);
            for (p = strtok(p + 1, ","); p; p = strtok(NULL, ",")) {
                int k = atoi(p);
                if (k < 0 || k >= MAXC || S[ns].n >= MAXC) return 1;
                S[ns].ch[S[ns].n++] = k;
            }
            ns++;
            break;
        }
        default: return 1;
        }
    }
    M1 = rate / MID;
    if (!nc || !ns || M1 < 2 || M1 * MID != rate) { fprintf(stderr, "tuner: bad arguments\n"); return 1; }
    signal(SIGTERM, on_signal);
    signal(SIGINT, on_signal);
    lowpass(t2, N2, 15000.0 / MID);
    for (int k = 0; k < FFTN; k++) win[k] = (float)(0.5 - 0.5 * cos(2 * M_PI * k / FFTN));
    for (int k = 0; k < FFTN / 2; k++) { twr[k] = (float)cos(-2 * M_PI * k / FFTN); twi[k] = (float)sin(-2 * M_PI * k / FFTN); }
    for (int s = 0; s < ns; s++)
        for (int j = 0; j < S[s].n; j++) {
            chan* c = &C[S[s].ch[j]];
            if (S[s].ch[j] >= nc) return 1;
            c->stop = s;
            S[s].priority |= c->priority;
            chan_setup(c, S[s].center);
        }
    for (int k = 0; k < nc; k++) serve(&C[k]);
    radio_open();
    radio_tune(S[0].center);
    radio_start();

    int cur = 0, holding = ns == 1, back = -1, nprio = -1, turn = 0, held = 0;
    for (int s = 0; s < ns; s++) if (S[s].priority && nprio < 0) nprio = s;
    double tuned = now_ms(), heard = tuned, said = 0, visited = tuned, cycle = 0, checked = tuned;
    const int settle_ms = 20;
    static uint8_t raw[QB];
    static float xr[QB / 2], xi[QB / 2];
    static int16_t out[QB];
    long skip = 0;
    psd_reset();
    for (int j = 0; j < S[cur].n; j++) chan_reset(&C[S[cur].ch[j]]);

    while (!quit) {
        if (!q_get(raw)) {
            if (quit) break;
            fprintf(stderr, "tuner: the RTL-SDR stopped sending data\n");
            return 4;
        }
        const int n = QB / 2;
        if (skip > 0) { skip -= n; continue; }
        for (int k = 0; k < n; k++) { xr[k] = (raw[2 * k] - 127.4f) / 128; xi[k] = (raw[2 * k + 1] - 127.4f) / 128; }
        stop_t* s = &S[cur];
        for (int j = 0; j < s->n; j++) {
            chan* c = &C[s->ch[j]];
            int m = chan_run(c, xr, xi, n, out);
            if (holding) {
                send_out(c, out, m);
            } else if (c->nheld + m <= HOLDBUF) {
                memcpy(c->held + 2 * c->nheld, out, (size_t)m * 4);
                c->nheld += m;
            }
        }
        psd_add(xr, xi, n);
        if (psdn < FFTAVG) continue;
        double t = now_ms();
        int on = measure(s, t);
        psd_reset();
        if (ns == 1) {
            if (t - said > 500) { status(0, on != 0, 0); said = t; }
            continue;
        }
        if (on) heard = t;
        if (!holding && on) { /* found something: hand over everything received since the hop */
            if (back >= 0) { trail_off(&S[back]); back = -1; }
            holding = held = 1;
            checked = t;
            for (int j = 0; j < s->n; j++) { chan* c = &C[s->ch[j]]; send_out(c, c->held, c->nheld); c->nheld = 0; }
            status(cur, 1, cycle);
            said = t;
            continue;
        }
        int next = -1;
        if (holding) {
            if (t - heard > hang_ms) {
                holding = 0;
                next = -2;
            } else if (prio_ms > 0 && nprio >= 0 && !s->priority && t - checked > prio_ms) {
                back = cur; /* look at the priority stop, then come straight back unless it is busy */
                holding = 0;
                next = nprio;
            }
        } else if (back >= 0) {
            next = back;
        } else {
            next = -2;
        }
        if (t - said > 500) { status(cur, holding, cycle); said = t; }
        if (next == -1) continue;
        if (next == -2) { /* the priority stop is visited between every other stop */
            if (nprio >= 0 && cur != nprio) {
                next = nprio;
            } else {
                do turn = (turn + 1) % ns; while (turn == nprio && ns > 1);
                next = turn;
                if (!held) cycle = cycle ? cycle * .8 + (t - visited) * .2 : t - visited; /* laps with no call in them */
                held = 0;
                visited = t;
            }
        }
        int returning = back >= 0 && next == back;
        radio_tune(S[next].center);
        q_flush();
        skip = (long)rate / 1000 * settle_ms;
        cur = next;
        tuned = now_ms();
        psd_reset();
        for (int j = 0; j < S[cur].n; j++) chan_reset(&C[S[cur].ch[j]]);
        if (returning) { holding = 1; back = -1; checked = heard = tuned; }
    }
    radio_close();
    return 0;
}
