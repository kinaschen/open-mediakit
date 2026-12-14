"""Private process for user-started local checks. No downloads or user media."""
import io
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile


def offline(*args, **kwargs):
    raise RuntimeError("本地自检不允许联网，请先在准备面板补齐模型")


def check(name):
    socket.socket.connect = offline
    socket.create_connection = offline
    from .models import model_file
    import numpy as np
    from PIL import Image

    if name.startswith(("video.", "audio.")):
        from .media_tools import ffmpeg_command, ffprobe_command

        with tempfile.TemporaryDirectory() as work:
            output = Path(work) / "check.mp4"
            subprocess.run(ffmpeg_command("-v", "error", "-f", "lavfi", "-i", "color=s=32x32:r=2",
                                          "-t", "1", "-c:v", "libx264", "-pix_fmt", "yuv420p", str(output)),
                           check=True, capture_output=True, timeout=30)
            subprocess.run(ffprobe_command("-v", "error", str(output)), check=True, capture_output=True, timeout=10)
    else:
        stream = io.BytesIO()
        Image.new("RGB", (8, 8)).save(stream, format="PNG")
        stream.seek(0)
        Image.open(stream).load()
    if name == "image.inpaint":
        import torch

        model = torch.jit.load(str(model_file("big-lama.pt")), map_location="cpu").eval()
        with torch.inference_mode():
            model(torch.zeros(1, 3, 32, 32), torch.zeros(1, 1, 32, 32))
    elif name == "video.upscale":
        from .realesrgan_lite.engine import LocalUpscaler

        engine = LocalUpscaler(device="cpu")
        engine.enhance(np.zeros((8, 8, 3), dtype=np.uint8), (32, 32))
    elif name == "video.depth":
        from .video_depth import model_root, PERSON_WEIGHTS
        from .video_depth_worker import load_predictor, load_person_mask

        load_predictor(model_root(), "cpu", 392, lambda status: None)
        if (model_root() / PERSON_WEIGHTS).is_file():
            load_person_mask(model_root(), "cpu")
    elif name in {"video.remove_subtitles", "video.erase"}:
        from .sttn_lite.engine import STTNLite

        STTNLite(model_file("infer_model.pth"), device="cpu")
    elif name == "image.face_blur":
        from .face_parsing import FaceParser

        FaceParser()
    elif name == "video.face_blur":
        from .video_face_blur import YuNetFaceDetector

        YuNetFaceDetector().detect(np.zeros((320, 320, 3), dtype=np.uint8))
    elif name == "audio.transcribe":
        from .offline_asr import model_directory, vad_directory
        from funasr import AutoModel
        import kaldi_native_fbank as knf

        AutoModel(model=str(model_directory()), vad_model=str(vad_directory()), device="cpu",
                  disable_update=True, disable_pbar=True, trust_remote_code=False)
        options = knf.FbankOptions()
        options.mel_opts.num_bins = 80
        frontend = knf.OnlineFbank(options)
        frontend.accept_waveform(16000, [0.0] * 1600)
        frontend.input_finished()
        assert frontend.num_frames_ready > 0, "语音特征提取失败"
    elif name == "audio.separate":
        from .audio_separation import runtime_python, repository_directory

        script = ("import socket; socket.socket.connect=lambda *a,**k: (_ for _ in ()).throw(RuntimeError('offline')); "
                  "from pathlib import Path; from demucs.pretrained import get_model; "
                  f"get_model('htdemucs_ft',repo=Path({str(repository_directory())!r})); print('Demucs model loaded')")
        subprocess.run([runtime_python(), "-c", script], check=True, timeout=120)
    print("本地文件、模型加载与运行依赖检查通过", flush=True)


if __name__ == "__main__":
    os.environ.update(HF_HUB_OFFLINE="1", TRANSFORMERS_OFFLINE="1", MODELSCOPE_OFFLINE="1")
    check(sys.argv[1])
