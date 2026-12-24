# Decisions

- **2026-12-23, base core26, Python 3.14 from Ubuntu packages.** core26 has no Python of its own. All
  dependencies have 3.14 wheels. Ubuntu packages get security notices from the Store. The recipe must
  precompile the standard library too: the packages ship no bytecode and it cost 0.4 s per start.
- **2026-12-23, ffmpeg n9.1 from source**, not Ubuntu's package: fewer libraries, network protocols
  compiled out, no "nonfree" parts. nv-codec-headers 13.0 (driver 570+) rather than 13.1 (driver 610+).
- **2026-12-23, PyAV removed** with a uv override. It would load a second libav into our process.
- **2026-12-23, OpenCV's PyPI wheel will not be used**, for the same reason.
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
- **2026-12-23, one heavy job at a time.** Others wait as "queued". A job that crashes three times is not
  restarted by itself.
- **2026-12-23, ffmpeg dies with its worker** (parent-death signal), after a test showed it did not.
- **2026-12-23, judging cuts.** Whisper leaves out small dangling words after a join even when they are plainly there,
  so it can't be the only judge of a cut. wav2vec2 checks whether the sound a cut throws away contains letters. The
  planned `review` tool must use both.
- **2026-12-23, analysis is a worker job** with results cached by file content in `.work/analysis`. Tools return the
  result or a job ID. One heavy job at a time; measuring sound has its own lane so it never waits behind a render.
- **2026-12-23, speech models** (581 MB) are pinned by revision and checksum, and downloaded only when a call says
  `allow_download=true`; the refusal before that states the size.
- **2026-12-23, scene changes use ffmpeg's scdet**, so OpenCV isn't needed for them.
- **2026-12-23, HTTP mode** always needs a token, checks Host and Origin, and refuses other machines without `--lan`.
- **2026-12-23, conformance.** Scenarios built around special test tools are not run. Two checks inside
  `server-stateless` need the tool `test_missing_capability` and are the only failures `tests/conformance.sh` allows.
- **2026-12-23, speech is cut between sentences by default.** The first version offered every pause as a cut, and people
  were cut off when they stopped to think. Now `relaxed` breaks only at the end of a sentence, or after 3 s of silence.
  `brisk` (0.6 s) and `tight` (every pause) are choices. On three one-minute samples of one speaker, `relaxed` gave 7
  to 12 pieces where `tight` gave 23 to 28. `timeline_edit` warns when a clip starts or stops inside a sentence.
- **2026-12-23, Whisper is shown a punctuated example with every window** (English). Without it, it sometimes wrote half a
  minute without a full stop, which left no sentence to cut at. It now leaves some stutters out of the text.
- **2026-12-23, titles are drawn by us with Pillow**, as transparent pictures, never by ffmpeg's text filters. Colons,
  quotes and line breaks can't break anything because no text meets a filter. Letters no bundled font has are refused
  by name instead of becoming boxes. The Noto fonts cost about 32 MB unpacked, most of it Chinese, Japanese and Korean.
- **2026-12-23, one filter graph makes every picture.** Renders, previews and timeline stills all use
  `render_plan.picture_graph`, and a test compares them. Stills leave out stabilizing, which needs the whole clip.
- **2026-12-23, the mix is computed on samples in our worker**, not in a filter graph. Speech is brought to -15 LUFS
  (at most 18 dB up), music gain is relative to that, and ducking starts before the words do. Loudness is always
  measured in stereo on the delivered file; a mono mix reads about 3 dB low.
- **2026-12-23, HDR both ways.** SDR is the default even for HDR footage, because it looks right everywhere. HDR output is
  10-bit HEVC in HLG or PQ. SDR white sits at 203 nits (ITU-R BT.2408), titles too. Dolby Vision metadata is dropped.
- **2026-12-23, blur tracking is template matching in numpy**, not OpenCV. Building OpenCV without FFmpeg would add a long
  build and about 60 MB for one function. The first version drifted onto something else after a fast pan and
  didn't notice, which is dangerous for a tool that hides license plates. Now each match must resemble confirmed pictures
  of the thing in shape, brightness and contrast. When it is gone, the whole picture is searched until it returns, and
  every unsure stretch is reported. Meanwhile the box moves with the camera, so it leaves the picture and returns
  with the thing; it used to wait at the edge. Near the edge only the visible part is matched, and the match must agree
  with the camera's motion, because half a bumper looks the same everywhere. Tested on a generated pan and one real hand-held clip. Things that turn or
  deform a lot will be reported as lost. Look at OpenCV again if that happens often.
- **2026-12-23, `review` judges the finished file, not the plan.** It redraws each title and compares pixels, measures the
  sound, and listens at the cuts with Whisper and wav2vec2. Whisper alone only gives a "check", never a "problem".
- **2026-12-23, the tool list may use 26,500 characters** (about 6,500 tokens). `timeline_edit` is a third of that.
- **2026-12-23, the terminal screen only watches.** Editing is the AI's job. It reads the same database and project files as
  everything else, once a second, so it works no matter which program started the work. It opens on the setup steps
  until an AI has connected once.
- **2026-12-23, the server notes who connects and which tools are used**, in the local database, for that screen: name of
  the app, tool, project and any error, the last 2000 calls. Never the arguments, and nothing leaves the computer. If
  noting fails, the tool still runs. An app on stdio counts as connected while its server process lives; one on HTTP, when
  it made a call in the last two minutes.
- **2026-12-23, `connect` shows instructions and changes nothing.** A strict snap can't write other apps' settings, and
  shouldn't. Apps we have not run ourselves are marked so on screen.
- **2026-12-23, the `desktop` interface** is there for one thing: asking the desktop's portal to open a folder. jeepney (MIT,
  pure Python) sends that message.
- **2026-12-23, releases go to `candidate` first**, by the same workflows as XBTune. A push to main with a new version is
  built, installed, checked with `clipwrench doctor`, uploaded to candidate, and announced in a call-for-testing issue.
  The owner's `/promote <revision> stable done` comment there releases it. A weekly check rebuilds the released version
  when Ubuntu fixes something inside it. No automatic screenshots: there is no terminal to photograph.
- **2026-12-23, an unknown argument is an error.** The SDK drops it silently, so a render once got another name than asked for.
- **2026-12-23, a blur follows the camera's turn and zoom too.** Out of sight it copied only the shift, ran ahead of a
  license plate that was leaving, and uncovered its corner. Its box is now big enough for the part still in the picture.
- **2026-12-23, made-up lyrics don't count as vocals.** Whisper invents phrases over instrumental music. Four instrumental
  tracks scored -1.21 or less, or as no speech; nine songs scored -0.96 or more. The limit is -1.1.
- **2026-12-23, a folder can hold several edits.** `trip/short` is the edit `short` of the folder `trip`; a folder name can't
  hold a slash, so this is never ambiguous. Edits share footage, transcripts and cached pieces, which are named by content.
  Timeline, history and lock are separate. A finished file remembers its edit, so one can't overwrite or judge another's.
- **2026-12-23, captions in the picture are one input.** One list of pictures per clip, not one input per word, so a long
  video costs no more than a short one. Each picture is given the project's rate: ffmpeg's default clock for them is 25 Hz.
  They are worked out for the whole timeline before slicing, so previews and stills group words as the final file does.
- **2026-12-23, tall videos keep text in the safe area.** Google's overlay for Shorts leaves about 840 by 960 pixels free,
  from 15 to 65 percent of the height. Captions end at 65 percent, and names go to the top.
- **2026-12-24, the sound blends in a dissolve, but never brings back a cut word.** The clip before is heard past its end
  only as far as the transcript, and any sound close to speech, leave room. The next clip's first word is at full level. If
  either clip has no transcript, the sound cuts over and a warning says so: a hard cut is safer than half a word.
- **2026-12-24, picture and sound can fade apart.** The sound follows the picture's fade unless `sound_fade_in` or
  `sound_fade_out` says otherwise, so a voice can finish while the picture goes dark.
- **2026-12-24, `publish_kit` makes a folder and uploads nothing.** It holds title, description, chapters, tags, captions
  and thumbnail, for the user to upload by hand. The platforms' limits are checked first, so nothing is cut off silently.
- **2026-12-24, thumbnails have looks; titles in the video stay plain.** The AI picks a style and changes any part of it:
  font, colors, outline, shadow, glow, banner, border, tilt, place. Fixed styles alone could not answer "yellow with a red
  outline", and loose settings alone gave the AI no good place to start. Without a look, a thumbnail is drawn as before.
- **2026-12-24, six display fonts are part of our own files** (`src/clipwrench/fonts`, about 0.5 MB, with their licenses):
  Ubuntu has no packages for most of them, and tests and snap then draw the same. They are under the SIL Open Font License
  or Apache 2.0. Letters they lack come from the Noto fonts.
- **2026-12-24, an encoder must show a good picture before it is used.** On the first AMD computer (Ryzen 7 7730U, Mesa 26.0)
  every render was green, while ffmpeg reported success. The driver changes the stream's settings while encoding, and the
  `hvc1` tag makes players trust the older copy in the file's header. That copy is now taken from the stream
  (`extract_extradata`), for VAAPI and, untested, for Intel's QSV. The test before each render now plays its ten frames
  and compares them, so a driver that writes garbage is passed over for the next encoder.
- **2026-12-24, VAAPI encodes at QP 24**, not 20. On real 4K60 footage that has the likeness of our NVENC setting (SSIM
  0.988 against 0.989) at 41 Mbit/s instead of 72.
