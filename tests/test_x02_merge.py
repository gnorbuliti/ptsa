import asyncio
from unittest.mock import patch

from ptsa.geospatial.geometry.enumeration import EPSG_Type
from ptsa.modules.sg.containers.train_line import TrainLineGeometry
from ptsa.modules.sg.x02 import MainRoutine, TaskType


def _run_scheduled_merge(routine: MainRoutine) -> None:
    async def run() -> None:
        routine.task_add(TaskType.TrainLine_Merge_2, routine.task_train_lines_merge_2)
        await routine.task_next()

    with patch.object(routine.tracker, "print_message"):
        asyncio.run(run())


def test_merge_2_recalculates_endpoint_indices_after_each_merge() -> None:
    routine = MainRoutine()
    routine.train_line_geometries = [
        TrainLineGeometry(EPSG_Type.EPSG_4326, [(0.0, 0.0), (0.001, 0.0)]),
        TrainLineGeometry(EPSG_Type.EPSG_4326, [(0.00101, 0.0), (0.002, 0.0)]),
        TrainLineGeometry(EPSG_Type.EPSG_4326, [(1.0, 0.0), (1.001, 0.0)]),
        TrainLineGeometry(EPSG_Type.EPSG_4326, [(1.00101, 0.0), (1.002, 0.0)]),
    ]

    _run_scheduled_merge(routine)

    assert len(routine.train_line_geometries) == 2
    assert all(len(line.EPSG_4326.coords) == 4 for line in routine.train_line_geometries)


def test_merge_2_rejects_points_outside_radius_in_candidate_envelope() -> None:
    routine = MainRoutine()
    routine.train_line_geometries = [
        TrainLineGeometry(EPSG_Type.EPSG_4326, [(-0.001, 0.0), (0.0, 0.0)]),
        TrainLineGeometry(EPSG_Type.EPSG_4326, [(0.000035, 0.000035), (0.001, 0.001)]),
    ]

    _run_scheduled_merge(routine)

    assert len(routine.train_line_geometries) == 2


def test_merge_2_does_not_merge_an_ambiguous_endpoint() -> None:
    routine = MainRoutine()
    routine.train_line_geometries = [
        TrainLineGeometry(EPSG_Type.EPSG_4326, [(-0.001, 0.0), (0.0, 0.0)]),
        TrainLineGeometry(EPSG_Type.EPSG_4326, [(0.0000314, 0.0), (0.001, 0.0)]),
        TrainLineGeometry(EPSG_Type.EPSG_4326, [(-0.0000314, 0.0), (-0.001, 0.0)]),
    ]

    _run_scheduled_merge(routine)

    assert len(routine.train_line_geometries) == 3
