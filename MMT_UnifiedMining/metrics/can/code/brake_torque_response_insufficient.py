from metrics.can.code.brake_torque_response_slow import PLOT_SIGNALS, build_measurement_session, run_brake_response


METRIC_CATEGORY = "MPI"


def __run_haoran_data_run__(folder_context):
    return run_brake_response(folder_context, "insufficient")
