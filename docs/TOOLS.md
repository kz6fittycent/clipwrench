# Tools

Generated from the server's own schemas by `python -m tests.docs`.

## analyze_audio

Measure a file's loudness and true peak, and for music its tempo and whether it has vocals. Loudness is measured in stereo, as it will be delivered.

*Makes changes.*

- `project`: string, required. Project ID, from project_list
- `media`: string, required. Media ID such as m1, from media_scan
- `check_vocals`: boolean, default `False`. For music: does it contain singing?
- `wait`: integer (0 to 40), default `30`. Wait this long for the job before answering

## captions_export

Write captions of the timeline as SRT and VTT, and a chapter list from its markers. They match the current timeline, so do this after the last edit. Read the captions for wrong names and terms: they come from speech recognition.

*Makes changes.*

- `project`: string, required. Project ID, from project_list
- `file_name`: string, default `''`.

## edit_create

Make another edit of the same footage, such as a short from a long video. The edit you give stays as it is. Media IDs and transcripts are shared, so nothing is scanned again. In a vertical or square edit, wide clips fill the frame: choose what stays in view with adjust_clip and its zoom.

*Makes changes.*

- `project`: string, required. Project ID, from project_list
- `name`: string, required. Such as 'short-1'
- `shape`: `same` or `vertical` or `square`, default `'same'`. vertical is 1080x1920, for shorts, reels and stories
- `start_from`: `empty` or `copy`, default `'empty'`. copy begins with this edit's timeline

## find_scenes

Find where the picture changes abruptly inside a file. Useful for footage that was already edited or for screen recordings; a single phone take normally has none.

*Makes changes.*

- `project`: string, required. Project ID, from project_list
- `media`: string, required. Media ID such as m1, from media_scan
- `wait`: integer (0 to 40), default `30`. Wait this long for the job before answering

## find_silence

Find silences, and filler sounds if the clip was transcribed. Quiet is judged against this recording's own background noise. Frames can be cut as given.

*Makes changes.*

- `project`: string, required. Project ID, from project_list
- `media`: string, required. Media ID such as m1, from media_scan
- `minimum_ms`: integer (100 to 10000), default `1500`.
- `language`: string, default `'en'`. Two-letter code, or 'auto'. English cuts best
- `wait`: integer (0 to 40), default `30`. Wait this long for the job before answering

## guide

How to edit well with these tools: the order of work, how to cut speech cleanly, and editorial defaults. Read this once before your first edit.

*Only reads.*


## job_cancel

Stop a job. Its unfinished file is removed; finished parts stay cached for next time.

*Makes changes.*

- `job_id`: string, required.

## job_list

List recent jobs, newest first: renders, transcripts and other analysis.

*Only reads.*

- `project`: string, default `''`. Only this project; all if empty
- `limit`: integer (1 to 50), default `15`.

## job_status

Ask how a job is going, from any conversation. Set wait to be told when it ends.

*Only reads.*

- `job_id`: string, required.
- `wait`: integer (0 to 40), default `0`. Wait this long for the job before answering

## media_scan

Examine every media file in the project folder and add new ones. Call after files change. Gives each file a media ID, its length in project frames, size, frame rate and sound.

*Makes changes.*

- `project`: string, required. Project ID, from project_list
- `offset`: integer, default `0`.
- `limit`: integer (1 to 100), default `40`.

## preview_render

Render a small, quick version for the user to watch, whole or in part. It is saved in the project's output/previews folder. You can look at it too, as output/previews/<file>.

*Makes changes.*

- `project`: string, required. Project ID, from project_list
- `start`: integer, default `0`. First timeline frame
- `end`: integer, default `None`.
- `wait`: integer (0 to 40), default `30`. Wait this long for the job before answering

## project_create

Make a project, or adopt a folder the user already filled with footage. Leave size and rate out to match the best footage. Set them only if the user wants a certain format. For a short from footage that already has a project, use edit_create.

*Makes changes.*

- `name`: string, required. The folder's name
- `width`: integer, default `None`.
- `height`: integer, default `None`.
- `fps_numerator`: integer, default `None`.
- `fps_denominator`: integer, default `1`.

## project_export

Save the timeline for a manual editor. It points at the original files. Cuts, gains and music carry over; the result lists what does not.

*Makes changes.*

- `project`: string, required. Project ID, from project_list
- `format`: `mlt` or `otio`, default `'mlt'`. mlt for Shotcut and Kdenlive
- `file_name`: string, default `''`.

## project_list

List projects, and folders of footage that are not projects yet. Start here.

*Only reads.*


## project_open

Pick up a project: its format, length, media, finished files and recent jobs.

*Only reads.*

- `project`: string, required. Project ID, from project_list

## publish_kit

Put all that goes with a finished video in one folder: title, description, chapters, tags, captions and thumbnail, ready for the user to upload by hand. Nothing is sent anywhere. The captions and chapters are those of that file. Calling it again replaces the kit.

*Makes changes.*

- `project`: string, required. Project ID, from project_list
- `title`: string, required. Up to 100 characters
- `description`: string, required. Chapters are added at its end
- `tags`: list of string, default `[]`.
- `short_caption`: string, default `''`. A line or two with hashtags, for TikTok and the like
- `thumbnail`: string, default `''`. Made by thumbnail_create; finds it if empty
- `file`: string, default `''`. The finished video; the newest if empty

## render_start

Render the finished video at full quality. Returns a job ID at once. The render keeps going even if this conversation ends. Follow it with job_status, then call review. The frame rate is always the project's.

*Makes changes.*

- `project`: string, required. Project ID, from project_list
- `file_name`: string, default `''`. Ends in .mp4; the project's name if empty
- `preset`: `source` or `4k` or `1080p` or `vertical`, default `'source'`. source keeps the project's size; vertical cuts off the sides

## review

Check a finished file before you hand it over: words clipped at cuts, titles, black or frozen picture, loudness, peaks, music balance and sync. Also shows both sides of every cut and every title. Fix each problem, look at each thing to check, then render and review again.

*Makes changes.*

- `project`: string, required. Project ID, from project_list
- `file`: string, default `''`. Such as output/x.mp4; the newest render if empty
- `wait`: integer (0 to 40), default `30`. Wait this long for the job before answering

## thumbnail_create

Make a thumbnail from one frame, with large text if wanted, plain or with a striking look. It comes back with what is said around that moment: read it, to be sure this shows the real result and not a failed attempt. Look at the picture too, and change it until it is good.

*Makes changes.*

- `project`: string, required. Project ID, from project_list
- `frame`: integer, required.
- `source`: string, default `'timeline'`. 'timeline' or a media ID
- `lines`: list of string, default `[]`. Large text, up to about 4 words a line
- `look`: value, default `None`. Fonts, colors and effects; plain if left out
- `file_name`: string, default `''`.

## timeline_edit

Apply edits in order, as one step: either all of them work or nothing changes. Positions are whole frames at the project rate. Use in and out from transcript_read for clips with speech. Music gain is relative to the speech; -20 suits most. Every batch can be undone.

*Makes changes.*

- `project`: string, required. Project ID, from project_list
- `expected_revision`: integer, required. The revision you last saw; refused if stale
- `edits`: list of edit (see below), required.

## timeline_get

Read the timeline: every clip in order with its position, source and what is said in it, plus music and markers. Read `says` from top to bottom to judge the story.

*Only reads.*

- `project`: string, required. Project ID, from project_list
- `offset`: integer, default `0`.
- `limit`: integer (1 to 200), default `80`.

## timeline_history

Undo, redo, name a version (snapshot), go back to it (restore), or see changes (diff).

*Makes changes.*

- `project`: string, required. Project ID, from project_list
- `action`: `undo` or `redo` or `snapshot` or `restore` or `diff` or `list`, required.
- `expected_revision`: integer, default `None`. Required for undo, redo and restore
- `name`: string, default `''`. Snapshot name
- `compare_with`: integer, default `None`. For diff: an older revision

## timeline_validate

Check that the timeline can be rendered: missing or changed files, bad ranges, fades.

*Only reads.*

- `project`: string, required. Project ID, from project_list

## transcribe

Write down what is said in a clip, with word times good enough to cut on. Runs locally. Usually takes a fifth of the clip's length or less. Then read it with transcript_read.

*Makes changes. Uses the internet.*

- `project`: string, required. Project ID, from project_list
- `media`: string, required. Media ID such as m1, from media_scan
- `language`: string, default `'en'`. Two-letter code, or 'auto'. English cuts best
- `allow_download`: boolean, default `False`. Set true only after the user agreed to the model download
- `wait`: integer (0 to 40), default `30`. Wait this long for the job before answering

## transcript_read

Read a clip's speech as phrases, each with `in` and `out` frames that are ready to cut on. With the default pacing a phrase is one or more whole sentences, pauses included. To cut more readily, change the project's pacing with the set_pacing edit. Use a phrase's in and out exactly as given. 'mid_sentence' marks an end inside a very long sentence: use it together with that neighbor. 'tight' marks an end without a real pause, where a cut would probably clip a word.

*Only reads.*

- `project`: string, required. Project ID, from project_list
- `media`: string, required. Media ID such as m1, from media_scan
- `search`: string, default `''`. Only phrases with these words
- `offset`: integer, default `0`.
- `limit`: integer (1 to 200), default `100`.
- `words`: boolean, default `False`. Also give each word's frames. Use a small limit
- `language`: string, default `'en'`. Two-letter code, or 'auto'. English cuts best

## view_contact_sheet

See a whole clip, the timeline or a finished file at a glance: evenly spaced stills in one picture, each labelled with its time and frame number. Narrow start and end to look closer.

*Only reads.*

- `project`: string, required. Project ID, from project_list
- `source`: string, required. A media ID, 'timeline', or a finished file such as 'output/x.mp4'
- `count`: integer (1 to 30), default `20`. How many stills
- `start`: integer, default `0`. First frame of the range
- `end`: integer, default `None`.

## view_frames

See exact frames, large. To see motion, ask for several frames close together.

*Only reads.*

- `project`: string, required. Project ID, from project_list
- `source`: string, required. A media ID, 'timeline', or a finished file such as 'output/x.mp4'
- `frames`: list of integer, required. Frame numbers
- `full_size`: boolean, default `False`. Original resolution, one frame only: for reading small text

# The look of a thumbnail

Colors are #rrggbb. Whatever is left out comes from the style.

- `style`: `bold` or `comic` or `party` or `neon` or `marker` or `clean`, default `'bold'`.
- `font`: `anton` or `bangers` or `luckiest` or `lilita` or `righteous` or `marker` or `plain`, default `None`. heavy poster, comic, chunky cartoon, round, retro, handwritten, plain
- `colors`: list of string, default `None`. Of the letters; several blend
- `each`: `line` or `word` or `letter`, default `None`. line blends colors downward; word and letter take turns
- `accent`: list of string, default `[]`. Words to show in accent_color
- `accent_color`: string, default `None`.
- `outline`: list of string, default `None`. One color; [] for none
- `shadow`: list of string, default `None`. Hard shadow; [] for none
- `glow`: list of string, default `None`. [] for none
- `banner`: list of string, default `None`. Box behind the text; [] for none
- `border`: list of string, default `None`. Around the picture; several blend
- `tilt`: number (-15 to 15), default `None`. Degrees; above 0 rises to the right
- `size`: number (0.4 to 1.6), default `1`.
- `place`: `center` or `top` or `bottom` or `left` or `right` or `top_left` or `top_right` or `bottom_left`, default `'center'`.
- `pop`: number (0 to 1), default `None`. Stronger colors in the picture
- `dim`: number (0 to 1), default `None`. Darker edges, so the text stands out

# Edits for timeline_edit

## add_marker

- `frame`: integer, required.
- `label`: string, required.

## add_music

- `media`: string, required.
- `start`: integer, default `0`.
- `in`: integer, default `0`.
- `out`: integer, required.
- `gain_db`: number (-60 to 24), default `-20.0`. Relative to the speech; 0 is as loud
- `fade_in`: integer, default `0`.
- `fade_out`: integer, default `0`.
- `duck_db`: number (0 to 40), default `0.0`. Extra dB lower during speech

## add_title

- `start`: integer, required. Timeline frame
- `frames`: integer, required.
- `lines`: list of string, required.
- `style`: `title` or `lower_third` or `corner`, default `'title'`.
- `fade`: integer, default `0`. Frames to fade in and out

## adjust_clip

- `id`: string, required.
- `speed`: number (0.1 to 20), default `None`. 2 is twice as fast
- `zoom`: value, default `None`. scale 1 undoes it
- `color`: value, default `None`. {} undoes it
- `stabilize`: boolean, default `None`.
- `fade_in`: integer, default `None`. Frames, from black and silence
- `fade_out`: integer, default `None`.
- `sound_fade_in`: integer, default `None`. If the sound should differ
- `sound_fade_out`: integer, default `None`.
- `dissolve`: integer, default `None`. Frames, from the clip before

## blur_region

- `id`: string, required.
- `at`: integer, required. Source frame where the box is right
- `x`: number (0 to 1), required.
- `y`: number (0 to 1), required.
- `w`: number, required.
- `h`: number, required.
- `follow`: boolean, default `True`. Follow it through the clip
- `first`: integer, default `None`. First source frame that shows it
- `last`: integer, default `None`.

## clear_blur

- `id`: string, required.

## hide_captions


## insert_clip

- `media`: string, required.
- `in`: integer, required. First source frame, at the project rate
- `out`: integer, required. Source frame after the last one
- `index`: integer, default `None`. Position in the track; the end if left out
- `gain_db`: number (-60 to 24), default `0.0`.

## move_clip

- `id`: string, required.
- `index`: integer, required. Position after the move

## remove

- `id`: string, required. A clip, music or title ID

## set_dynamic_range

- `hdr`: `HLG` or `PQ`, required. null makes an SDR video

## set_gain

- `id`: string, required. A clip or music ID
- `gain_db`: number (-60 to 24), required.

## set_loudness

- `lufs`: number, required. Loudness of speech, normally -15; null leaves all levels as recorded

## set_pacing

- `pacing`: `relaxed` or `brisk` or `tight`, required. relaxed: whole sentences, pauses kept. brisk: also cuts at pauses over 0.6 seconds. tight: cuts at every pause, for fast jump cuts

## show_captions

- `highlight`: boolean, default `True`. Color the word being said
- `place`: `auto` or `middle` or `high`, default `'auto'`. auto keeps clear of the buttons in short-video apps
- `upper`: boolean, default `False`. ALL CAPITALS
- `fixes`: list of value, default `[]`. Corrections of misheard words; an empty show leaves them out

## split_clip

- `id`: string, required.
- `offset`: integer, required. Frames from the clip's start

## trim_clip

- `id`: string, required.
- `in`: integer, default `None`.
- `out`: integer, default `None`.
