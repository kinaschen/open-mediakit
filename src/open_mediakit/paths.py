"""Validate local input and publish outputs only after processing succeeds."""
from contextlib import contextmanager
from pathlib import Path
import tempfile


def input_file(value) -> Path:
    path = Path(value).expanduser().resolve()
    if not path.is_file():
        raise ValueError(f"输入文件不存在：{path}")
    return path


@contextmanager
def output_file(value, *, sources=()):
    target = Path(value).expanduser().resolve()
    if target in [Path(path).expanduser().resolve() for path in sources]:
        raise ValueError("输出路径不能覆盖输入文件")
    if target.exists():
        raise ValueError(f"输出文件已存在：{target}")
    target.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".mediakit-", dir=target.parent) as directory:
        temporary = Path(directory) / target.name
        yield temporary
        if not temporary.is_file() or temporary.stat().st_size == 0:
            raise RuntimeError("未生成有效输出文件")
        if target.exists():
            raise ValueError(f"输出文件已存在：{target}")
        temporary.replace(target)
