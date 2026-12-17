// BenchHost 0.1.0 - offline plug-in host for Measure Bench. No audio device is opened.
//
//   BenchHost list   <plugin.vst3|.component>
//   BenchHost save-state <plugin> [options] <out.state>
//   BenchHost render <plugin> [options] <in1.wav> <out1.wav> [<in2.wav> <out2.wav> ...]
//
// Options (before the file pairs):
//   --rate <Hz>         sample rate (default: the first input file's rate; all inputs must match it)
//   --block <n>         block size (default 512)
//   --set <p>=<v>       set a parameter; <p> is an index or a name (case-insensitive), <v> a normalised 0..1 value.
//   --text <p>=<text>   set a parameter by its display text (e.g. Ratio=8), via the plug-in's own text -> value.
//   --state <file>      load a saved plug-in state (binary, as written by getStateInformation) before --set/--text
//
// Each file pair gets a FRESH plug-in instance (no state carried between tests). Inputs are stereo (mono is
// duplicated). Output = same length and channel count as the input. Prints one JSON line per pair on stdout:
//   {"in":..,"out":..,"latency":n,"params":{name:text,...}}
// The bench compensates latency itself (it measures it); the reported number is recorded for comparison.
#include <juce_audio_processors/juce_audio_processors.h>
#include <juce_audio_formats/juce_audio_formats.h>
#include <iostream>
using namespace juce;

static void fail (const String& m) { std::cerr << "BenchHost: " << m << std::endl; std::exit (1); }

struct Setting { String key, value; bool byText; };

static AudioProcessorParameter* findParam (AudioPluginInstance& p, const String& key)
{
    auto& ps = p.getParameters();
    if (key.containsOnly ("0123456789")) { const int i = key.getIntValue(); return isPositiveAndBelow (i, ps.size()) ? ps[i] : nullptr; }
    for (auto* q : ps) if (q->getName (128).equalsIgnoreCase (key)) return q;
    for (auto* q : ps) if (auto* h = dynamic_cast<HostedAudioProcessorParameter*> (q)) if (h->getParameterID().equalsIgnoreCase (key)) return q;
    return nullptr;
}

static std::unique_ptr<AudioPluginInstance> load (AudioPluginFormatManager& fm, const String& path, double rate, int block)
{
    for (auto* f : fm.getFormats())
    {
        if (! f->fileMightContainThisPluginType (path)) continue;
        OwnedArray<PluginDescription> types; f->findAllTypesForFile (types, path);
        if (types.isEmpty()) continue;
        String err; auto p = fm.createPluginInstance (*types[0], rate, block, err);
        if (p != nullptr) return p;
        fail ("could not create " + path + ": " + err);
    }
    fail ("no AU/VST3 plug-in found in " + path);
    return {};
}

static void applySettings (AudioPluginInstance& p, const Array<Setting>& settings)
{
    for (auto& s : settings)
    {
        auto* q = findParam (p, s.key);
        if (q == nullptr) fail ("no parameter '" + s.key + "'");
        const float v = s.byText ? q->getValueForText (s.value) : s.value.getFloatValue();
        q->setValueNotifyingHost (jlimit (0.0f, 1.0f, v));
    }
}

int main (int argc, char** argv)
{
    ScopedJuceInitialiser_GUI gui;
    if (argc < 3) fail ("usage: BenchHost list|render <plugin> ...");
    const String mode (argv[1]), path (argv[2]);
    AudioPluginFormatManager fm;
    fm.addFormat (new VST3PluginFormat());
   #if JUCE_PLUGINHOST_AU
    fm.addFormat (new AudioUnitPluginFormat());
   #endif

    if (mode == "list")
    {
        auto p = load (fm, path, 48000, 512);
        auto* arr = new DynamicObject();
        Array<var> list;
        for (int i = 0; i < p->getParameters().size(); ++i)
        {
            auto* q = p->getParameters()[i];
            DynamicObject::Ptr o = new DynamicObject();
            o->setProperty ("index", i); o->setProperty ("name", q->getName (128));
            o->setProperty ("default", q->getDefaultValue()); o->setProperty ("text", q->getCurrentValueAsText());
            o->setProperty ("steps", q->getNumSteps());
            o->setProperty ("label", q->getLabel());
            Array<var> scale; for (int k = 0; k <= 10; ++k) scale.add (q->getText (k / 10.0f, 64)); o->setProperty ("scale", scale);
            list.add (var (o.get()));
        }
        arr->setProperty ("plugin", p->getName()); arr->setProperty ("latency", p->getLatencySamples());
        arr->setProperty ("parameters", list);
        std::cout << JSON::toString (var (arr), true) << std::endl;
        return 0;
    }
    if (mode == "save-state")
    {
        double rate = 48000; int block = 512; Array<Setting> settings; File outState;
        for (int a = 3; a < argc; ++a)
        {
            const String t (argv[a]);
            auto next = [&] { if (a + 1 >= argc) fail ("missing value after " + t); return String (argv[++a]); };
            if (t == "--rate") rate = next().getDoubleValue();
            else if (t == "--block") block = next().getIntValue();
            else if (t == "--set" || t == "--text")
            {
                const String kv = next();
                if (! kv.contains ("=")) fail ("expected name=value: " + kv);
                settings.add ({ kv.upToFirstOccurrenceOf ("=", false, false), kv.fromFirstOccurrenceOf ("=", false, false), t == "--text" });
            }
            else outState = File (t);
        }
        if (outState == File()) fail ("give output .state file path");
        auto p = load (fm, path, rate, block);
        p->enableAllBuses();
        p->setPlayConfigDetails (2, 2, rate, block);
        p->prepareToPlay (rate, block);
        applySettings (*p, settings);
        MemoryBlock mb;
        p->getStateInformation (mb);
        outState.deleteFile();
        if (! outState.replaceWithData (mb.getData(), mb.getSize())) fail ("could not write state to " + outState.getFullPathName());
        DynamicObject::Ptr pr = new DynamicObject();
        for (auto* q : p->getParameters()) pr->setProperty (q->getName (64), q->getCurrentValueAsText());
        p->releaseResources();
        DynamicObject::Ptr j = new DynamicObject();
        j->setProperty ("plugin", p->getName());
        j->setProperty ("bytes", (int) mb.getSize());
        j->setProperty ("state", outState.getFullPathName());
        j->setProperty ("params", var (pr.get()));
        std::cout << JSON::toString (var (j.get()), true) << std::endl;
        return 0;
    }
    if (mode != "render") fail ("unknown mode " + mode);

    double rate = 0; int block = 512; Array<Setting> settings; File stateFile; StringArray files;
    for (int a = 3; a < argc; ++a)
    {
        const String t (argv[a]);
        auto next = [&] { if (a + 1 >= argc) fail ("missing value after " + t); return String (argv[++a]); };
        if (t == "--rate") rate = next().getDoubleValue();
        else if (t == "--block") block = next().getIntValue();
        else if (t == "--set" || t == "--text")
        {
            const String kv = next();
            if (! kv.contains ("=")) fail ("expected name=value: " + kv);
            settings.add ({ kv.upToFirstOccurrenceOf ("=", false, false), kv.fromFirstOccurrenceOf ("=", false, false), t == "--text" });
        }
        else if (t == "--state") stateFile = File (next());
        else files.add (t);
    }
    if (files.isEmpty() || files.size() % 2 != 0) fail ("give input/output wav pairs");

    AudioFormatManager afm; afm.registerBasicFormats();
    for (int k = 0; k < files.size(); k += 2)
    {
        const File inF (files[k]), outF (files[k + 1]);
        std::unique_ptr<AudioFormatReader> rd (afm.createReaderFor (inF));
        if (rd == nullptr) fail ("cannot read " + inF.getFullPathName());
        if (rate == 0) rate = rd->sampleRate;
        if (rd->sampleRate != rate) fail ("input rate differs from --rate: " + inF.getFileName());
        const int n = (int) rd->lengthInSamples, inCh = (int) rd->numChannels;
        AudioBuffer<float> x (2, n); x.clear();
        AudioBuffer<float> tmp (inCh, n); rd->read (&tmp, 0, n, 0, true, true);
        for (int c = 0; c < 2; ++c) x.copyFrom (c, 0, tmp, jmin (c, inCh - 1), 0, n);

        auto p = load (fm, path, rate, block);
        p->enableAllBuses();
        p->setPlayConfigDetails (2, 2, rate, block);
        if (stateFile.existsAsFile()) { MemoryBlock mb; stateFile.loadFileAsData (mb); p->setStateInformation (mb.getData(), (int) mb.getSize()); }
        applySettings (*p, settings);
        p->setNonRealtime (true);
        p->prepareToPlay (rate, block);
        applySettings (*p, settings);
        p->reset();

        const int nch = jmax (2, p->getTotalNumInputChannels(), p->getTotalNumOutputChannels());
        AudioBuffer<float> buf (nch, block); MidiBuffer midi;
        AudioBuffer<float> y (2, n);
        for (int o = 0; o < n; o += block)
        {
            const int m = jmin (block, n - o);
            buf.setSize (nch, m, false, false, true); buf.clear();
            for (int c = 0; c < 2; ++c) buf.copyFrom (c, 0, x, c, o, m);
            midi.clear();
            p->processBlock (buf, midi);
            for (int c = 0; c < 2; ++c) y.copyFrom (c, o, buf, c, 0, m);
        }
        for (int c = 0; c < 2; ++c) for (int i = 0; i < n; ++i) if (! std::isfinite (y.getSample (c, i))) fail ("non-finite output in " + inF.getFileName());

        DynamicObject::Ptr pr = new DynamicObject();
        for (auto* q : p->getParameters()) pr->setProperty (q->getName (64), q->getCurrentValueAsText());
        const int latency = p->getLatencySamples();
        p->releaseResources();

        outF.deleteFile();
        WavAudioFormat wav;
        std::unique_ptr<OutputStream> os (outF.createOutputStream());
        if (os == nullptr) fail ("cannot write " + outF.getFullPathName());
        std::unique_ptr<AudioFormatWriter> w (wav.createWriterFor (os.get(), rate, 2, 32, {}, 0));
        if (w == nullptr) fail ("no WAV writer");
        os.release();
        w->writeFromAudioSampleBuffer (y, 0, n);
        w.reset();

        DynamicObject::Ptr j = new DynamicObject();
        j->setProperty ("in", inF.getFullPathName()); j->setProperty ("out", outF.getFullPathName());
        j->setProperty ("latency", latency); j->setProperty ("rate", rate); j->setProperty ("block", block);
        j->setProperty ("params", var (pr.get()));
        std::cout << JSON::toString (var (j.get()), true) << std::endl;
    }
    return 0;
}
