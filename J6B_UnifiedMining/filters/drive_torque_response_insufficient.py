from filters.drive_torque_response_slow import DriveTorqueResponse


class DriveTorqueResponseInsufficient(DriveTorqueResponse):
    name = "drive_torque_response_insufficient"
    mode = "insufficient"


def create_metric():
    return DriveTorqueResponseInsufficient()
