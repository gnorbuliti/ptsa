from ptsa.geospatial.geometry.enumeration import EPSG_Type
from ptsa.modules.sg.containers.train_line import TrainLineGeometry
from ptsa.modules.sg.x02 import MainRoutine


def test_merge_2_recalculates_endpoint_indices_after_each_merge() -> None:
    routine = MainRoutine()
    routine.train_line_geometries = [
        TrainLineGeometry(EPSG_Type.EPSG_4326, [(0.0, 0.0), (0.001, 0.0)]),
        TrainLineGeometry(EPSG_Type.EPSG_4326, [(0.00101, 0.0), (0.002, 0.0)]),
        TrainLineGeometry(EPSG_Type.EPSG_4326, [(1.0, 0.0), (1.001, 0.0)]),
        TrainLineGeometry(EPSG_Type.EPSG_4326, [(1.00101, 0.0), (1.002, 0.0)]),
    ]

    routine.task_train_lines_merge_2()

    assert len(routine.train_line_geometries) == 2
    assert all(len(line.EPSG_4326.coords) == 4 for line in routine.train_line_geometries)
