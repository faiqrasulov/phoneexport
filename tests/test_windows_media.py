"""Windows media replacements for sips / afconvert / avconvert (PyAV and pillow-heif)."""
import math
import os
import shutil
import struct
import wave
from pathlib import Path

import pytest

pytestmark = pytest.mark.skipif(os.name != "nt", reason="macOS uses its own tools")

ROOT = Path(__file__).resolve().parents[1]
HOME = ROOT / "build" / "test-home-media"


@pytest.fixture()
def folder():
    shutil.rmtree(HOME, ignore_errors=True)
    HOME.mkdir(parents=True)
    return HOME


def _portrait_iphone_video(path: Path, seconds: float = 1.0) -> None:
    """Stored 640×360 and marked "turn 90°", like an iPhone filmed upright, with sound."""
    import av
    import numpy as np

    with av.open(str(path), "w", format="mov") as out:
        v = out.add_stream("libx264", rate=30)
        v.width, v.height, v.pix_fmt = 640, 360, "yuv420p"
        v.set_display_rotation(-90)
        a = out.add_stream("aac", rate=44100)
        a.codec_context.layout = "stereo"
        frames = int(30 * seconds)
        for i in range(frames):
            img = np.zeros((360, 640, 3), dtype=np.uint8)
            img[:, : 20 + i * 10] = (200, 80, 40)
            for p in v.encode(av.VideoFrame.from_ndarray(img, format="rgb24")):
                out.mux(p)
        samples = int(44100 * seconds)
        tone = (np.sin(2 * np.pi * 440 * np.arange(samples) / 44100) * 0.3).astype(np.float32)
        for start in range(0, samples, 1024):
            chunk = np.stack([tone[start:start + 1024]] * 2)
            if chunk.shape[1] < 1024:
                break
            f = av.AudioFrame.from_ndarray(chunk, format="fltp", layout="stereo")
            f.sample_rate = 44100
            for p in a.encode(f):
                out.mux(p)
        for s in (v, a):
            for p in s.encode(None):
                out.mux(p)


def test_video_to_mp4_turns_upright_and_keeps_sound(folder):
    import av

    from phoneharbor import system

    src, out = folder / "IMG_0001.MOV", folder / "IMG_0001.mp4"
    _portrait_iphone_video(src)
    steps = []
    ok, reason = system.video_to_mp4(src, out, "720p", steps.append)
    assert ok, reason
    with av.open(str(out)) as c:
        v = c.streams.video[0]
        assert (v.codec_context.width, v.codec_context.height) == (360, 640)  # upright, never enlarged
        assert v.codec_context.name == "h264"
        assert c.streams.audio and c.streams.audio[0].codec_context.name == "aac"
        assert float(c.duration / av.time_base) > 0.8


def test_video_is_shrunk_to_the_chosen_size(folder):
    import av

    from phoneharbor import system

    src, out = folder / "big.mov", folder / "big.mp4"
    _portrait_iphone_video(src, 0.3)
    assert system.video_to_mp4(src, out, "720p")[0]
    shutil.copy(src, folder / "copy.mov")
    VIDEO_BOX = system.VIDEO_BOX
    try:
        system.VIDEO_BOX = {"720p": (320, 180)}
        assert system.video_to_mp4(folder / "copy.mov", folder / "small.mp4", "720p")[0]
    finally:
        system.VIDEO_BOX = VIDEO_BOX
    with av.open(str(folder / "small.mp4")) as c:
        assert (c.streams.video[0].codec_context.width, c.streams.video[0].codec_context.height) == (180, 320)


def test_bad_video_says_why(folder):
    from phoneharbor import system

    bad = folder / "broken.mov"
    bad.write_bytes(b"not a video")
    ok, reason = system.video_to_mp4(bad, folder / "broken.mp4", "1080p")
    assert not ok and reason and not (folder / "broken.mp4").exists()


def test_audio_to_m4a(folder):
    import av

    from phoneharbor import system

    wav = folder / "memo.wav"
    with wave.open(str(wav), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(8000)  # voicemail rate
        w.writeframes(b"".join(struct.pack("<h", int(6000 * math.sin(2 * math.pi * 523 * i / 8000))) for i in range(8000)))
    m4a = folder / "memo.m4a"
    assert system.audio_to_m4a(wav, m4a)
    with av.open(str(m4a)) as c:
        assert c.streams.audio[0].codec_context.name == "aac"
    assert not system.audio_to_m4a(folder / "missing.amr", folder / "missing.m4a")


def test_heic_to_jpeg_keeps_camera_details(folder):
    from PIL import Image

    from phoneharbor import system

    jpg_in = folder / "in.jpg"
    exif = Image.Exif()
    exif[0x0110] = "iPhone 15 Pro"  # camera model
    exif[0x0112] = 6  # "turn 90°"
    Image.new("RGB", (400, 200), (30, 120, 200)).save(jpg_in, exif=exif.tobytes())
    heic = folder / "IMG_2.HEIC"
    system.make_heic(jpg_in, heic)
    out = folder / "IMG_2.jpg"
    ok, _ = system.convert_image(heic, out, "jpeg", 90)
    assert ok
    with Image.open(out) as im:
        assert im.size == (200, 400)  # turned upright
        e = im.getexif()
        assert e.get(0x0110) == "iPhone 15 Pro" and e.get(0x0112) == 1
    small = folder / "thumb.jpg"
    assert system.convert_image(heic, small, "jpeg", 80, 100)[0]
    with Image.open(small) as im:
        assert max(im.size) == 100
