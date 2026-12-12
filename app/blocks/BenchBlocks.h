// BenchBlocks.h - Measure Bench 0.2.0 correction blocks (Claude, 2026-11-28).
// The same code runs inside the bench (through blocks_c.cpp) and can be dropped into a JUCE plug-in, so a fix the
// bench found sounds the same in the plug-in. Header-only, no JUCE, no allocation in process(), double precision.
//
// Blocks: Gain, Delay (fractional), Polarity, Biquad (bell, shelves, HP/LP 1st..8th order Butterworth, notch,
// band-pass, allpass 1st/2nd), Saturate (Chebyshev, adds H2..H9 at exact dBc at a reference level, or level-tracking
// from a table), Tanh (asymmetric drive), Comp (feed-forward, peak/RMS, knee, attack/release, link, side-chain HP),
// Gate (threshold, range, attack, hold, release, hysteresis, expander ratio, side-chain filters), Fir (any taps).
// Every block takes stereo (L, R) in place. prepare(sr) before process; reset() clears state.
#pragma once
#include <array>
#include <cmath>
#include <vector>
#include <algorithm>

namespace benchblocks
{
static constexpr double pi = 3.14159265358979323846;
inline double dbToGain (double db) { return std::pow (10.0, db / 20.0); }
inline double gainToDb (double g)  { return 20.0 * std::log10 (std::max (g, 1.0e-30)); }

struct Biquad
{
    double b0 = 1, b1 = 0, b2 = 0, a1 = 0, a2 = 0; double z1[2] {}, z2[2] {};
    void reset() { z1[0] = z1[1] = z2[0] = z2[1] = 0; }
    inline double tick (int c, double x) { const double y = b0 * x + z1[c]; z1[c] = b1 * x - a1 * y + z2[c]; z2[c] = b2 * x - a2 * y; return y; }
    void set (double B0, double B1, double B2, double A0, double A1, double A2) { b0 = B0 / A0; b1 = B1 / A0; b2 = B2 / A0; a1 = A1 / A0; a2 = A2 / A0; }
};

enum class FilterKind { Bell = 0, LowShelf, HighShelf, HighPass, LowPass, Notch, AllPass2, BandPass, AllPass1 };

// RBJ cookbook. HighPass/LowPass with order 1..8 are Butterworth cascades (order 1 = 6 dB/oct one-pole).
struct Filter
{
    FilterKind kind = FilterKind::Bell; double freq = 1000, gainDb = 0, q = 0.7071; int order = 2;
    std::vector<Biquad> stages;
    void prepare (double sr)
    {
        stages.clear();
        const double f = std::clamp (freq, 1.0, 0.49 * sr), w = 2 * pi * f / sr, cw = std::cos (w), sw = std::sin (w);
        const double A = std::pow (10.0, gainDb / 40.0);
        auto rbj = [&] (FilterKind k, double Q)
        {
            Biquad b; const double al = sw / (2 * Q);
            switch (k)
            {
                case FilterKind::Bell:     b.set (1 + al * A, -2 * cw, 1 - al * A, 1 + al / A, -2 * cw, 1 - al / A); break;
                case FilterKind::LowShelf: { const double s = 2 * std::sqrt (A) * al;
                    b.set (A * ((A + 1) - (A - 1) * cw + s), 2 * A * ((A - 1) - (A + 1) * cw), A * ((A + 1) - (A - 1) * cw - s),
                           (A + 1) + (A - 1) * cw + s, -2 * ((A - 1) + (A + 1) * cw), (A + 1) + (A - 1) * cw - s); } break;
                case FilterKind::HighShelf: { const double s = 2 * std::sqrt (A) * al;
                    b.set (A * ((A + 1) + (A - 1) * cw + s), -2 * A * ((A - 1) + (A + 1) * cw), A * ((A + 1) + (A - 1) * cw - s),
                           (A + 1) - (A - 1) * cw + s, 2 * ((A - 1) - (A + 1) * cw), (A + 1) - (A - 1) * cw - s); } break;
                case FilterKind::HighPass: b.set ((1 + cw) / 2, -(1 + cw), (1 + cw) / 2, 1 + al, -2 * cw, 1 - al); break;
                case FilterKind::LowPass:  b.set ((1 - cw) / 2, 1 - cw, (1 - cw) / 2, 1 + al, -2 * cw, 1 - al); break;
                case FilterKind::Notch:    b.set (1, -2 * cw, 1, 1 + al, -2 * cw, 1 - al); break;
                case FilterKind::AllPass2: b.set (1 - al, -2 * cw, 1 + al, 1 + al, -2 * cw, 1 - al); break;
                case FilterKind::BandPass: b.set (al, 0, -al, 1 + al, -2 * cw, 1 - al); break;
                default: break;
            }
            return b;
        };
        auto onePole = [&] (bool high)
        {
            const double k = std::tan (pi * f / sr); Biquad b;
            if (high) b.set (1, -1, 0, 1 + k, k - 1, 0); else b.set (k, k, 0, 1 + k, k - 1, 0);
            return b;
        };
        if (kind == FilterKind::AllPass1)
        {
            const double k = std::tan (pi * f / sr), c = (k - 1) / (k + 1); Biquad b; b.set (c, 1, 0, 1, c, 0); stages.push_back (b);
        }
        else if (kind == FilterKind::HighPass || kind == FilterKind::LowPass)
        {
            const int n = std::clamp (order, 1, 8); const bool high = kind == FilterKind::HighPass;
            if (n % 2 == 1) stages.push_back (onePole (high));
            for (int k = 0; k < n / 2; ++k)   // Butterworth pole pairs; for order 2 the user Q is used
            {
                const double theta = n % 2 == 0 ? pi * (2.0 * k + 1.0) / (2.0 * n) : pi * (k + 1.0) / n;
                stages.push_back (rbj (kind, n == 2 ? q : 1.0 / (2.0 * std::cos (theta))));
            }
        }
        else stages.push_back (rbj (kind, q));
    }
    void reset() { for (auto& s : stages) s.reset(); }
    void process (double* L, double* R, int n) { for (auto& s : stages) for (int i = 0; i < n; ++i) { L[i] = s.tick (0, L[i]); R[i] = s.tick (1, R[i]); } }
};

struct Gain { double db = 0; void prepare (double) {} void reset() {} void process (double* L, double* R, int n) const { const double g = dbToGain (db); for (int i = 0; i < n; ++i) { L[i] *= g; R[i] *= g; } } };
struct Polarity { bool left = true, right = true; void prepare (double) {} void reset() {} void process (double* L, double* R, int n) const { for (int i = 0; i < n; ++i) { if (left) L[i] = -L[i]; if (right) R[i] = -R[i]; } } };

// Fractional delay: integer ring buffer + a 1st-order Thiran allpass for the fraction (flat level at every frequency;
// the fraction is exact at low frequencies and drifts slightly near the top). Max 1 s.
struct Delay
{
    double samples = 0; std::vector<double> buf[2]; int w = 0, size = 0; double x1[2] {}, y1[2] {};
    void prepare (double sr) { size = (int) sr + 8; for (auto& b : buf) b.assign ((size_t) size, 0.0); reset(); }
    void reset() { for (auto& b : buf) std::fill (b.begin(), b.end(), 0.0); w = 0; x1[0] = x1[1] = y1[0] = y1[1] = 0; }
    static void split (double d, int& whole, double& a) { d = std::max (d, 0.0); whole = d < 0.5 ? 0 : (int) std::floor (d - 0.5); const double D = d - whole; a = (1 - D) / (1 + D); }
    void process (double* L, double* R, int n)
    {
        int di; double a; split (std::min (samples, (double) size - 8), di, a); double* io[2] = { L, R };
        for (int i = 0; i < n; ++i)
        {
            for (int c = 0; c < 2; ++c)
            {
                buf[c][(size_t) w] = io[c][i]; const double x = buf[c][(size_t) ((w - di + size) % size)];
                const double y = a * x + x1[c] - a * y1[c]; x1[c] = x; y1[c] = y; io[c][i] = y;
            }
            w = (w + 1) % size;
        }
    }
};

// Chebyshev saturator. At the reference amplitude a sine gets exactly coef[k] (re the fundamental) at harmonic k.
// tracking = false: static curve, harmonics fall off below the reference level like a polynomial.
// tracking = true : the input is normalised by a held peak follower and the coefficients come from a table indexed
//                   by level (dBFS peak), so each level gets its own harmonics (like a measured profile).
struct Saturate
{
    double driveDb = 0, refDbfs = -1, mix = 1, outDb = 0; bool tracking = false; double holdMs = 60, releaseMs = 150;
    std::array<double, 10> coef {};                                    // index = harmonic (2..9), signed linear re fundamental
    std::vector<double> tableLevels; std::vector<std::array<double, 10>> table;   // tracking mode
    double sr = 48000, env[2] {}; int hold[2] {};
    void prepare (double s) { sr = s; reset(); }
    void reset() { env[0] = env[1] = 0; hold[0] = hold[1] = 0; }
    static double cheb (const std::array<double, 10>& c, double u)
    {
        double t0 = 1, t1 = u, y = u, y0 = 0; double rest0 = 1, rest1 = 0;   // T_k(u) and T_k(0)
        for (int k = 2; k <= 9; ++k)
        {
            const double t2 = 2 * u * t1 - t0, r2 = -rest0;  // T_k(0): 1,0,-1,0,1...
            y += c[(size_t) k] * t2; y0 += c[(size_t) k] * r2; t0 = t1; t1 = t2; const double tmp = rest1; rest1 = r2; rest0 = tmp;
        }
        return y - y0;
    }
    std::array<double, 10> coefAt (double levelDb) const
    {
        if (table.empty()) return coef;
        if (levelDb <= tableLevels.front()) return table.front();
        if (levelDb >= tableLevels.back()) return table.back();
        size_t i = 0; while (i + 1 < tableLevels.size() && tableLevels[i + 1] < levelDb) ++i;
        const double t = (levelDb - tableLevels[i]) / (tableLevels[i + 1] - tableLevels[i]); std::array<double, 10> c {};
        for (size_t k = 0; k < 10; ++k) c[k] = table[i][k] * (1 - t) + table[i + 1][k] * t;
        return c;
    }
    void process (double* L, double* R, int n)
    {
        const double drive = dbToGain (driveDb), aref = dbToGain (refDbfs), og = dbToGain (outDb);
        const int holdN = (int) (holdMs * 1e-3 * sr); const double rel = std::exp (-1.0 / (releaseMs * 1e-3 * sr));
        double* io[2] = { L, R };
        for (int c = 0; c < 2; ++c)
            for (int i = 0; i < n; ++i)
            {
                const double x = io[c][i] * drive; double y;
                if (! tracking)
                {
                    double u = x / aref; const double a = std::abs (u);
                    if (a > 1) u = (u > 0 ? 1 : -1) * (1 + std::tanh (a - 1) * 0.25);
                    y = cheb (coef, u) * aref;
                }
                else
                {
                    const double a = std::abs (x);
                    if (a >= env[c]) { env[c] = a; hold[c] = holdN; } else if (hold[c] > 0) --hold[c]; else env[c] *= rel;
                    if (env[c] < 1e-7) y = x;
                    else { const double u = std::clamp (x / env[c], -1.0, 1.0); y = cheb (coefAt (gainToDb (env[c])), u) * env[c]; }
                }
                io[c][i] = og * ((1 - mix) * io[c][i] + mix * y / drive);
            }
    }
};

// Asymmetric tanh drive: bias adds even harmonics. Output trimmed back to unity small-signal gain.
struct Tanh
{
    double driveDb = 0, bias = 0, mix = 1, outDb = 0;
    void prepare (double) {} void reset() {}
    void process (double* L, double* R, int n) const
    {
        const double g = dbToGain (driveDb), og = dbToGain (outDb), off = std::tanh (bias), slope = 1 - off * off;
        for (int i = 0; i < n; ++i)
            for (double* v : { &L[i], &R[i] }) { const double y = (std::tanh (g * *v + bias) - off) / (g * slope); *v = og * ((1 - mix) * *v + mix * y); }
    }
};

struct Comp
{
    double thresholdDb = -18, ratio = 4, kneeDb = 6, attackMs = 10, releaseMs = 150, makeupDb = 0, mix = 1;
    bool rms = false; double rmsMs = 10, link = 1, scHpHz = 0;
    double sr = 48000, ms[2] {}, gr[2] {}; Filter sc;
    void prepare (double s) { sr = s; sc.kind = FilterKind::HighPass; sc.freq = std::max (scHpHz, 1.0); sc.order = 2; sc.q = 0.7071; sc.prepare (s); reset(); }
    void reset() { ms[0] = ms[1] = gr[0] = gr[1] = 0; sc.reset(); }
    double curve (double x) const   // gain reduction (dB, <= 0) for detector level x dB
    {
        const double over = x - thresholdDb, s = 1.0 / std::max (ratio, 1.0) - 1.0;
        if (kneeDb > 0 && 2 * std::abs (over) <= kneeDb) return s * (over + kneeDb / 2) * (over + kneeDb / 2) / (2 * kneeDb);
        return over > 0 ? s * over : 0.0;
    }
    void process (double* L, double* R, int n)
    {
        const double at = std::exp (-1.0 / (std::max (attackMs, 0.01) * 1e-3 * sr)), rt = std::exp (-1.0 / (std::max (releaseMs, 0.01) * 1e-3 * sr));
        const double rc = std::exp (-1.0 / (std::max (rmsMs, 0.01) * 1e-3 * sr)), mk = dbToGain (makeupDb);
        for (int i = 0; i < n; ++i)
        {
            double d[2] = { L[i], R[i] };
            if (scHpHz > 0) { d[0] = sc.stages[0].tick (0, d[0]); d[1] = sc.stages[0].tick (1, d[1]); }
            double lv[2];
            for (int c = 0; c < 2; ++c)
            {
                if (rms) { ms[c] = rc * ms[c] + (1 - rc) * d[c] * d[c]; lv[c] = 10 * std::log10 (std::max (ms[c] * 2, 1e-30)); }
                else lv[c] = gainToDb (std::abs (d[c]));
            }
            const double mx = std::max (lv[0], lv[1]); double g[2];
            for (int c = 0; c < 2; ++c)
            {
                const double target = curve ((1 - link) * lv[c] + link * mx);
                const double k = target < gr[c] ? at : rt; gr[c] = k * gr[c] + (1 - k) * target; g[c] = dbToGain (gr[c]) * mk;
            }
            L[i] = (1 - mix) * L[i] + mix * L[i] * g[0]; R[i] = (1 - mix) * R[i] + mix * R[i] * g[1];
        }
    }
};

struct Gate
{
    double thresholdDb = -40, rangeDb = 80, attackMs = 0.5, holdMs = 20, releaseMs = 100, hysteresisDb = 3, ratio = 1000;
    double detectMs = 1, scHpHz = 0, scLpHz = 0, link = 1;
    double sr = 48000, ms[2] {}, g[2] {}; int holdLeft[2] {}; bool open[2] {}; Filter hp, lp;
    void prepare (double s)
    {
        sr = s; hp.kind = FilterKind::HighPass; hp.freq = std::max (scHpHz, 1.0); hp.order = 2; hp.prepare (s);
        lp.kind = FilterKind::LowPass; lp.freq = scLpHz > 0 ? scLpHz : 0.45 * s; lp.order = 2; lp.prepare (s); reset();
    }
    void reset() { for (int c = 0; c < 2; ++c) { ms[c] = 0; g[c] = -rangeDb; holdLeft[c] = 0; open[c] = false; } hp.reset(); lp.reset(); }
    void process (double* L, double* R, int n)
    {
        const double at = std::exp (-1.0 / (std::max (attackMs, 0.01) * 1e-3 * sr)), rt = std::exp (-1.0 / (std::max (releaseMs, 0.01) * 1e-3 * sr));
        const double dc = std::exp (-1.0 / (std::max (detectMs, 0.01) * 1e-3 * sr)); const int holdN = (int) (holdMs * 1e-3 * sr);
        for (int i = 0; i < n; ++i)
        {
            double d[2] = { L[i], R[i] };
            for (int c = 0; c < 2; ++c) { if (scHpHz > 0) d[c] = hp.stages[0].tick (c, d[c]); if (scLpHz > 0) d[c] = lp.stages[0].tick (c, d[c]); }
            double lv[2];
            for (int c = 0; c < 2; ++c) { ms[c] = dc * ms[c] + (1 - dc) * d[c] * d[c]; lv[c] = 10 * std::log10 (std::max (ms[c] * 2, 1e-30)); }
            const double mx = std::max (lv[0], lv[1]);
            for (int c = 0; c < 2; ++c)
            {
                const double x = (1 - link) * lv[c] + link * mx;
                if (x >= thresholdDb) { open[c] = true; holdLeft[c] = holdN; }
                else if (x < thresholdDb - hysteresisDb) { if (holdLeft[c] > 0) --holdLeft[c]; else open[c] = false; }
                double target = 0;
                if (! open[c]) target = ratio >= 100 ? -rangeDb : std::max (-rangeDb, (x - thresholdDb) * (ratio - 1));
                const double k = target > g[c] ? at : rt; g[c] = k * g[c] + (1 - k) * target;
            }
            L[i] *= dbToGain (g[0]); R[i] *= dbToGain (g[1]);
        }
    }
};

struct Fir   // plain direct-form FIR (the bench itself applies long FIRs with an FFT; a plug-in would use a convolver)
{
    std::vector<double> taps { 1.0 }; std::vector<double> hist[2]; int w = 0;
    void prepare (double) { reset(); }
    void reset() { for (auto& h : hist) h.assign (taps.size(), 0.0); w = 0; }
    void process (double* L, double* R, int n)
    {
        const int N = (int) taps.size(); double* io[2] = { L, R };
        for (int i = 0; i < n; ++i) { for (int c = 0; c < 2; ++c) { hist[c][(size_t) w] = io[c][i]; double y = 0; for (int k = 0; k < N; ++k) y += taps[(size_t) k] * hist[c][(size_t) ((w - k + N) % N)]; io[c][i] = y; } w = (w + 1) % N; }
    }
};
} // namespace benchblocks
