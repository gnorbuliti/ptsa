import asyncio

import geographiclib.geodesic

from ptsa.geospatial.geometry.enumeration import EPSG_Type
from ptsa.modules.sg.containers.train_line import TrainLineGeometry
from ptsa.modules.sg.x02 import MainRoutine


def test_split_train_line_geometry_splits_at_each_abrupt_turn() -> None:
    line = TrainLineGeometry(
        EPSG_Type.EPSG_4326,
        [(0.0, 0.0), (0.001, 0.0), (0.001, 0.001), (0.002, 0.001)],
    )
    line.identifier = "line-1"
    line.tags["OBJECTID"] = "line-1"

    segments = MainRoutine.split_train_line_geometry_direction(line)

    assert [list(segment.EPSG_4326.coords) for segment in segments] == [
        [(0.0, 0.0), (0.001, 0.0)],
        [(0.001, 0.0), (0.001, 0.001)],
        [(0.001, 0.001), (0.002, 0.001)],
    ]
    assert all(segment.tags == line.tags for segment in segments)
    assert [segment.identifier for segment in segments] == ["line-1_0", "line-1_1", "line-1_2"]


def test_split_train_line_geometry_keeps_straight_line_intact() -> None:
    line = TrainLineGeometry(
        EPSG_Type.EPSG_4326,
        [(0.0, 0.0), (0.001, 0.0), (0.002, 0.0)],
    )

    segments = MainRoutine.split_train_line_geometry_direction(line)

    assert len(segments) == 1
    assert list(segments[0].EPSG_4326.coords) == list(line.EPSG_4326.coords)


def test_split_train_line_geometry_uses_fifteen_degree_turn_threshold() -> None:
    geodesic = geographiclib.geodesic.Geodesic.WGS84
    origin = (0.0, 0.0)
    vertex_result = geodesic.Direct(origin[1], origin[0], 90.0, 100.0)
    vertex = (vertex_result["lon2"], vertex_result["lat2"])

    for turn_degrees, expected_count in ((10.0, 1), (20.0, 2)):
        end_result = geodesic.Direct(vertex[1], vertex[0], 90.0 - turn_degrees, 100.0)
        line = TrainLineGeometry(
            EPSG_Type.EPSG_4326,
            [origin, vertex, (end_result["lon2"], end_result["lat2"])],
        )

        assert len(MainRoutine.split_train_line_geometry_direction(line)) == expected_count


def test_train_line_merge_preserves_sharp_turn_segments() -> None:
    line_1 = TrainLineGeometry(EPSG_Type.EPSG_4326, [(0.0, 0.0), (0.001, 0.0)])
    line_1.identifier = "line-1"
    line_2 = TrainLineGeometry(EPSG_Type.EPSG_4326, [(0.001, 0.0), (0.001, 0.001)])
    line_2.identifier = "line-2"
    routine = MainRoutine()
    routine.train_line_geometries = [line_1, line_2]

    asyncio.run(routine.task_train_lines_merge())

    assert [list(line.EPSG_4326.coords) for line in routine.train_line_geometries] == [
        [(0.0, 0.0), (0.001, 0.0)],
        [(0.001, 0.0), (0.001, 0.001)],
    ]
    assert [line.identifier for line in routine.train_line_geometries] == ["line-1", "line-2"]


def test_train_line_merge_requires_aligned_endpoint_directions() -> None:
    geodesic = geographiclib.geodesic.Geodesic.WGS84
    origin = (0.0, 0.0)
    joint_result = geodesic.Direct(origin[1], origin[0], 90.0, 100.0)
    joint = (joint_result["lon2"], joint_result["lat2"])

    for angle_degrees, expected_count in ((10.0, 1), (20.0, 2)):
        end_result = geodesic.Direct(joint[1], joint[0], 90.0 - angle_degrees, 100.0)
        end = (end_result["lon2"], end_result["lat2"])
        first = TrainLineGeometry(EPSG_Type.EPSG_4326, [origin, joint])
        second = TrainLineGeometry(EPSG_Type.EPSG_4326, [joint, end])
        routine = MainRoutine()
        routine.train_line_geometries = [first, second]

        asyncio.run(routine.task_train_lines_merge())

        assert len(routine.train_line_geometries) == expected_count


def test_train_line_merge_stage_2_connects_nearby_aligned_endpoints() -> None:
    geodesic = geographiclib.geodesic.Geodesic.WGS84
    origin = (0.0, 0.0)
    first_end_result = geodesic.Direct(origin[1], origin[0], 90.0, 100.0)
    first_end = (first_end_result["lon2"], first_end_result["lat2"])

    for gap_metres, turn_degrees, expected_count in ((2.0, 0.0, 1), (5.0, 0.0, 2), (2.0, 20.0, 2)):
        second_start_result = geodesic.Direct(first_end[1], first_end[0], 90.0, gap_metres)
        second_start = (second_start_result["lon2"], second_start_result["lat2"])
        end_result = geodesic.Direct(second_start[1], second_start[0], 90.0 - turn_degrees, 100.0)
        end = (end_result["lon2"], end_result["lat2"])
        first = TrainLineGeometry(EPSG_Type.EPSG_4326, [origin, first_end])
        second = TrainLineGeometry(EPSG_Type.EPSG_4326, [second_start, end])
        routine = MainRoutine()
        routine.train_line_geometries = [first, second]

        asyncio.run(routine.task_train_lines_merge())

        assert len(routine.train_line_geometries) == expected_count
        if expected_count == 1:
            assert list(routine.train_line_geometries[0].EPSG_4326.coords) == [origin, first_end, second_start, end]
