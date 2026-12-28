"""Private process for user-started local checks. No downloads or user media."""
import io
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile


def offline(*args, **kwargs):
    raise RuntimeError("本地自检不允许联网，请先在准备面板补齐模型")


def record_packages(destination):
    """Capture the worker's actual imports, including indirect imports and native modules."""
    from importlib import metadata
    from open_mediakit.models import file_stamp

    loaded = {os.path.normcase(path) for module in tuple(sys.modules.values())
              if (path := getattr(module, "__file__", None)) and os.path.isabs(path)}
    # Linux/WSL loads native dependencies (e.g. CUDA libraries) without importing Python modules.
    try:
        with open("/proc/self/maps", encoding="utf-8", errors="replace") as mappings:
            for line in mappings:
                fields = line.rstrip().split(maxsplit=5)
                if len(fields) == 6 and fields[5].startswith("/") and ".so" in fields[5]:
                    loaded.add(fields[5])
    except OSError:
        pass
    filenames = {os.path.basename(path) for path in loaded}
    records = []
    for dist in metadata.distributions():
        files = dist.files or ()
        # Match exact installed files, not every distribution sharing a namespace.
        entry = next((f for f in files if os.path.normcase(f.name) in filenames
                      and os.path.normcase(dist.locate_file(f)) in loaded), None)
        if entry is None:
            continue
        paths = [Path(dist.locate_file(entry))]
        for file in files:
            if file.name in {"METADATA", "PKG-INFO"} and file.parent.name.endswith((".dist-info", ".egg-info")):
                paths.append(Path(dist.locate_file(file)))
                break
        records.append({"name": dist.name, "version": dist.version, "files": [file_stamp(p) for p in paths]})
    if destination.exists():
        records.extend(json.loads(destination.read_text(encoding="utf-8")))
    destination.write_text(json.dumps(records), encoding="utf-8")


def check(name, manifest=None):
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
        from .image_watermark import inpaint_crop

        inpaint_crop(np.zeros((32, 32, 3), np.uint8), np.zeros((32, 32), np.uint8))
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
        if manifest:
            script += ("; from open_mediakit.selfcheck import record_packages; "
                       f"record_packages(Path({str(manifest)!r}))")
        subprocess.run([runtime_python(), "-c", script], check=True, timeout=120)
    if manifest:
        record_packages(manifest)
    print("本地文件、模型加载与运行依赖检查通过", flush=True)


if __name__ == "__main__":
    os.environ.update(HF_HUB_OFFLINE="1", TRANSFORMERS_OFFLINE="1", MODELSCOPE_OFFLINE="1")
    check(sys.argv[1], Path(sys.argv[2]) if len(sys.argv) > 2 else None)
