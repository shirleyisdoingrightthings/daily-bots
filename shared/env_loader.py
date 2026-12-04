"""
env_loader.py — 统一的 .env 与 macOS LaunchAgent plist 环境变量加载器。

优先级（已有环境变量永远优先，不覆盖）：
  1. 当前进程已有环境变量（如 FORCE_RUN=1）
  2. Bot 局部 <bot_dir>/.env
  3. 可选 macOS LaunchAgent plist（BOT_PLIST 或 BOT_PLIST_PREFIX）
  4. shared/.env 与仓库根目录 .env
"""

from __future__ import annotations

import os
import plistlib
import re
from pathlib import Path

SHARED_DIR = Path(__file__).resolve().parent
REPO_ROOT = SHARED_DIR.parent


def parse_dotenv(path: Path | str) -> dict[str, str]:
    """解析标准 .env 文件（支持 export 前缀、单双引号与 CRLF）。"""
    p = Path(path)
    if not p.is_file():
        return {}
    out: dict[str, str] = {}
    for raw in p.read_text(encoding="utf-8", errors="replace").splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        line = re.sub(r"^export\s+", "", line)
        m = re.match(r"^([A-Za-z_][A-Za-z0-9_]*)=(.*)$", line)
        if not m:
            continue
        k, v = m.group(1), m.group(2).strip()
        if len(v) >= 2 and ((v[0] == '"' and v[-1] == '"') or (v[0] == "'" and v[-1] == "'")):
            v = v[1:-1]
        out[k] = v
    return out


def load_plist_env(plist_path: Path | str) -> dict[str, str]:
    """用 Python 标准库 plistlib 读取 macOS LaunchAgent EnvironmentVariables（零外部依赖）。"""
    p = Path(plist_path)
    if not p.is_file():
        return {}
    try:
        with p.open("rb") as fh:
            data = plistlib.load(fh)
        env_map = data.get("EnvironmentVariables") or {}
        return {str(k): str(v) for k, v in env_map.items() if isinstance(k, str) and v is not None}
    except Exception:
        return {}


def build_bot_env(
    bot_dir: Path | str,
    bot_id: str,
    *,
    base_env: dict[str, str] | None = None,
    repo_root: Path | str = REPO_ROOT,
    plist_fallbacks: tuple[str, ...] = (),
) -> dict[str, str]:
    """按固定优先级构造子进程环境变量（已有环境变量永远优先，不覆盖）。"""
    bdir = Path(bot_dir)
    root = Path(repo_root)
    env = dict(os.environ if base_env is None else base_env)

    def _merge(pairs: dict[str, str]) -> None:
        for k, v in pairs.items():
            if k not in env and v.strip():
                env[k] = v

    # 1. Bot 局部 .env
    _merge(parse_dotenv(bdir / ".env"))

    # 2. 可选 macOS LaunchAgent plist（优先主 bot_id，缺失时回退兼容旧命名）
    shared_env = parse_dotenv(root / "shared" / ".env")
    root_env = parse_dotenv(root / ".env")
    plist_paths: list[Path] = []
    explicit_plist = env.get("BOT_PLIST", "").strip()
    if explicit_plist:
        plist_paths.append(Path(explicit_plist).expanduser())
    else:
        prefix = (
            env.get("BOT_PLIST_PREFIX")
            or shared_env.get("BOT_PLIST_PREFIX")
            or root_env.get("BOT_PLIST_PREFIX")
            or ""
        ).strip()
        if prefix and bot_id:
            la_dir = Path.home() / "Library" / "LaunchAgents"
            for bid in (bot_id, *plist_fallbacks):
                cand = la_dir / f"{prefix}.{bid}.plist"
                if cand.is_file():
                    plist_paths.append(cand)
                    break
    for pp in plist_paths:
        _merge(load_plist_env(pp))

    # 3. 共享与根目录 .env 兜底
    _merge(shared_env)
    _merge(root_env)
    return env


def read_env_value(
    var_name: str,
    *,
    env: dict[str, str] | None = None,
    dotenv_paths: tuple[Path | str, ...] | list[Path | str] | None = None,
) -> str:
    """按 环境变量 -> dotenv_paths 顺序读取单个配置值（自动支持 export 前缀与引号剥离）。"""
    src_env = os.environ if env is None else env
    val = (src_env.get(var_name) or "").strip()
    if val:
        return val
    paths = dotenv_paths if dotenv_paths is not None else (SHARED_DIR / ".env", REPO_ROOT / ".env")
    for p in paths:
        cand = (parse_dotenv(p).get(var_name) or "").strip()
        if cand:
            return cand
    return ""
