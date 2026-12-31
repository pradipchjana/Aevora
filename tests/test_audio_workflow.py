import json
import wave

from aevora import Aevora
from aevora.audio.subtitles import WordTiming, generate_srt, word_captions


def test_word_timings_group_into_ordered_srt_captions():
    captions = word_captions(
        [
            WordTiming(0.0, 0.2, "Paani"),
            WordTiming(0.25, 0.5, "ki"),
            WordTiming(0.6, 0.9, "tanki"),
            WordTiming(1.5, 1.8, "lo."),
        ],
        offset=2.0,
        max_words=3,
    )
    srt = generate_srt(captions)
    assert "00:00:02,000 --> 00:00:02,900\nPaani ki tanki" in srt
    assert "00:00:03,500 --> 00:00:03,800\nlo." in srt


def test_project_subtitles_align_scene_audio_and_apply_scene_offsets(monkeypatch, tmp_path):
    forge = Aevora(output_dir=tmp_path)
    project_dir = tmp_path / "project"
    project_dir.mkdir()
    forge.store.create_project("p1", project_dir, "subtitle test")
    (project_dir / "scene_manifest.json").write_text(
        json.dumps(
            {
                "scenes": [
                    {
                        "id": "scene_1",
                        "duration_seconds": 2,
                        "narration": "Paani ki tanki lo.",
                    },
                    {
                        "id": "scene_2",
                        "duration_seconds": 3,
                        "narration": "Andar baitho.",
                    },
                ]
            }
        ),
        encoding="utf-8",
    )
    project = forge.open("p1")
    for scene_id in ("scene_1", "scene_2"):
        wav = project_dir / f"{scene_id}.wav"
        with wave.open(str(wav), "wb") as audio:
            audio.setnchannels(1)
            audio.setsampwidth(2)
            audio.setframerate(24000)
            audio.writeframes(b"\x01\x00" * 24000)
        project.assets.register_file(
            wav,
            "narration",
            scene_id=scene_id,
            provider="fixture",
            model=None,
            generation={},
        )

    aligned = []

    def fake_align(audio_path, text, language):
        aligned.append((audio_path, text, language))
        return [WordTiming(0.1, 0.5, text)]

    monkeypatch.setattr("aevora.sdk.align_audio_text", fake_align)
    result = project.generate_subtitles("hi")
    srt = (project_dir / "captions.srt").read_text(encoding="utf-8")

    assert result["caption_count"] == 2
    assert [item[1] for item in aligned] == ["Paani ki tanki lo.", "Andar baitho."]
    assert all(item[2] == "hi" for item in aligned)
    assert "00:00:02,100 --> 00:00:02,500\nAndar baitho." in srt
