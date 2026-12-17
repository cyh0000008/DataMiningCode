"""Measure Fx brake torque response delay on a common time axis in seconds."""
from dataclasses import dataclass

import numpy as np


DELAY_LIMIT_S = 0.250
DRIVE_RISE_LIMIT_S = 0.350
DRIVE_FALL_LIMIT_S = 0.300


def response_delay_limit(direction, drive=False):
    if not drive:
        return DELAY_LIMIT_S
    return DRIVE_RISE_LIMIT_S if direction > 0 else DRIVE_FALL_LIMIT_S
BASELINE_S = 0.150
CONFIRM_S = 0.060
OBSERVATION_S = 1.0
MAX_SAMPLE_GAP_S = 0.100
MIN_REQUEST_NM = 50.0
MIN_RESPONSE_NM = 20.0
CROSSING_FRACTION = 0.20
RESPONSE_NOISE_MULTIPLIER = 3.0


def slow_response_limit(direction, drive, powertrain_type):
    return response_delay_limit(direction, drive and powertrain_type == "ICE")


@dataclass(frozen=True)
class BrakeResponse:
    direction: int
    request_time: float
    response_time: float
    request_level: float
    response_level: float

    @property
    def delay_s(self):
        return max(0.0, self.response_time - self.request_time)


@dataclass(frozen=True)
class BrakeTorqueDeviation:
    direction: int
    request_time: float
    response_time: float
    target_nm: float
    response_nm: float
    limit_nm: float
    excess_nm: float


def _crossing(time, delta, level, start, end):
    first = None
    for index in range(start, end):
        if delta[index] < level:
            first = None
            continue
        if first is None:
            first = index
        if time[index] - time[first] >= CONFIRM_S - 1e-9:
            if first > start and delta[first - 1] < level:
                fraction = (level - delta[first - 1]) / (delta[first] - delta[first - 1])
                return float(time[first - 1] + fraction * (time[first] - time[first - 1]))
            return float(time[first])
    return None


def measure_brake_response(time, request, response, active, brake_type, denied, brake_state, epb_state,
                           *, mode="slow", request_end_time=None):
    eligible = (np.asarray(active) == 1) & (np.asarray(brake_type) == 6) & (np.asarray(denied) == 0)
    command = eligible & (np.asarray(request) > 0)
    normal = command & ((np.asarray(brake_state) == 1) | (np.asarray(epb_state) == 1))
    return _measure_torque_response(time, request, response, command, normal,
                                    np.asarray(denied) == 0, mode, drive=False, observation_gate=eligible,
                                    request_end_time=request_end_time)


def measure_drive_response(time, request, response, active, request_status, *, mode="slow", request_end_time=None):
    normal = (np.asarray(active) == 1) & (np.asarray(request_status) == 1)
    return _measure_torque_response(time, request, response, normal, normal, normal, mode, drive=True,
                                    request_end_time=request_end_time)


def _measure_torque_response(time, request, response, command, normal, eligible, mode, *, drive,
                             observation_gate=None, request_end_time=None):
    if mode not in {"slow", "overshoot", "insufficient"}:
        raise ValueError(f"Unknown torque response mode: {mode}")
    time, request, response = (np.asarray(values, dtype=float) for values in (time, request, response))
    valid = np.isfinite(time) & np.isfinite(request) & np.isfinite(response) & eligible
    boundaries = np.flatnonzero(
        ~(valid[1:] & valid[:-1]) | (np.diff(time) > MAX_SAMPLE_GAP_S) | (np.diff(time) <= 0)
    ) + 1
    measurements = []
    unavailable = 0
    for indices in np.split(np.arange(len(time)), boundaries):
        if len(indices) < 4 or not valid[indices].all():
            continue
        t, q, r = time[indices], request[indices], response[indices]
        is_command, is_normal = command[indices], normal[indices]
        gate_breaks = np.flatnonzero(~observation_gate[indices]) if observation_gate is not None else []
        edges = np.flatnonzero(np.abs(np.diff(q)) >= 1.0) + 1
        if not edges.size:
            continue
        signs = np.sign(q[edges] - q[edges - 1])
        cuts = np.flatnonzero((signs[1:] != signs[:-1]) | (np.diff(t[edges]) > BASELINE_S)) + 1
        runs = np.split(edges, cuts)
        for ordinal, run in enumerate(runs):
            start, last = int(run[0]), int(run[-1])
            if request_end_time is not None and t[start] > request_end_time:
                break
            direction = int(np.sign(q[start] - q[start - 1]))
            base = int(np.searchsorted(t, t[start - 1] - BASELINE_S))
            if start - base < 3 or t[start - 1] - t[base] < CONFIRM_S:
                continue
            next_start = int(runs[ordinal + 1][0]) if ordinal + 1 < len(runs) else len(t)
            gate_break = np.searchsorted(gate_breaks, start)
            if gate_break < len(gate_breaks):
                next_start = min(next_start, int(gate_breaks[gate_break]))
            if last >= next_start:
                continue
            if direction > 0:
                confirmation_end = min(next_start, np.searchsorted(
                    t, t[start] + OBSERVATION_S, side="right",
                ))
                if not is_command[start:last + 1].all() or not is_normal[start:confirmation_end].any():
                    continue
            elif not is_normal[start - 1]:
                continue
            q0, r0 = float(np.median(q[base:start])), float(np.median(r[base:start]))
            amplitude = float(direction * (q[last] - q0))
            if amplitude < MIN_REQUEST_NM:
                continue
            q_level = CROSSING_FRACTION * amplitude
            request_slice = slice(start - 1, next_start)
            request_time = _crossing(
                t[request_slice], direction * (q[request_slice] - q0), q_level, 0, next_start - start + 1,
            )
            if request_time is None:
                unavailable += 1
                continue
            limit = min(next_start, int(np.searchsorted(t, request_time + OBSERVATION_S, side="right")))
            if mode != "slow":
                # Assess the final request level; allow the normal response delay
                # before judging insufficient torque.
                settle_s = response_delay_limit(direction, drive) if mode == "insufficient" else 0.0
                first = int(np.searchsorted(t, t[last] + settle_s - 1e-9))
                last_allowed = min(next_start, int(np.searchsorted(
                    t, t[last] + OBSERVATION_S, side="right",
                )))
                if first >= last_allowed or t[last_allowed - 1] - t[first] < CONFIRM_S - 1e-9:
                    unavailable += 1
                    continue
                target = float(q[last])
                tolerance = max(200.0, 0.10 * target)
                sign = 1 if mode == "overshoot" else -1
                bound = target + sign * tolerance
                window = slice(first, last_allowed)
                error = sign * (r[window] - bound)
                crossing = _crossing(t[window], error, 1e-9, 0, len(error))
                if crossing is None:
                    measurements.append(None)
                else:
                    worst = first + int(np.argmax(error))
                    measurements.append(BrakeTorqueDeviation(
                        direction, request_time, crossing, target, float(r[worst]),
                        bound, float(np.max(error)),
                    ))
                continue
            response_axis = t[base:limit]
            r_delta = direction * (r[base:limit] - r0)
            # A brief pulse does not establish a usable response amplitude.
            intervals = np.searchsorted(t, t[start:limit] + CONFIRM_S - 1e-9)
            levels = [min(r_delta[i - base:end + 1 - base]) for i, end in enumerate(intervals, start)
                      if end < limit]
            magnitude = max(levels, default=0.0)
            noise = float(np.median(np.abs(r[base:start] - r0))) * 1.4826
            if magnitude < max(MIN_RESPONSE_NM, RESPONSE_NOISE_MULTIPLIER * noise):
                unavailable += 1
                continue
            r_level = CROSSING_FRACTION * float(magnitude)
            response_time = _crossing(response_axis, r_delta, r_level, 0, len(response_axis))
            if response_time is None or response_time < request_time - 1e-9:
                unavailable += 1
                continue
            measurements.append(BrakeResponse(
                direction, request_time, response_time, q0 + direction * q_level,
                r0 + direction * r_level,
            ))
    return measurements, unavailable
