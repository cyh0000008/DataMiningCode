from can_heavy_braking_scenes import REQUIRED_SIGNALS, run

METRIC_CATEGORY = "MPI"
REQUIRES_BRAKING_SCENES = True


def __run_haoran_data_run__(folder_context):
    return run(folder_context, "follow_stop")
