from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class WordTiming:
    start: float
    end: float
    text: str


@dataclass(frozen=True)
class Caption:
    start: float
    end: float
    text: str


def align_audio_text(audio_path: str | Path, text: str, language: str) -> list[WordTiming]:
    try:
        import torch
        import whisperx
    except ImportError as exc:
        raise RuntimeError(
            "Word-level subtitle alignment requires the optional local WhisperX package."
        ) from exc

    device = "cuda" if torch.cuda.is_available() else "cpu"
    audio = whisperx.load_audio(str(audio_path))
    aligner, metadata = whisperx.load_align_model(language_code=language, device=device)
    duration = len(audio) / 16000
    result = whisperx.align(
        [{"start": 0.0, "end": duration, "text": text}],
        aligner,
        metadata,
        audio,
        device,
        return_char_alignments=False,
    )
    words = result.get("word_segments") or []
    timings = [
        WordTiming(float(word["start"]), float(word["end"]), str(word["word"]).strip())
        for word in words
        if word.get("start") is not None and word.get("end") is not None and word.get("word")
    ]
    if not timings:
        raise RuntimeError("The local aligner returned no word timings for narration.")
    return timings


def word_captions(
    timings: list[WordTiming],
    *,
    offset: float = 0.0,
    max_words: int = 7,
    max_gap: float = 0.45,
) -> list[Caption]:
    if max_words < 1:
        raise ValueError("max_words must be positive")
    if offset < 0:
        raise ValueError("Caption offset cannot be negative")
    captions: list[Caption] = []
    group: list[WordTiming] = []
    for word in timings:
        if word.start < 0 or word.end <= word.start or not word.text:
            raise ValueError("Word timings must have text and a positive time interval")
        if group and (
            len(group) >= max_words or word.start - group[-1].end > max_gap
        ):
            captions.append(
                Caption(
                    offset + group[0].start,
                    offset + group[-1].end,
                    " ".join(item.text for item in group),
                )
            )
            group = []
        group.append(word)
    if group:
        captions.append(
            Caption(
                offset + group[0].start,
                offset + group[-1].end,
                " ".join(item.text for item in group),
            )
        )
    return captions


def _srt_timestamp(seconds: float) -> str:
    milliseconds = round(seconds * 1000)
    hours, remainder = divmod(milliseconds, 3_600_000)
    minutes, remainder = divmod(remainder, 60_000)
    whole_seconds, milliseconds = divmod(remainder, 1000)
    return f"{hours:02}:{minutes:02}:{whole_seconds:02},{milliseconds:03}"


def generate_srt(captions: list[Caption]) -> str:
    blocks = []
    previous_end = -1.0
    for index, caption in enumerate(captions, 1):
        if caption.start < previous_end or caption.end <= caption.start:
            raise ValueError("Captions must be ordered and have positive duration")
        previous_end = caption.end
        blocks.append(
            f"{index}\n{_srt_timestamp(caption.start)} --> "
            f"{_srt_timestamp(caption.end)}\n{caption.text}"
        )
    return "\n\n".join(blocks) + ("\n" if blocks else "")
