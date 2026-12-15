from filters.brake_torque_response_slow import BrakeTorqueResponseSlow


class DriveTorqueResponse(BrakeTorqueResponseSlow):
    name = "drive_torque_response_slow"
    drive = True
    required_fields = ("control_drive_request_torque", "actual_drive_torque",
                       "drive_request_active", "acc_request_state")

    def measure(self, frame):
        from mining_common.brake_torque_response import measure_drive_response

        return measure_drive_response(frame.time_s, *(frame.col(field) for field in self.required_fields),
                                      mode=self.mode)


def create_metric():
    return DriveTorqueResponse()
