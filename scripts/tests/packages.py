"""Make LPK and WPK packages from loose models, the way Live2DViewerEX stores them."""
from __future__ import annotations

import hashlib
import json
import zipfile
from pathlib import Path

from app.studio.utils import decrypt, genkey, hashed_filename

MODEL_ID = "fuwamado.test"


def write_lpk(model: Path, target: Path, *, character: str = "", steam: bool = False) -> Path:
    """An encrypted package (STD2_0, or STM_1_0 with its config.json) of one model JSON and all it names."""
    character = character or model.name.split(".")[0]
    config = {"fileId": "1234567890", "metaData": "meta", "title": character, "type": 0}
    names: dict[Path, str] = {}

    def key(name: str) -> int:
        return genkey(MODEL_ID + config["fileId"] + name + config["metaData"] if steam else MODEL_ID + name)

    with zipfile.ZipFile(target, "w") as package:
        def add(name: str, data: bytes) -> str:
            hashed = hashlib.md5(name.encode()).hexdigest() + ".bin3"
            package.writestr(hashed, decrypt(key(hashed), data))  # the cipher is its own inverse
            return hashed

        def pack(value):
            if isinstance(value, dict):
                return {k: pack(v) for k, v in value.items()}
            if isinstance(value, list):
                return [pack(v) for v in value]
            if isinstance(value, str) and value and (path := model.parent / value).is_file():
                if path not in names:
                    names[path] = add(value, path.read_bytes())
                return names[path]
            return value

        entry = add(model.name, json.dumps(pack(json.loads(model.read_text(encoding="utf-8-sig")))).encode())
        mlve = {"id": MODEL_ID, "type": "STM_1_0" if steam else "STD2_0", "encrypt": "true",
                "list": [{"character": character, "costume": [{"name": "", "path": entry}]}]}
        package.writestr(hashed_filename("config.mlve"), json.dumps(mlve))
    if steam:
        (target.parent / "config.json").write_text(json.dumps(config), encoding="utf-8")
    return target


def write_wpk(lpk: Path, config: Path, target: Path) -> Path:
    with zipfile.ZipFile(target, "w") as package:
        package.write(lpk, lpk.name)
        package.write(config, "config.json")
    return target
