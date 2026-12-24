"""The models we may download, pinned to exact files, and only after the user was told the size."""

import os
from dataclasses import dataclass
from pathlib import Path

from clipwrench.core.paths import state_dir


@dataclass(frozen=True)
class SpeechModel:
    name: str
    repo: str
    revision: str
    files: tuple[str, ...]
    big_file: str
    sha256_start: str
    megabytes: int
    license: str

    @property
    def folder(self) -> Path:
        return state_dir().parent / "models" / f"{self.name}-{self.revision[:8]}"

    @property
    def installed(self) -> bool:
        return (self.folder / ".complete").exists()


_WHISPER_FILES = ("config.json", "model.bin", "tokenizer.json", "vocabulary.txt")
WHISPER_EN = SpeechModel(
    "whisper-small.en", "Systran/faster-whisper-small.en",
    "d1d751a5f8271d482d14ca55d9e2deeebbae577f", _WHISPER_FILES, "model.bin", "62b2a45b05ee",
    486, "MIT",
)  # fmt: skip
WHISPER_ANY = SpeechModel(
    "whisper-small", "Systran/faster-whisper-small",
    "536b0662742c02347bc0e980a01041f333bce120", _WHISPER_FILES, "model.bin", "3e305921506d",
    486, "MIT",
)  # fmt: skip
ALIGNER_EN = SpeechModel(
    "wav2vec2-aligner-en", "onnx-community/wav2vec2-base-960h-ONNX",
    "729c1a6730fb549c20a1c73a3d3f96f11020225e", ("onnx/model_quantized.onnx", "vocab.json"),
    "onnx/model_quantized.onnx", "1d9a366c27b2", 95, "Apache-2.0",
)  # fmt: skip


def needed_for(language: str) -> list[SpeechModel]:
    """Word times good enough to cut on need the aligner, which only knows English."""
    return [WHISPER_EN, ALIGNER_EN] if language == "en" else [WHISPER_ANY]


def threads() -> int:
    """Leave some of the machine to its user. More than 6 made transcription slower, not faster."""
    return min(max((os.cpu_count() or 4) // 2, 2), 6)
