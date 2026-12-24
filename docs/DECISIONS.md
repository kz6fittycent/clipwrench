# Decisions

- **2026-12-23, base core26, Python 3.14 from Ubuntu packages.** core26 has no Python of its own. All
  dependencies have 3.14 wheels. Ubuntu packages get security notices from the Store. The recipe must
  precompile the standard library too: the packages ship no bytecode and it cost 0.4 s per start.
- **2026-12-23, ffmpeg n9.1 from source**, not Ubuntu's package: fewer libraries, network protocols
  compiled out, no "nonfree" parts. nv-codec-headers 13.0 (driver 570+) rather than 13.1 (driver 610+).
- **2026-12-23, PyAV removed** with a uv override. It would load a second libav into our process.
- **2026-12-23, OpenCV's PyPI wheel will not be used**, for the same reason. It will be built in the snap when tracking needs it.
- **2026-12-23, MCP SDK pinned to 2.4.1.** One server answers both protocol revisions. It has no Tasks
  extension, so the plain job tools are the only interface for now.
- **2026-12-23, no background service.** snapd already runs the worker in its own scope, so it
  outlives the client. Resuming after a reboot happens when the app next starts.
- **2026-12-23, license GPL-3.0-or-later.** The bundled ffmpeg is GPL too (x264, x265), without "nonfree" parts.
- **2026-12-23, word times come from a wav2vec2 aligner**, not Whisper. On real speech, cutting at pauses found with
  Whisper's own times damaged 21 of 48 cuts; with the aligner, 3 of 48. One speaker, English.
- **2026-12-23, video is cut into pieces but sound is not encoded in pieces.** Raw PCM per clip, cut at samples
  rounded from the timeline origin, so there are no gaps and no drift at 29.97 fps.
- **2026-12-23, damaged footage warns instead of failing.** ffmpeg freezes the picture over corrupt data and
  reports success. The job result names the clip; the user may still want it.
- **2026-12-23, HDR sources are refused for now**, rather than rendered with wrong colors.
- **2026-12-23, one heavy job at a time.** Others wait as "queued". A job that crashes three times is not
  restarted by itself.
- **2026-12-23, ffmpeg dies with its worker** (parent-death signal), after a test showed it did not.
- **2026-12-23, HDR is planned both ways**: HDR footage to an SDR video, and HDR footage to
  an HDR video (10-bit HEVC, HLG or PQ). Until then HDR sources are refused with a clear message.
- **2026-12-23, judging cuts.** Whisper leaves out small dangling words after a join even when they are plainly there,
  so it can't be the only judge of a cut. wav2vec2 checks whether the sound a cut throws away contains letters. The
  planned `review` tool must use both.
- **2026-12-23, analysis is a worker job** with results cached by file content in `.work/analysis`. Tools return the
  result or a job ID. One heavy job at a time; measuring sound has its own lane so it never waits behind a render.
- **2026-12-23, speech models** (581 MB) are pinned by revision and checksum, and downloaded only when a call says
  `allow_download=true`; the refusal before that states the size.
- **2026-12-23, scene changes use ffmpeg's scdet**, so OpenCV waits until something needs it for tracking.
- **2026-12-23, HTTP mode** always needs a token, checks Host and Origin, and refuses other machines without `--lan`.
- **2026-12-23, conformance.** Scenarios built around special test tools are not run. Two checks inside
  `server-stateless` need the tool `test_missing_capability` and are the only failures `tests/conformance.sh` allows.
- **2026-12-23, speech is cut between sentences by default.** The first version offered every pause as a cut, and people
  were cut off when they stopped to think. Now `relaxed` breaks only at the end of a sentence, or after 3 s of silence.
  `brisk` (0.6 s) and `tight` (every pause) are choices. On three one-minute samples of one speaker, `relaxed` gave 7
  to 12 pieces where `tight` gave 23 to 28. `timeline_edit` warns when a clip starts or stops inside a sentence.
- **2026-12-23, Whisper is shown a punctuated example with every window** (English). Without it, it sometimes wrote half a
  minute without a full stop, which left no sentence to cut at. It now leaves some stutters out of the text.
