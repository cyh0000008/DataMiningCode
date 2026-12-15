from filters.brake_torque_response_slow import BrakeTorqueResponseSlow


class BrakeTorqueResponseOvershoot(BrakeTorqueResponseSlow):
    name = "brake_torque_response_overshoot"
    mode = "overshoot"


def create_metric():
    return BrakeTorqueResponseOvershoot()
