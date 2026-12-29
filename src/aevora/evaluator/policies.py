from dataclasses import dataclass


@dataclass(frozen=True)
class EvaluationPolicy:
    pass_threshold: int = 80
    max_repair_attempts: int = 2
    per_scene_attempts: int = 1
    black_luminance_threshold: float = 3.0
    black_pixel_fraction: float = 0.995
    audio_silence_rms: int = 20
    maximum_silence_fraction: float = 0.98

    def __post_init__(self):
        if not 0 <= self.pass_threshold <= 100:
            raise ValueError("pass_threshold must be between 0 and 100")
        if self.max_repair_attempts < 0 or self.per_scene_attempts < 0:
            raise ValueError("Repair attempt limits cannot be negative")
