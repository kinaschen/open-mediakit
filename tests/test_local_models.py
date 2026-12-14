"""Opt-in real inference checks using locally prepared weights, never downloads."""
import os
import socket

import numpy as np
import pytest

pytestmark = pytest.mark.skipif(os.environ.get("OPEN_MEDIAKIT_TEST_MODELS") != "1",
                                reason="set OPEN_MEDIAKIT_TEST_MODELS=1 for local inference checks")


def test_five_local_model_backends(monkeypatch):
    torch = pytest.importorskip("torch")
    torch.set_num_threads(2)

    def deny_network(*args, **kwargs):
        raise AssertionError("network is disabled during model checks")
    monkeypatch.setattr(socket.socket, "connect", deny_network)
    from open_mediakit.models import check_models, model_file
    assert all(item["status"] == "ok" for item in check_models())

    from open_mediakit.realesrgan_lite.engine import LocalUpscaler
    enhancer = LocalUpscaler(device="cpu")
    assert enhancer.enhance(np.full((16, 16, 3), 80, np.uint8), (32, 32)).shape == (32, 32, 3)
    enhancer.close()

    from open_mediakit.sttn_lite import STTNLite
    sttn = STTNLite(model_file("infer_model.pth"), device="cpu")
    assert len(sttn.inpaint_crop([np.full((24, 128, 3), 80, np.uint8) for _ in range(6)])) == 6
    del sttn

    from open_mediakit.image_watermark import inpaint_crop
    image = np.full((32, 32, 3), 100, np.uint8)
    mask = np.zeros((32, 32), np.uint8)
    mask[12:20, 12:20] = 255
    assert inpaint_crop(image, mask).shape == image.shape

    from open_mediakit.face_parsing import FaceParser
    parser = FaceParser()
    parser.net.setInput(np.zeros((1, 3, 512, 512), np.float32))
    assert parser.net.forward().shape[-2:] == (512, 512)

    from open_mediakit.video_face_blur import YuNetFaceDetector
    assert YuNetFaceDetector().detect(np.zeros((64, 64, 3), np.uint8)) == ()
