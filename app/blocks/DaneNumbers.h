#pragma once
// dane::numbers - Dane's number rules (2026-12-17), one place for every readout the DAW shows and every attached slider.
//
// Dane approved, after a survey of 73 plug-ins from ~25 companies (AIM Benchmark research/number-standards 2026-12-17):
//   about 3 digits (0.10 ms, 6.7 ms, 16 ms; 49.6 Hz, 391 Hz; 3.5:1, 17:1; Q 0.48, 9.15),
//   ms -> s from 1000 ms (delay times may stay ms), Hz -> kHz from 1000 Hz (6.0 kHz, 20 kHz),
//   whole % from 10 % (60 %, 6.9 %), dB one decimal with "+" on positive gains (+6.0 dB, -24.0 dB, 0.0 dB),
//   never "minus zero", every number carries its unit, a ratio reads 4:1.
//
// dane::TidyFloat is a juce::AudioParameterFloat with the same constructors. It keeps the parameter's own text function (or
// JUCE's default) and tidies what it returns; typing "1.35 s" or "6 kHz" in the DAW still works. ONLY the text changes:
// value, range, ID, default, steps and saved state are untouched, so sound and old sessions are bit-identical.
#include <juce_audio_processors/juce_audio_processors.h>
#include <cmath>

namespace dane::numbers
{
using juce::String;

enum class Unit { none, ms, s, hz, khz, db, lufs, pct, frac, ratio, q, plain };   // frac: a 0..1 mix shown as 0..100 %

inline String fixed (double v, int places, int cap = 9)
{
    places = juce::jmin (places, juce::jmax (0, cap));
    // JUCE's String (v, 0) means "as many decimals as needed" (6.94462): whole numbers are rounded here instead
    String t = places > 0 ? String (v, places) : String ((juce::int64) std::llround (v));
    if (t.startsWithChar ('-') && t.removeCharacters ("-0.").isEmpty()) t = t.substring (1);   // never "minus zero"
    return t;
}

// "6.7", "16", "0.10": about 3 digits
inline String sig3 (double v, int cap = 9)
{
    const double a = std::abs (v);
    if (a == 0.0) return "0";
    if (a >= 100.0) return fixed (v, 0, cap);
    if (a >= 10.0) return fixed (v, 1, cap);
    if (a >= 0.1) return fixed (v, 2, cap);
    return fixed (v, 3, cap);
}

inline String fmtSeconds (double s, int cap = 9) { const double a = std::abs (s); return fixed (s, a >= 100.0 ? 0 : a >= 10.0 ? 1 : 2, cap) + " s"; }
inline String fmtMs (double ms, bool delayTime, int cap = 9)
{
    const double a = std::abs (ms);
    if (a >= 1000.0 && ! delayTime) return fmtSeconds (ms / 1000.0);
    return fixed (ms, a < 1.0 ? 2 : a < 10.0 ? 1 : 0, cap) + " ms";
}
inline String fmtHz (double hz, int cap = 9)
{
    const double a = std::abs (hz);
    if (a >= 1000.0)
    {
        const double k = hz / 1000.0;
        String t = fixed (k, 1);
        if (std::abs (k) >= 10.0 && t.endsWith (".0")) t = t.dropLastCharacters (2);
        return t + " kHz";
    }
    return fixed (hz, a < 10.0 ? 2 : a < 100.0 ? 1 : 0, cap) + " Hz";
}
inline String fmtDb (double db, bool plus)
{
    if (! std::isfinite (db) || db <= -200.0) return "-inf dB";
    String t = fixed (db, 1);
    if (plus && db >= 0.05) t = "+" + t;
    return t + " dB";
}
inline String fmtLufs (double lufs, bool plus = false)
{
    if (! std::isfinite (lufs) || lufs <= -200.0) return "-inf LUFS";
    String t = fixed (lufs, 1);
    if (plus && lufs >= 0.05) t = "+" + t;
    return t + " LUFS";
}
inline String fmtPct (double p, int cap = 9)
{
    const double a = std::abs (p);
    if (a >= 10.0) return fixed (p, 0) + " %";
    String t = fixed (p, 1, cap);
    if (t.endsWith (".0")) t = t.dropLastCharacters (2);
    return t + " %";
}
inline String fmtRatio (double r, int cap = 9) { return fixed (r, std::abs (r) < 10.0 ? 1 : 0, cap) + ":1"; }

inline bool nameHas (const String& name, const char* words)
{
    juce::StringArray w; w.addTokens (words, "|", "");
    const auto n = name.toLowerCase();
    for (auto& x : w) if (n.contains (x)) return true;
    return false;
}
inline bool isDelayName (const String& n)  { return nameHas (n, "delay|echo|predelay|pre-delay|pre delay|offset|tap "); }
inline bool isPlusName (const String& n)
{
    return nameHas (n, "gain|output|input|boost|level|trim|makeup|make-up|volume|drive| out")
        && ! nameHas (n, "knee|range|depth|reduction|thresh|ceiling");
}

// Reformat every "number unit" token in a readout; words stay as they are.
inline String tidyText (const String& raw, const String& name, Unit bareUnit = Unit::none)
{
    const String t = raw.trim().replace (String::fromUTF8 ("\xe2\x88\x92"), "-");   // a typographic minus (U+2212) is a minus
    if (t.isEmpty()) return raw;
    const bool delay = isDelayName (name), plus = isPlusName (name);

    // a bare number: give it its unit
    const auto bare = t.retainCharacters ("+-0123456789.");
    if (bare == t && t.containsAnyOf ("0123456789"))
    {
        const double v = t.getDoubleValue();
        const int cap = t.containsChar ('.') ? t.fromLastOccurrenceOf (".", false, false).length() : 0;
        switch (bareUnit)
        {
            case Unit::ms:    return fmtMs (v, delay, cap);
            case Unit::s:     return fmtSeconds (v, cap);
            case Unit::hz:    return fmtHz (v, cap);
            case Unit::khz:   return fmtHz (v * 1000.0, cap + 3);
            case Unit::db:    return fmtDb (v, plus);
            case Unit::lufs:  return fmtLufs (v, plus);
            case Unit::pct:   return fmtPct (v, cap);
            case Unit::frac:  return fmtPct (v * 100.0, juce::jmax (0, cap - 2));
            case Unit::ratio: return fmtRatio (v, cap);
            case Unit::q: case Unit::plain: case Unit::none: default: return sig3 (v, cap);
        }
    }

    String out; int i = 0; const int n = t.length();
    while (i < n)
    {
        const auto c = t[i];
        const bool startsNum = juce::CharacterFunctions::isDigit (c)
            || ((c == '-' || c == '+' || c == '.') && i + 1 < n && juce::CharacterFunctions::isDigit (t[i + 1]));
        const bool prevWord = i > 0 && (juce::CharacterFunctions::isLetter (t[i - 1]) || t[i - 1] == '/');
        if (! startsNum || prevWord) { out << c; ++i; continue; }
        int j = i + 1;
        while (j < n && (juce::CharacterFunctions::isDigit (t[j]) || t[j] == '.')) ++j;
        if (j < n && t[j] == '/') { out << t.substring (i, j); i = j; continue; }   // 1/8, 3/16: note values stay
        const auto tok = t.substring (i, j);
        const double v = tok.getDoubleValue();
        const int cap = tok.containsChar ('.') ? tok.fromLastOccurrenceOf (".", false, false).length() : 0;
        int k = j; while (k < n && t[k] == ' ') ++k;
        auto rest = t.substring (k);
        auto word = rest.upToFirstOccurrenceOf (" ", false, false).upToFirstOccurrenceOf ("/", false, false);
        const auto lw = word.toLowerCase();
        String rep; int consumed = 0;
        if (rest.startsWith (":1"))           { rep = fmtRatio (v, cap); consumed = 2; }
        else if (lw == "ms")                  { rep = fmtMs (v, delay, cap); consumed = 2; }
        else if (lw == "s" || lw == "sec")    { rep = fmtSeconds (v, cap); consumed = word.length(); }
        else if (lw == "khz" || lw == "k")    { rep = fmtHz (v * 1000.0, cap + 3); consumed = word.length(); }
        else if (lw == "hz")                  { rep = fmtHz (v, cap); consumed = 2; }
        else if (lw.startsWith ("db") && ! rest.substring (2).trimStart().startsWithIgnoreCase ("/") && lw != "db/oct")
                                              { rep = fmtDb (v, plus && ! t.containsIgnoreCase ("knee")); consumed = 2; }
        else if (lw == "lufs")                { rep = fmtLufs (v, plus); consumed = 4; }
        else if (rest.startsWith ("%"))       { rep = fmtPct (v, cap); consumed = 1; }
        if (rep.isEmpty()) { out << sig3 (v, cap); i = j; continue; }
        out << rep; i = k + consumed;
    }
    return out;
}

// Which unit a bare number means, from the parameter's label, then its name, then its range.
inline Unit guessUnit (const String& label, const String& name, const juce::NormalisableRange<float>& r)
{
    const auto l = label.trim().toLowerCase();
    if (l == "ms") return Unit::ms;
    if (l == "s" || l == "sec") return Unit::s;
    if (l == "hz") return Unit::hz;
    if (l == "khz") return Unit::khz;
    if (l == "db") return Unit::db;
    if (l == "lufs") return Unit::lufs;
    if (l == "%") return Unit::pct;
    if (l == ":1") return Unit::ratio;
    const auto n = " " + name.toLowerCase() + " ";
    if (n.contains (" ms ") || n.contains ("(ms)")) return Unit::ms;
    if (n.contains (" hz ") || n.contains ("(hz)")) return Unit::hz;
    if (n.contains (" db ") || n.contains ("(db)")) return Unit::db;
    if (n.contains (" lufs ") || n.contains ("(lufs)")) return Unit::lufs;
    if (n.contains ("%")) return Unit::pct;
    if (n.contains (" q ") || n.contains ("bandwidth")) return Unit::q;
    if (n.contains ("ratio") && r.start >= 1.0f) return Unit::ratio;
    if ((n.contains ("freq") || n.contains ("cutoff") || n.contains ("crossover") || n.contains ("hipass") || n.contains ("lopass"))
        && r.start >= 5.0f && r.end >= 1000.0f) return Unit::hz;
    if ((n.contains ("attack") || n.contains ("release") || n.contains ("hold") || n.contains ("lookahead")) && r.end >= 5.0f) return Unit::ms;
    if ((n.endsWith (" gain ") || n.contains ("trim") || n.contains ("makeup")) && r.start >= 0.0f && r.end > 10.0f && r.end <= 48.0f) return Unit::db;   // 0..+24 dB gains (a 0..10 dial stays plain)
    if ((n.contains ("gain") || n.contains ("thresh") || n.contains ("output") || n.contains ("input") || n.contains ("ceiling")
         || n.contains ("trim") || n.contains ("makeup")) && r.start < 0.0f && r.end <= 48.0f) return Unit::db;
    if ((n.endsWith (" mix ") || n.endsWith (" blend ") || n.endsWith (" wet ") || n.endsWith (" dry ")) && r.start == 0.0f && r.end == 1.0f) return Unit::frac;
    if ((n.contains ("mix") || n.contains ("amount") || n.contains ("depth") || n.contains ("blend") || n.contains ("width")
         || n.contains ("dry") || n.contains ("wet")) && r.end == 100.0f) return Unit::pct;
    return Unit::plain;
}

// Text typed in the DAW -> a value in the parameter's own unit ("1.35 s" -> 1350 when the parameter is in ms).
inline double parseTyped (const String& typed, bool nativeMs, bool nativeSeconds)
{
    const auto t = typed.trim().toLowerCase();
    double v = t.retainCharacters ("+-0123456789.").getDoubleValue();
    if (t.endsWith ("khz") || (t.endsWith ("k") && ! t.endsWith ("ms"))) v *= 1000.0;
    else if (t.endsWith ("ms")) { if (nativeSeconds) v /= 1000.0; }
    else if ((t.endsWith (" s") || t.endsWith ("s")) && ! t.endsWith ("ms") && nativeMs) v *= 1000.0;
    return v;
}
} // namespace dane::numbers

namespace dane
{
// Same constructors as juce::AudioParameterFloat. The plug-in's own text (its stringFromValue, or JUCE's) is read first, the
// old unit label is joined on, then the number rules tidy it. The label sent to hosts is empty so the unit is never shown twice;
// pages that drew the label read dane::numbers::unitLabel (p). Value, range, ID, default, steps, state: unchanged.
class TidyFloat : public juce::AudioParameterFloat
{
public:
    using Attr = juce::AudioParameterFloatAttributes;

    TidyFloat (const juce::ParameterID& id, const juce::String& name, juce::NormalisableRange<float> r, float def, const Attr& a = {})
        : juce::AudioParameterFloat (id, name, r, def, a), toText (a.getStringFromValueFunction()), fromText (a.getValueFromStringFunction()) { learn(); }

    // the older JUCE form (label, category, text functions), built the way JUCE builds it
    TidyFloat (const juce::ParameterID& id, const juce::String& name, juce::NormalisableRange<float> r, float def, const juce::String& lab,
               Category cat = AudioProcessorParameter::genericParameter,
               std::function<juce::String (float, int)> s = nullptr, std::function<float (const juce::String&)> v = nullptr)
        : TidyFloat (id, name, r, def, Attr().withLabel (lab).withCategory (cat).withStringFromValueFunction (std::move (s)).withValueFromStringFunction (std::move (v))) {}

    TidyFloat (const juce::ParameterID& id, const juce::String& name, float lo, float hi, float def)
        : TidyFloat (id, name, juce::NormalisableRange<float> (lo, hi, 0.01f), def) {}

    // what juce::AudioParameterFloat::getText returned before (kept for the proof and for pages that want the old text)
    juce::String oldText (float v01, int len) const { return toText (convertFrom0to1 (v01), len); }

    juce::String getText (float v01, int len) const override
    {
        auto raw = oldText (v01, 0).trim();
        if (label.isNotEmpty() && raw.isNotEmpty() && raw.retainCharacters ("+-0123456789.") == raw)
            raw = raw + (label == "%" ? "" : " ") + label;
        auto t = dane::numbers::tidyText (raw, getName (128), bareUnit);
        return len > 0 ? t.substring (0, len) : t;
    }
    juce::String getLabel() const override { return {}; }   // the unit is in the text now: never shown twice
    const juce::String& unitLabel() const noexcept { return label; }

    float getValueForText (const juce::String& text) const override
    {
        const auto t = text.trim().toLowerCase();
        const double n = t.retainCharacters ("+-0123456789.").getDoubleValue();
        const bool num = t.containsAnyOf ("0123456789");
        double v = n; bool convert = false;
        if (num && (t.endsWith ("khz") || (t.endsWith ("k") && ! t.endsWith ("ms")))) { v = nativeKHz ? n : n * 1000.0; convert = true; }
        else if (num && nativeMs && t.endsWith ("s") && ! t.endsWith ("ms"))           { v = n * 1000.0; convert = true; }
        else if (num && nativeSeconds && t.endsWith ("ms"))                           { v = n / 1000.0; convert = true; }
        if (! convert && num && bareUnit == dane::numbers::Unit::frac) { v = n / 100.0; convert = true; }   // "30" or "30 %" = 0.30
        if (! convert) return convertTo0to1 (fromText (text));
        return convertTo0to1 ((float) v);
    }

private:
    std::function<juce::String (float, int)> toText;
    std::function<float (const juce::String&)> fromText;
    juce::String label;
    dane::numbers::Unit bareUnit = dane::numbers::Unit::none;
    bool nativeMs = false, nativeSeconds = false, nativeKHz = false;

    void learn()
    {
        if (toText == nullptr)   // JUCE's own default, copied from juce_AudioParameterFloat.cpp (JUCE 8)
        {
            int places = 7;
            if (! juce::approximatelyEqual (range.interval, 0.0f))
            {
                if (juce::approximatelyEqual (std::abs (range.interval - std::floor (range.interval)), 0.0f)) places = 0;
                else
                {
                    auto v = std::abs (juce::roundToInt (range.interval * std::pow (10, places)));
                    while ((v % 10) == 0 && places > 0) { --places; v /= 10; }
                }
            }
            toText = [places] (float v, int length) { juce::String t (v, places); return length > 0 ? t.substring (0, length) : t; };
        }
        if (fromText == nullptr) fromText = [] (const juce::String& t) { return t.getFloatValue(); };
        label = juce::AudioParameterFloat::getLabel().trim();
        bareUnit = dane::numbers::guessUnit (label, getName (128), range);
        auto txt = (oldText (0.5f, 0) + " " + label).trim().toLowerCase();
        nativeKHz = txt.endsWith ("khz") || bareUnit == dane::numbers::Unit::khz;
        nativeMs = ! nativeKHz && (txt.endsWith ("ms") || bareUnit == dane::numbers::Unit::ms);
        nativeSeconds = ! nativeMs && ! nativeKHz && (txt.endsWith (" s") || txt.endsWith ("sec") || bareUnit == dane::numbers::Unit::s);
    }
};
} // namespace dane

namespace dane::numbers
{
// The unit a page used to draw from getLabel(): the old label for tidy parameters.
inline juce::String unitLabel (const juce::AudioProcessorParameter& p)
{
    if (auto* t = dynamic_cast<const dane::TidyFloat*> (&p)) return t->unitLabel();
    return p.getLabel();
}
} // namespace dane::numbers
