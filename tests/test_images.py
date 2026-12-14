import json
import subprocess
import sys

import numpy as np
from PIL import Image
import pytest

from open_mediakit.image_compress import compress_image
from open_mediakit.image_edit import edit_image, export_image
from open_mediakit.image_watermark import remove_image_watermark


@pytest.fixture
def source(tmp_path):
    path = tmp_path / "输入图片.png"
    pixels = np.zeros((40, 60, 4), dtype=np.uint8)
    pixels[..., 0] = 200
    pixels[..., 3] = 180
    pixels[0, 0] = [0, 255, 0, 255]
    Image.fromarray(pixels).save(path)
    return path


def test_compression_preserves_alpha_and_aspect(source, tmp_path):
    output = tmp_path / "small.png"
    compress_image(source, output, longest_edge=30)
    with Image.open(output) as image:
        assert image.size == (30, 20)
        assert image.mode == "RGBA"
        assert image.getpixel((10, 10))[3] == 180


def test_edit_rotation_color_and_transparent_lasso(source, tmp_path):
    rotated = tmp_path / "rotated.png"
    edit_image(source, rotated, rotation=90)
    with Image.open(rotated) as image:
        assert image.size == (40, 60)
        assert image.getpixel((39, 0)) == (0, 255, 0, 255)
    selected = tmp_path / "lasso.png"
    edit_image(source, selected, lasso=[(0, 0), (30, 0), (0, 30)], brightness=10)
    with Image.open(selected) as image:
        assert image.size == (30, 30)
        assert image.getpixel((29, 29))[3] == 0
        assert image.getpixel((5, 5)) == (220, 0, 0, 180)


def test_crop_bounds_byte_caps_and_no_overwrite(source, tmp_path):
    output = tmp_path / "export.jpg"
    result = export_image(source, output, crop=(10, 5, 40, 30), max_width=20, max_bytes=1000)
    assert (result["width"], result["height"]) == (20, 15)
    assert output.stat().st_size <= 1000
    original = output.read_bytes()
    with pytest.raises(ValueError, match="已存在"):
        edit_image(source, output)
    assert output.read_bytes() == original
    with pytest.raises(ValueError, match="不能覆盖"):
        edit_image(source, source)
    with pytest.raises(ValueError, match="字节上限"):
        export_image(source, tmp_path / "too-small.png", max_bytes=1)
    assert not (tmp_path / "too-small.png").exists()
    with pytest.raises(ValueError, match="超出"):
        edit_image(source, tmp_path / "bad.png", crop=(0, 0, 1000, 1000))


def test_inpainting_changes_only_selected_pixels(source, tmp_path, monkeypatch):
    from open_mediakit import image_watermark
    monkeypatch.setattr(image_watermark, "inpaint_crop", lambda image, mask: np.full_like(image, 50))
    output = tmp_path / "repaired.png"
    remove_image_watermark(source, output, region=(0.25, 0.5, 0.25, 0.5))
    before, after = np.array(Image.open(source)), np.array(Image.open(output))
    mask = np.ones(before.shape[:2], dtype=bool)
    mask[10:20, 15:30] = False
    np.testing.assert_array_equal(before[mask], after[mask])
    np.testing.assert_array_equal(before[..., 3], after[..., 3])
    assert (after[10:20, 15:30, :3] == 50).all()


def test_cli_image_edit_format_and_size(source, tmp_path):
    output = tmp_path / "cli.webp"
    result = subprocess.run([sys.executable, "-m", "open_mediakit", "image-edit", str(source),
                             "-o", str(output), "--longest-edge", "20", "--max-bytes", "5000"],
                            check=True, capture_output=True, text=True)
    assert json.loads(result.stdout)["width"] == 20
    assert Image.open(output).format == "WEBP"
