import json
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
KNOWLEDGE = Path(os.environ.get("AT_KNOWLEDGE_DIR") or ROOT / "knowledge").resolve()
PROFILES = [
    json.loads(path.read_text("utf-8"))
    for path in sorted(KNOWLEDGE.glob("*.json"))
]
if not PROFILES:
    raise ValueError(f"知识目录没有型号资料：{KNOWLEDGE}")
DEFAULT = next((profile for profile in PROFILES if profile["model"] == "EC800M-CN"), PROFILES[0])
PROFILE = {key: value for key, value in DEFAULT.items() if key != "commands"}
COMMANDS = DEFAULT["commands"]


def find_profile(model, platform=None):
    matches = [
        profile for profile in PROFILES
        if (platform is None or profile["platform"].upper() == platform.upper())
        and model.upper() in {name.upper() for name in
                              [profile["model"], *profile.get("model_aliases", [])]}
    ]
    return matches[0] if len(matches) == 1 else None


def lookup(command="", model="EC800M-CN", platform="ASR", firmware=""):
    profile = find_profile(model, platform)
    if profile is None:
        raise ValueError("未收录该型号或平台，不能推断兼容性")
    commands = profile["commands"]
    if command and command.upper() not in commands:
        raise ValueError("未收录此命令形式")
    entries = {command.upper(): commands[command.upper()]} if command else commands
    return dict(profile, requested_firmware=firmware, commands=entries)
