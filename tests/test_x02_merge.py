import asyncio
import pathlib
import sqlite3
from unittest.mock import patch

import geopandas
import pytest

from ptsa.geospatial.geometry.enumeration import EPSG_Type
from ptsa.modules.sg.containers.train_line import TrainLineGeometry
from ptsa.modules.sg.containers.train_station import TrainStation, TrainStationGeometry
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


def test_merge_2_includes_distance_boundary_but_rejects_points_outside_it() -> None:
    for gap, expected_count in ((4.0, 1), (4.0001, 2)):
        routine = MainRoutine()
        routine.train_line_geometries = [
            TrainLineGeometry(EPSG_Type.EPSG_3857, [(0.0, 0.0), (100.0, 0.0)]),
            TrainLineGeometry(EPSG_Type.EPSG_3857, [(100.0 + gap, 0.0), (200.0 + gap, 0.0)]),
        ]

        asyncio.run(routine.task_train_lines_merge_2())

        assert len(routine.train_line_geometries) == expected_count


def test_merge_2_treats_endpoints_within_simplification_tolerance_as_shared() -> None:
    routine = MainRoutine()
    routine.train_line_geometries = [
        TrainLineGeometry(
            EPSG_Type.EPSG_4326,
            [(103.93967517, 1.37183702), (103.93973533, 1.37192675)],
        ),
        TrainLineGeometry(
            EPSG_Type.EPSG_4326,
            [(103.93959101, 1.37170659), (103.93967515, 1.37183703)],
        ),
    ]

    asyncio.run(routine.task_train_lines_merge_2())

    assert len(routine.train_line_geometries) == 1
    assert len(routine.train_line_geometries[0].EPSG_4326.coords) == 4


def test_merge_2_duplicates_a_shared_line_for_multiple_aligned_endpoints() -> None:
    routine = MainRoutine()
    routine.train_line_geometries = [
        TrainLineGeometry(EPSG_Type.EPSG_3857, [(-100.0, 0.0), (-2.0, 0.0)]),
        TrainLineGeometry(EPSG_Type.EPSG_3857, [(-100.0, 0.4), (-2.0, 0.4)]),
        TrainLineGeometry(EPSG_Type.EPSG_3857, [(0.0, 0.0), (100.0, 0.0)]),
    ]

    asyncio.run(routine.task_train_lines_merge_2())

    assert len(routine.train_line_geometries) == 2
    result_coordinates = [list(line.EPSG_3857.coords) for line in routine.train_line_geometries]
    assert all(len(coordinates) == 4 for coordinates in result_coordinates)
    assert sorted(round(coordinates[0][1], 1) for coordinates in result_coordinates) == [0.0, 0.4]
    assert all(abs(coordinates[-1][0] - 100.0) < 0.01 for coordinates in result_coordinates)


def test_merge_1_reverses_candidate_and_preserves_tag_precedence() -> None:
    reference = TrainLineGeometry(EPSG_Type.EPSG_4326, [(0.0, 0.0), (0.001, 0.0)])
    reference.identifier = "reference"
    reference.tags["source"] = "reference"
    candidate = TrainLineGeometry(EPSG_Type.EPSG_4326, [(0.002, 0.0), (0.001, 0.0)])
    candidate.identifier = "candidate"
    candidate.tags["source"] = "candidate"
    routine = MainRoutine()
    routine.train_line_geometries = [reference, candidate]

    asyncio.run(routine.task_train_lines_merge_1())

    assert len(routine.train_line_geometries) == 1
    merged = routine.train_line_geometries[0]
    assert list(merged.EPSG_4326.coords) == [(0.0, 0.0), (0.001, 0.0), (0.002, 0.0)]
    assert merged.identifier == "reference"
    assert merged.tags["source"] == "candidate"


def test_merge_1_does_not_merge_an_ambiguous_shared_endpoint() -> None:
    routine = MainRoutine()
    routine.train_line_geometries = [
        TrainLineGeometry(EPSG_Type.EPSG_4326, [(-0.001, 0.0), (0.0, 0.0)]),
        TrainLineGeometry(EPSG_Type.EPSG_4326, [(0.0, 0.0), (0.001, 0.0)]),
        TrainLineGeometry(EPSG_Type.EPSG_4326, [(0.0, 0.0), (0.0, 0.001)]),
    ]

    asyncio.run(routine.task_train_lines_merge_1())

    assert len(routine.train_line_geometries) == 3


@pytest.mark.parametrize(("nearby_gap", "expected_count"), ((3.9, 3), (4.1, 2)))
def test_merge_1_preserves_shared_endpoint_near_another_line_endpoint(
    nearby_gap: float,
    expected_count: int,
) -> None:
    routine = MainRoutine()
    routine.train_line_geometries = [
        TrainLineGeometry(EPSG_Type.EPSG_3857, [(-100.0, 0.0), (0.0, 0.0)]),
        TrainLineGeometry(EPSG_Type.EPSG_3857, [(0.0, 0.0), (100.0, 0.0)]),
        TrainLineGeometry(EPSG_Type.EPSG_3857, [(0.0, nearby_gap), (0.0, 100.0)]),
    ]

    asyncio.run(routine.task_train_lines_merge_1())

    assert len(routine.train_line_geometries) == expected_count


def test_station_polygon_code_index_preserves_order_and_multiplicity() -> None:
    routine = MainRoutine()
    station_a = TrainStation(("A", "L1", "", "Alpha", "", "", "", "", "", 0.0, 0.0, 0))
    station_b = TrainStation(("B", "L2", "", "Beta", "", "", "", "", "", 0.0, 0.0, 0))
    polygon_a = TrainStationGeometry(EPSG_Type.EPSG_4326, [[(0.0, 0.0), (1.0, 0.0), (1.0, 1.0), (0.0, 0.0)]])
    polygon_a.codes = {"A", "B"}
    polygon_b = TrainStationGeometry(EPSG_Type.EPSG_4326, [[(2.0, 0.0), (3.0, 0.0), (3.0, 1.0), (2.0, 0.0)]])
    polygon_b.codes = {"A"}
    routine.train_stations = [station_a, station_b]
    routine.train_station_geometries = [polygon_a, polygon_b]

    asyncio.run(routine.task_train_stations_assign_geometry())

    assert station_a.polygons == [polygon_a, polygon_b]
    assert station_b.polygons == [polygon_a]


def test_processed_train_line_export_reports_only_unique_geometries(tmp_path: pathlib.Path) -> None:
    first = TrainLineGeometry(EPSG_Type.EPSG_4326, [(0.0, 0.0), (1.0, 0.0)])
    first.identifier = "2"
    first.identifier_lineage = {"2"}
    duplicate = TrainLineGeometry(EPSG_Type.EPSG_4326, [(0.0, 0.0), (1.0, 0.0)])
    duplicate.identifier = "2"
    duplicate.identifier_lineage = {"2"}
    distinct = TrainLineGeometry(EPSG_Type.EPSG_4326, [(0.0, 1.0), (1.0, 1.0)])
    distinct.identifier = "10"
    distinct.identifier_lineage = {"10"}
    routine = MainRoutine()
    routine.train_line_geometries = [distinct, duplicate, first]
    output_path = tmp_path / "processed.geojson"

    asyncio.run(routine.task_export_train_lines_geojson_processed(output_path))

    exported = geopandas.read_file(output_path)
    assert len(exported) == 2
    assert all(str(identifier).isdigit() for identifier in exported["id"])
    assert [int(identifier) for identifier in exported["id"]] == [2, 10]


def test_processed_train_line_export_assigns_unique_ids_to_duplicate_lineages(tmp_path: pathlib.Path) -> None:
    first = TrainLineGeometry(EPSG_Type.EPSG_4326, [(0.0, 0.0), (1.0, 0.0)])
    first.identifier = "1_0"
    first.identifier_lineage = {"1_0"}
    branch = TrainLineGeometry(EPSG_Type.EPSG_4326, [(0.0, 0.0), (1.0, 0.001)])
    branch.identifier = "1_0"
    branch.identifier_lineage = {"1_0"}
    routine = MainRoutine()
    routine.train_line_geometries = [branch, first]
    output_path = tmp_path / "processed.geojson"

    asyncio.run(routine.task_export_train_lines_geojson_processed(output_path))

    exported = geopandas.read_file(output_path)
    assert len(exported) == 2
    assert len(set(exported["id"])) == 2
    assert all(str(identifier).isdigit() for identifier in exported["id"])


def test_normalize_train_line_identifiers_is_independent_of_input_order() -> None:
    first = TrainLineGeometry(EPSG_Type.EPSG_4326, [(0.0, 0.0), (1.0, 0.0)])
    first.identifier = "1_0"
    first.identifier_lineage = {"1_0"}
    second = TrainLineGeometry(EPSG_Type.EPSG_4326, [(0.0, 0.0), (1.0, 0.001)])
    second.identifier = "1_0"
    second.identifier_lineage = {"1_0"}

    forward = [first, second]
    MainRoutine.normalize_train_line_identifiers(forward)
    forward_ids = {tuple(line.EPSG_4326.coords): line.identifier for line in forward}

    first_copy = TrainLineGeometry(EPSG_Type.EPSG_4326, [(0.0, 0.0), (1.0, 0.0)])
    first_copy.identifier = "1_0"
    first_copy.identifier_lineage = {"1_0"}
    second_copy = TrainLineGeometry(EPSG_Type.EPSG_4326, [(0.0, 0.0), (1.0, 0.001)])
    second_copy.identifier = "1_0"
    second_copy.identifier_lineage = {"1_0"}

    reverse = [second_copy, first_copy]
    MainRoutine.normalize_train_line_identifiers(reverse)
    reverse_ids = {tuple(line.EPSG_4326.coords): line.identifier for line in reverse}

    assert forward_ids == reverse_ids
    assert set(forward_ids.values()) == {"1", "2"}


def test_station_database_export_updates_geometry_and_empty_rows(tmp_path: pathlib.Path) -> None:
    database_path = tmp_path / "stations.sqlite"
    with sqlite3.connect(database_path) as connection:
        connection.execute("CREATE TABLE TrainStation (Code TEXT PRIMARY KEY)")
        connection.executemany("INSERT INTO TrainStation (Code) VALUES (?)", [("A",), ("B",)])

    routine = MainRoutine()
    station_a = TrainStation(("A", "L1", "", "Alpha", "", "", "", "", "", 0.0, 0.0, 0))
    station_a.polygons.append(
        TrainStationGeometry(
            EPSG_Type.EPSG_4326,
            [[(1.0, 2.0), (3.0, 2.0), (3.0, 4.0), (1.0, 2.0)]],
        )
    )
    station_b = TrainStation(("B", "L2", "", "Beta", "", "", "", "", "", 0.0, 0.0, 0))
    routine.train_stations = [station_a, station_b]

    asyncio.run(routine.task_export_train_station_database(str(database_path)))

    with sqlite3.connect(database_path) as connection:
        actual = dict(connection.execute("SELECT Code, Geometry FROM TrainStation"))
        columns = [row[1] for row in connection.execute("PRAGMA table_info(TrainStation)")]

    assert "Geometry" in columns
    assert actual["A"] == "2.0,1.0,2.0,3.0,4.0,3.0,2.0,1.0"
    assert actual["B"] == ""


def test_station_database_export_rolls_back_schema_and_updates_on_failure(tmp_path: pathlib.Path) -> None:
    database_path = tmp_path / "stations.sqlite"
    with sqlite3.connect(database_path) as connection:
        connection.execute("CREATE TABLE TrainStation (Code TEXT PRIMARY KEY)")
        connection.executemany("INSERT INTO TrainStation (Code) VALUES (?)", [("A",), ("B",)])
        connection.execute("CREATE TRIGGER reject_station_b BEFORE UPDATE ON TrainStation WHEN OLD.Code = 'B' BEGIN SELECT RAISE(ABORT, 'rejected'); END")

    routine = MainRoutine()
    routine.train_stations = [
        TrainStation(("A", "L1", "", "Alpha", "", "", "", "", "", 0.0, 0.0, 0)),
        TrainStation(("B", "L2", "", "Beta", "", "", "", "", "", 0.0, 0.0, 0)),
    ]

    with pytest.raises(sqlite3.IntegrityError, match="rejected"):
        asyncio.run(routine.task_export_train_station_database(str(database_path)))

    with sqlite3.connect(database_path) as connection:
        columns = [row[1] for row in connection.execute("PRAGMA table_info(TrainStation)")]

    assert "Geometry" not in columns
