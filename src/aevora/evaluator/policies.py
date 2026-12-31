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
    audio_loudness_target_lufs: float = -16.0
    audio_loudness_tolerance_lu: float = 2.0
    audio_true_peak_limit_dbtp: float = -1.0

    def __post_init__(self):
        if not 0 <= self.pass_threshold <= 100:
            raise ValueError("pass_threshold must be between 0 and 100")
        if self.max_repair_attempts < 0 or self.per_scene_attempts < 0:
            raise ValueError("Repair attempt limits cannot be negative")
        if not -36 <= self.audio_loudness_target_lufs <= -5:
            raise ValueError("audio_loudness_target_lufs must be between -36 and -5")
        if not 0 <= self.audio_loudness_tolerance_lu <= 10:
            raise ValueError("audio_loudness_tolerance_lu must be between 0 and 10")
        if not -9 <= self.audio_true_peak_limit_dbtp <= 0:
            raise ValueError("audio_true_peak_limit_dbtp must be between -9 and 0")
