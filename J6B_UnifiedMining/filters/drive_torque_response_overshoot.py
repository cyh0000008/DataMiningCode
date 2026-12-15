from filters.drive_torque_response_slow import DriveTorqueResponse


class DriveTorqueResponseOvershoot(DriveTorqueResponse):
    name = "drive_torque_response_overshoot"
    mode = "overshoot"


def create_metric():
    return DriveTorqueResponseOvershoot()
