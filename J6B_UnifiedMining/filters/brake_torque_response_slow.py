from __future__ import annotations

import numpy as np

from metric_utils import BaseMetric, MetricEvent, result_from_events


class BrakeTorqueResponseSlow(BaseMetric):
    name = "brake_torque_response_slow"
    mode = "slow"
    drive = False
    category = "MPI"
    result_mode = "event_count"
    inputs = (
        "control_brake_request_torque", "actual_brake_torque",
        "brake_request_active", "brake_request_type", "brake_request_denied",
        "brake_system_response", "epb_brake_response",
    )

    @property
    def required_fields(self):
        mandatory = self.inputs[:5]
        return mandatory if self.powertrain_type == "ICE" else (*mandatory, "actual_drive_torque")

    def measure(self, frame):
        from mining_common.brake_torque_response import measure_brake_response

        if not any(frame.has(field) for field in self.inputs[5:]):
            result = result_from_events(self.name, self.category, frame, 0, [],
                                        result_mode=self.result_mode)
            result.status = "SKIPPED"
            result.details.append("Missing both hydraulic and EPB brake response status signals")
            return result
        request, response, *states = (frame.col(field, np.nan) for field in self.inputs)
        if self.powertrain_type != "ICE":
            response = response + np.maximum(0.0, -frame.col("actual_drive_torque", np.nan))
        return measure_brake_response(frame.time_s, request, response, *states, mode=self.mode)

    def evaluate(self, frame):
        from mining_common.brake_torque_response import slow_response_limit

        measured = self.measure(frame)
        if not isinstance(measured, tuple):
            return measured
        measurements, unavailable = measured
        label = "Drive" if self.drive else "Brake"
        if self.mode != "slow":
            events = [
                MetricEvent(
                    start_s=item.request_time, end_s=item.response_time,
                    severity=item.excess_nm,
                    message=f"{label} torque outside tolerance by {item.excess_nm:.1f} Nm",
                    values={"value_time_s": item.response_time, "target_nm": item.target_nm,
                            "response_nm": item.response_nm, "limit_nm": item.limit_nm,
                            "direction": item.direction},
                )
                for item in measurements if item is not None
            ]
        else:
            events = [
                MetricEvent(
                    start_s=item.request_time, end_s=item.response_time,
                    severity=(item.delay_s - slow_response_limit(item.direction, self.drive, self.powertrain_type)) * 1000,
                    message=f"{label} torque response delay {item.delay_s * 1000:.1f} ms",
                    values={
                        "value_time_s": item.response_time,
                        "delay_ms": item.delay_s * 1000,
                        "request_crossing_nm": item.request_level,
                        "response_crossing_nm": item.response_level,
                        "direction": item.direction,
                    },
                )
                for item in measurements if item.delay_s > slow_response_limit(item.direction, self.drive, self.powertrain_type) + 1e-9
            ]
        result = result_from_events(self.name, self.category, frame, len(measurements), events,
                                    result_mode=self.result_mode)
        if unavailable:
            result.details.append(f"Unassessable {label.lower()} torque changes: {unavailable}")
            if not measurements:
                result.status = "SKIPPED"
        return result


def create_metric():
    return BrakeTorqueResponseSlow()
