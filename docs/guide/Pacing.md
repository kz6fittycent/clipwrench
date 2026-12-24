# Pacing

Pacing decides how readily ClipWrench cuts speech.

| Pacing | Cuts | Good for |
|---|---|---|
| `relaxed` (default) | Between whole sentences. Pauses to think are kept. | Most videos |
| `brisk` | Also at pauses over 0.6 seconds | Faster explainers |
| `tight` | At every pause | Jump cuts, shorts |

Tell your AI: "make the pacing brisk". Or use the terminal:

    clipwrench pacing brisk          # the default for new projects
    clipwrench pacing tight shed     # only the project "shed"

Changing the pacing does not change cuts you already made. Ask your AI to go over them again.

Sentences are found by speech recognition, which can miss an ending. Cutting is most exact in English.
