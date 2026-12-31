# Profile study audio: isolated consent and local speech processing

This source is staged, not activated. It does not launch Room or TikTok, unmute
the device, capture the microphone, record system-wide playback, evade playback
opt-out, or upload audio. Android MediaProjection is explicitly user-consented.
The helper captures only the resolved installed UID of the selected TikTok
package and Android USAGE_MEDIA. It does not promise that TikTok allows digital
playback capture. MediaProjection revocation requires a fresh deliberate owner
consent; it does not relaunch or prompt automatically.

Build with the repository's Android platform 35/build tools 35.0.0/JDK SDK
pattern (build.sh). Sign independently and retain this helper's private signing
key. Install only on the dedicated study phone, with owner authorization after
an idle study. Use a fresh 32-byte random token and unique localabstract
socket name roomstudy_<32 hex chars>. The explicit ConsentActivity must be
opened by the owner with package, socket, token. Android will request Record
Audio if absent, then present the standard MediaProjection capture permission
dialog. Select consent only if desired; the helper does not create a virtual
display or capture screen pixels. User/system can stop the foreground service.
Use the owner-only owner_setup.py with exact APK digest and serial; it creates the
forward and mode-0600 config containing exact device, package UID, ADB path and token.
For production use the Room data directory tiktok-study-audio.json. No secret in
repository or logs.

Protocol: authenticated 64-character ASCII token; 24-byte big-endian RSA1
header (magic, UID, rate, channels, Android elapsed real time ns). PCM blocks:
count uint32, native AudioTimestamp framePosition int64 and monotonic ns int64
(-1 unavailable), little-endian mono PCM16 at 48kHz. Host reads only in exact
matched movie lifetime, aborts on identity/control change. The helper does not
archive playback; the host transiently classifies and transcribes clearly
speech-supported windows, excluding uncertain/musical windows. Only speech
semantics and source time are to enter permanent notes, never raw audio or
verbatim third-party lyrics/transcript. Local classification is probabilistic,
not a guarantee of content separation. When unavailable, retain existing
visible-text/caption provenance, never label captions a transcript.

Mac local dependency receipt: whisper.cpp v1.9.6 source
96ec4d9823e9d0211944172da35f9f29134af990, tiny multilingual model
be07e048e1e599ad46341c8d2a135645097a538221678b7acdd1b1919c6e1b21,
CPU only. Apple SoundAnalysis built-in sound classifier uses 1-second windows,
no microphone. Original local neutral speech fixture verified ASR and classified
speech as top category 0.925–0.985; silence was not speech. This is not proof of
actual TikTok playback consent, transport, or capture capability.

Remaining actual qualification, before enabling profiler: issue no live consent
until owner coordinates; verify app-scoped capture on an original neutral
speech fixture with expected UID; verify panel OFF and DND unchanged and no
other-app playback is captured; verify actual consent+source identity, then
activate the already staged runtime hook. It starts only on matched player and
verified same-device/UID consent, stops on every exit before Back, processes speech
after Back, and joins timed paraphrased semantic evidence (not raw transcript) to
notes. Without actual consent/audio it explicitly reports unavailable. The neutral
local 5.42s original speech through the same real classifier+ASR and source
projection took 2.93s; semantic fact shape used a stub (no live model request).
No live activation or physical Android qualification yet.
