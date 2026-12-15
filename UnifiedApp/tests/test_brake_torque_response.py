import numpy as np

from mining_common.brake_torque_response import DELAY_LIMIT_S, measure_brake_response


def test_delayed_release_is_measured_after_request_has_returned_to_zero():
    time = np.arange(0, 4, .01)
    request = np.where((time >= .5) & (time < 2), 200, 0)
    response = np.where((time >= .65) & (time < 2.31), 140, 0)
    active = request > 0
    measured, unavailable = measure_brake_response(
        time, request, response, active, 6 * active, np.zeros_like(time),
        active, np.zeros_like(time),
    )

    assert unavailable == 0
    assert [event.direction for event in measured] == [1, -1]
    assert measured[0].delay_s < DELAY_LIMIT_S
    assert measured[1].response_time > 2
    assert measured[1].delay_s > DELAY_LIMIT_S
    np.testing.assert_allclose([item.delay_s for item in measured], [.15, .31])


def test_constant_request_does_not_generate_a_delay_event():
    time = np.arange(0, 2, .01)
    measured, unavailable = measure_brake_response(
        time, np.full(time.shape, 200), np.full(time.shape, 140),
        np.ones_like(time), np.full(time.shape, 6), np.zeros_like(time),
        np.ones_like(time), np.zeros_like(time),
    )
    assert (measured, unavailable) == ([], 0)


def test_deviation_uses_absolute_floor_and_relative_tolerance():
    time = np.arange(0, 2, .01)
    active = time >= .5
    for target, actual, mode, expected in (
        (1000, 1250, "overshoot", False),
        (1000, 1251, "overshoot", True),
        (1000, 749, "insufficient", True),
        (1000, 750, "insufficient", False),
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
