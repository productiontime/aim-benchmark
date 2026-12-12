// C entry point so the bench (Python, ctypes) runs exactly the BenchBlocks.h code. Build: see blocks/build.sh.
// Layout: one int type per block, 16 doubles of parameters per block, plus one shared "extra" array (coefficients,
// tables, FIR taps) addressed by offset/count inside the parameters. Signal is processed in place, 512-sample blocks.
#include "BenchBlocks.h"
#include <memory>
#include <variant>
using namespace benchblocks;

using Any = std::variant<Gain, Delay, Polarity, Filter, Saturate, Tanh, Comp, Gate, Fir>;

extern "C" int bb_process (int nBlocks, const int* types, const double* p16, const double* extra, int nExtra,
                           double sr, int n, double* L, double* R)
{
    std::vector<Any> chain;
    for (int b = 0; b < nBlocks; ++b)
    {
        const double* p = p16 + 16 * b;
        switch (types[b])
        {
            case 0: { Gain g; g.db = p[0]; chain.emplace_back (g); } break;
            case 1: { Delay d; d.samples = p[0]; chain.emplace_back (d); } break;
            case 2: { Polarity q; q.left = p[0] != 0; q.right = p[1] != 0; chain.emplace_back (q); } break;
            case 3: { Filter f; f.kind = (FilterKind) (int) p[0]; f.freq = p[1]; f.gainDb = p[2]; f.q = p[3]; f.order = (int) p[4]; chain.emplace_back (f); } break;
            case 4:
            {
                Saturate s; s.driveDb = p[0]; s.refDbfs = p[1]; s.mix = p[2]; s.outDb = p[3]; s.tracking = p[4] != 0; s.holdMs = p[5]; s.releaseMs = p[6];
                const int off = (int) p[7], nl = (int) p[8];
                if (off < 0 || off > nExtra) return -2;
                if (! s.tracking) { if (off + 8 > nExtra) return -2; for (int k = 2; k <= 9; ++k) s.coef[(size_t) k] = extra[off + k - 2]; }
                else
                {
                    if (off + 9 * nl > nExtra || nl < 1) return -2;
                    for (int r = 0; r < nl; ++r) { s.tableLevels.push_back (extra[off + 9 * r]); std::array<double, 10> c {}; for (int k = 2; k <= 9; ++k) c[(size_t) k] = extra[off + 9 * r + k - 1]; s.table.push_back (c); }
                }
                chain.emplace_back (s);
            } break;
            case 5: { Tanh t; t.driveDb = p[0]; t.bias = p[1]; t.mix = p[2]; t.outDb = p[3]; chain.emplace_back (t); } break;
            case 6: { Comp c; c.thresholdDb = p[0]; c.ratio = p[1]; c.kneeDb = p[2]; c.attackMs = p[3]; c.releaseMs = p[4]; c.makeupDb = p[5]; c.mix = p[6];
                      c.rms = p[7] != 0; c.rmsMs = p[8]; c.link = p[9]; c.scHpHz = p[10]; chain.emplace_back (c); } break;
            case 7: { Gate g; g.thresholdDb = p[0]; g.rangeDb = p[1]; g.attackMs = p[2]; g.holdMs = p[3]; g.releaseMs = p[4]; g.hysteresisDb = p[5]; g.ratio = p[6];
                      g.detectMs = p[7]; g.scHpHz = p[8]; g.scLpHz = p[9]; g.link = p[10]; chain.emplace_back (g); } break;
            case 8: { Fir f; const int off = (int) p[0], nt = (int) p[1]; if (off < 0 || off + nt > nExtra || nt < 1) return -2; f.taps.assign (extra + off, extra + off + nt); chain.emplace_back (f); } break;
            default: return -1;
        }
    }
    for (auto& b : chain) std::visit ([sr] (auto& x) { x.prepare (sr); }, b);
    for (int o = 0; o < n; o += 512)
    {
        const int m = std::min (512, n - o);
        for (auto& b : chain) std::visit ([&] (auto& x) { x.process (L + o, R + o, m); }, b);
    }
    return 0;
}
