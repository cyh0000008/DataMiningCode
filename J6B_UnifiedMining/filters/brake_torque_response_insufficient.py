from filters.brake_torque_response_slow import BrakeTorqueResponseSlow


class BrakeTorqueResponseInsufficient(BrakeTorqueResponseSlow):
    name = "brake_torque_response_insufficient"
    mode = "insufficient"


def create_metric():
    return BrakeTorqueResponseInsufficient()
