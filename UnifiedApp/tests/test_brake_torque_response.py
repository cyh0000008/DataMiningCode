import numpy as np

from mining_common.brake_torque_response import (
    DELAY_LIMIT_S, measure_brake_response, measure_drive_response, slow_response_limit,
)


def test_delayed_release_is_measured_after_request_has_returned_to_zero():
    time = np.arange(0, 4, .01)
    request = np.where((time >= .5) & (time < 2), 200, 0)
    response = np.where((time >= .65) & (time < 2.31), 140, 0)
    active = time >= .5
    measured, unavailable = measure_brake_response(
        time, request, response, active, 6 * active, np.zeros_like(time),
        request > 0, np.zeros_like(time),
    )

    assert unavailable == 0
    assert [event.direction for event in measured] == [1, -1]
    assert measured[0].delay_s < DELAY_LIMIT_S
    assert measured[1].response_time > 2
    assert measured[1].delay_s > DELAY_LIMIT_S
    np.testing.assert_allclose([item.delay_s for item in measured], [.15, .31])


def test_brake_gate_loss_at_release_prevents_overshoot_case():
    time = np.arange(0, 4, .01)
    request = np.where((time >= .5) & (time < 2), 1000, 0)
    response = np.where((time >= .65) & (time < 2.31), 900, 0)
    one = np.ones_like(time)
    zero = np.zeros_like(time)
    for active, brake_type, denied in (
        (time < 2, one * 6, zero),
        (one, np.where(time < 2, 6, 1), zero),
        (one, one * 6, time >= 2),
    ):
        measured, _ = measure_brake_response(
            time, request, response, active, brake_type, denied, request > 0, zero, mode="overshoot",
        )
        assert measured == [None]


def test_constant_request_does_not_generate_a_delay_event():
    time = np.arange(0, 2, .01)
    measured, unavailable = measure_brake_response(
        time, np.full(time.shape, 200), np.full(time.shape, 140),
        np.ones_like(time), np.full(time.shape, 6), np.zeros_like(time),
        np.ones_like(time), np.zeros_like(time),
    )
    assert (measured, unavailable) == ([], 0)


def test_drive_gate_loss_during_response_cuts_observation_for_all_modes():
    time = np.arange(0, 2, .01)
    request = np.where(time >= .5, 1000, 0)
    response = np.where(time >= .85, 1250, 0)
    one = np.ones_like(time)
    for active, status in ((time < .7, one), (one, np.where(time < .7, 1, 2))):
        for mode in ("slow", "overshoot", "insufficient"):
            measured, _ = measure_drive_response(time, request, response, active, status, mode=mode)
            assert not any(item is not None for item in measured)


def test_continuation_can_complete_response_without_counting_new_request():
    time = np.arange(0, 3, .01)
    request = np.where((time >= .5) & (time < 2), 1000, 0)
    response = np.where((time >= .85) & (time < 2.3), 1000, 0)
    flags = np.ones_like(time)
    measured, unavailable = measure_drive_response(
        time, request, response, flags, flags, request_end_time=.7,
    )
    assert unavailable == 0
    assert len(measured) == 1
    assert measured[0].request_time < .7 < measured[0].response_time


def test_deviation_uses_absolute_floor_and_relative_tolerance():
    time = np.arange(0, 2, .01)
    active = time >= .5
    for target, actual, mode, expected in (
        (1000, 1200, "overshoot", False),
        (1000, 1201, "overshoot", True),
        (1000, 799, "insufficient", True),
        (1000, 800, "insufficient", False),
        (4000, 4300, "overshoot", False),
        (4000, 4401, "overshoot", True),
        (4000, 3599, "insufficient", True),
    ):
        measured, unavailable = measure_brake_response(
            time, np.where(active, target, 0), np.where(time >= .65, actual, 0),
            active, 6 * active, np.zeros_like(time), active, np.zeros_like(time), mode=mode,
        )
        assert unavailable == 0 and len(measured) == 1
        assert (measured[0] is not None) == expected


def test_drive_uses_directional_delay_limits_and_200_nm_floor():
    time = np.arange(0, 4, .01)
    request = np.where((time >= .5) & (time < 2), 1000, 0)
    response = np.where((time >= .82) & (time < 2.32), 790, 0)
    flags = np.ones_like(time)
    measured, unavailable = measure_drive_response(time, request, response, flags, flags)
    assert unavailable == 0
    assert [item.delay_s > slow_response_limit(item.direction, True, "ICE") for item in measured] == [
        False, True,
    ]
    for powertrain in ("BEV", "PHEV", "EREV"):
        assert [slow_response_limit(direction, True, powertrain) for direction in (1, -1)] == [.25, .25]
        assert all(item.delay_s > slow_response_limit(item.direction, True, powertrain) for item in measured)
    insufficient, _ = measure_drive_response(time, request, response, flags, flags, mode="insufficient")
    assert insufficient[0].limit_nm == 800
    assert measure_drive_response(time, request, response, flags, flags * 2) == ([], 0)
