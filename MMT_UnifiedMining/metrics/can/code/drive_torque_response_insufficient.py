from metrics.can.code.brake_torque_response_slow import (
    DRIVE_PLOT_SIGNALS as PLOT_SIGNALS, build_measurement_session as build_torque_session,
    run_brake_response,
)


METRIC_CATEGORY = "MPI"


def build_measurement_session(context):
    return build_torque_session(context, PLOT_SIGNALS)


def __run_haoran_data_run__(folder_context):
    return run_brake_response(folder_context, "insufficient", drive=True)
