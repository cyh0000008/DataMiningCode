BRAKE_INTERFACES = ("Fx", "Ax")
AX_METRICS = frozenset({"stop_jerk", "acc_brake_rapid_toggle_decel_jump_count"})


def normalize_brake_interface(value="Fx"):
    text = str(value).strip().lower()
    if text not in {"fx", "ax"}:
        raise ValueError("制动接口必须为 Fx 或 Ax")
    return "Fx" if text == "fx" else "Ax"


def metric_matches_interface(name, interface="Fx"):
    return (name in AX_METRICS) == (normalize_brake_interface(interface) == "Ax")
