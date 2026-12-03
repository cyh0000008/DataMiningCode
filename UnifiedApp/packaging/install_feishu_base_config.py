"""Install the target table defaults for the user running the Linux updater."""

from pathlib import Path


def install(directory: Path) -> bool:
    defaults = Path(__file__).with_name("feishu_base_defaults.json").read_text(encoding="utf-8")
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    path = directory / "feishu_base.json"
    try:
        with path.open("x", encoding="utf-8") as stream:
            stream.write(defaults)
    except FileExistsError:
        return False
    return True


if __name__ == "__main__":
    directory = Path.home() / ".unified_mining_app"
    if install(directory):
        print(f"[飞书多维表格] 已安装目标表配置：{directory / 'feishu_base.json'}")
    else:
        print("[飞书多维表格] 保留已有目标表配置。")
