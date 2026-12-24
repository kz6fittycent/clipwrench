# Troubleshooting

**The AI can't find my footage.** It must be in a folder inside `~/Videos/ClipWrench`. Links to other folders are not
followed. After adding files, ask the AI to scan again.

**It cuts too much or too little.** See [Pacing](Pacing.md).

**"It is HDR..."** HDR is not supported yet. Export an SDR copy.

**Rendering is slow.** Run `clipwrench doctor`. If no `nvenc`, `vaapi` or `qsv` line says "works", your processor does all
the encoding. That works, but 4K takes a while.

**A render was interrupted.** Ask the AI to start it again. Finished parts are reused.

**What is it doing?** `clipwrench jobs` lists recent jobs and their progress.

**Something else.** Error messages name a log file. [Open an issue](https://github.com/kz6fittycent/clipwrench/issues)
and include its last lines and the output of `clipwrench doctor`.
