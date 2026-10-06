"""配置加载与路径解析。

所有相对路径一律锚定**仓库根目录**（本文件的上上级），绝不依赖当前工作目录 ——
launchd 启动进程时的 CWD 是不可靠的。
"""

import json
from pathlib import Path


class ConfigError(Exception):
    """配置缺失或格式错误。"""


def repo_root():
    """仓库根目录：catl/config.py -> catl/ -> 仓库根。"""
    return Path(__file__).resolve().parents[1]


def load_config(path=None):
    """读取 config.json 并做最基本的校验。"""
    cfg_path = Path(path) if path else repo_root() / "config.json"
    if not cfg_path.exists():
        raise ConfigError("找不到配置文件: %s" % cfg_path)
    try:
        with open(cfg_path, encoding="utf-8") as fh:
            cfg = json.load(fh)
    except json.JSONDecodeError as exc:
        raise ConfigError("配置文件不是合法 JSON: %s (%s)" % (cfg_path, exc))

    for key in ("ticker", "paths"):
        if key not in cfg:
            raise ConfigError("配置缺少必需字段: %s" % key)
    cfg["_config_path"] = str(cfg_path)
    return cfg


def resolve_path(cfg, key):
    """把 cfg['paths'][key] 解析为绝对路径（相对路径锚定仓库根）。"""
    try:
        raw = cfg["paths"][key]
    except KeyError:
        raise ConfigError("配置缺少 paths.%s" % key)
    p = Path(raw).expanduser()
    return p if p.is_absolute() else (repo_root() / p)


def resolve_all_paths(cfg):
    """一次性解析所有声明的输出路径。"""
    return dict((key, resolve_path(cfg, key)) for key in cfg["paths"])
