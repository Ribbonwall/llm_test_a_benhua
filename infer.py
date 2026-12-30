"""Serial transcription of one directory into a new JSONL file."""

import argparse
import json
import os
import sys
import time
from pathlib import Path
from threading import TIMEOUT_MAX

from parser_core import PROFILES, efforts_for, log_path, parse_image


SUFFIXES = {".png", ".jpg", ".jpeg", ".webp"}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--images", type=Path, required=True, help="图片目录（不递归）")
    parser.add_argument("--output", type=Path, required=True, help="新建 JSONL 路径，不覆盖已有文件")
    parser.add_argument("--profile", choices=PROFILES, default="full")
    parser.add_argument("--effort", choices=efforts_for(os.getenv("VLM_MODEL", "").strip()),
                        help="推理强度（默认使用当前模型支持的最高档）")
    parser.add_argument("--raw-tex", action="store_true", help="保留原始 TeX，不规范化上下标")
    parser.add_argument("--interval", type=float, default=0.0, help="两张图片之间的冷却秒数（默认 0）")
    args = parser.parse_args(argv)
    if not 0 <= args.interval < TIMEOUT_MAX:
        parser.error("--interval 必须为非负有限秒数且不超过系统等待上限。")
    try:
        if not args.images.is_dir():
            parser.error("图片目录不存在或不可访问。")
        images = sorted(path for path in args.images.iterdir() if path.suffix.lower() in SUFFIXES and path.is_file())
        if not images:
            parser.error("目录中未找到 PNG、JPG、JPEG 或 WebP 图片。")
        ids = set()
        for path in images:
            if not path.stem.strip() or path.stem in ids:
                parser.error("图片文件名去掉扩展名后不能为空或重复。")
            path.stem.encode("utf-8")
            ids.add(path.stem)
        if str(args.output.resolve()).casefold() == str(log_path().resolve()).casefold():
            parser.error("输出路径不能与日志路径相同。")
        args.output.parent.mkdir(parents=True, exist_ok=True)
        errors = 0
        with args.output.open("x", encoding="utf-8") as output:
            for index, path in enumerate(images):
                if index and args.interval:
                    time.sleep(args.interval)
                try:
                    data = path.read_bytes()
                except OSError:
                    data = b""  # Emit a failed row even if a file disappears mid-batch.
                row = parse_image(data, path.stem, args.profile, raw_tex=args.raw_tex, effort=args.effort)
                output.write(json.dumps(row, ensure_ascii=False, allow_nan=False) + "\n")
                output.flush()
                if row["status"] == "error" or not row["meta"]["log_written"]:
                    errors += 1
    except FileExistsError:
        parser.error("输出文件已存在或父目录冲突，不会覆盖。")
    except (OSError, UnicodeError, RuntimeError):
        parser.error("无法读取目录或写入结果，请检查路径、编码与权限。")
    if errors:
        print(f"{errors}/{len(images)} 条转录或日志写入失败，请检查结果的 meta 字段。", file=sys.stderr)
    return int(errors > 0)


if __name__ == "__main__":
    sys.exit(main())
