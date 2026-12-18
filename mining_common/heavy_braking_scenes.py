"""Scene names and exposure calculation for heavy braking MPI."""
import numpy as np

SCENE_NAMES = {'follow_stop': '跟车刹停重制动', 'follow': '跟车减速重制动', 'no_target': '无目标重制动', 'cutin': 'Cut-in重制动', 'redlight': '红灯停车重制动'}
PROFILE_SCENES = {
    "J6B": ("cutin", "follow_stop", "follow", "no_target"),
    "MMT": ("redlight", "follow_stop", "follow", "no_target"),
}
SCENE_RULES = {
    "cutin": "有效 Cut-in 标志所在区间",
    "follow_stop": "位于现有跟车刹停场景内",
    "follow": "有效前车跟随区间，已排除优先场景",
    "no_target": "目标信息有效且无当前前车",
    "redlight": "位于现有红灯刹停场景内",
}

def metric_key(scene):
    return f"acc_heavy_braking_{scene}_count"


def scene_mileage(time_s, speed_mps, labels, primary_length):
    time_s = np.asarray(time_s[:primary_length], dtype=float)
    speed = np.asarray(speed_mps[:primary_length], dtype=float)
    labels = np.asarray(labels[:primary_length])
    dt = np.diff(time_s)
    valid = (dt > 0) & (dt <= 0.3) & np.isfinite(speed[:-1]) & np.isfinite(speed[1:])
    valid &= (speed[:-1] >= 0) & (speed[1:] >= 0) & (labels[:-1] == labels[1:])
    distance = dt[valid] * (speed[:-1][valid] + speed[1:][valid]) / 2000.0
    return {scene: float(distance[labels[:-1][valid] == scene].sum()) for scene in SCENE_NAMES}
