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
Set up exact-device ADB forward to that socket and retain token, UID, device
identity and local forwarded port privately. No secret in repository or logs.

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
wire host PlaybackCapture to _watch's matched player lifetime (including stop
on every exit) and transient speech metadata to analysis, without retaining
verbatim transcript. Do not activate before these tests. The existing profiler
currently continues to report audio unavailable.
