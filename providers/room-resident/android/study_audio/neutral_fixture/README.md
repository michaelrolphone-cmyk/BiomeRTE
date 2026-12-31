# Isolated original speech playback fixture

The test-only package org.biomerte.room.studyaudioneutral uses the exact same
PlaybackService as production, but resolves only its own package UID. Copy
these two Java files and manifest over a private copy of the production SDK
source (never edit the production files). Generate the original neutral phrase
with macOS say, then afconvert WAVE LEI16@48000 into res/raw/neutral.wav:
"The blue ceramic mug sits beside a notebook. Please place the pencil beside
it and open the window." Build with the same offline SDK image. APK v3
verification passed. Do not install without owner-authorized safe phone
boundary. Do not start the old emulator under real Mac memory pressure.

On a dedicated test phone, explicit owner Record Audio and MediaProjection
approval are required before playback. Invoke ConsentActivity on test package
with exact package, socket and random token; establish same-device adb
forward localabstract for authenticated connection. Start ProbeActivity only
after consent and authenticated stream open (study must be idle). It plays
only the original neutral speech with USAGE_MEDIA. Test-only local client
may use exact neutral fixture UID and same binary protocol, no broader
allowlist. Verify PCM/ASR and that DND/panel off are unchanged; remove
test-only app and its forwarding when finished. Production consent is separate.
