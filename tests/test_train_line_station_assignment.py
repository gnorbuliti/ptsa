from ptsa.geospatial.geometry.core import Coordinate
from ptsa.geospatial.geometry.enumeration import EPSG_Type
from ptsa.geospatial.geometry.point import GeometryPoint
from ptsa.modules.sg.containers.train_line import TrainLineGeometry
from ptsa.modules.sg.containers.train_station import TrainStation, TrainStationGeometry
from ptsa.modules.sg.x02 import MainRoutine


def _station(code: str, line: str, name: str, polygon: list[Coordinate]) -> TrainStation:
    station = TrainStation((code, line, "", name, "", "", "", "", "", 0.0, 0.0, 0))
    station.polygons.append(TrainStationGeometry(EPSG_Type.EPSG_4326, [polygon]))
    return station


def test_assign_train_stations_uses_line_endpoint_points() -> None:
    station = TrainStation(("S1", "LINE", "S", "Station", "", "", "", "", "", 0.0, 0.0, 0))
    station.polygons.append(
        TrainStationGeometry(
            EPSG_Type.EPSG_4326,
            [[(-0.0001, -0.0001), (0.0001, -0.0001), (0.0001, 0.0001), (-0.0001, 0.0001), (-0.0001, -0.0001)]],
        )
    )
    line = TrainLineGeometry(EPSG_Type.EPSG_4326, [(0.0, 0.0), (0.001, 0.0)])

    assigned = MainRoutine.task_train_line_assign_train_stations((line, [station]))

    assert assigned.start_station is station
    assert assigned.end_station is None


def test_equal_distance_station_lines_use_stable_start_candidate_order() -> None:
    start_polygon = [(-0.00001, -0.00001), (0.00001, -0.00001), (0.00001, 0.00001), (-0.00001, 0.00001), (-0.00001, -0.00001)]
    end_polygon = [(0.00099, -0.00001), (0.00101, -0.00001), (0.00101, 0.00001), (0.00099, 0.00001), (0.00099, -0.00001)]
    stations = [
        _station("NS-START", "NSL", "Origin", start_polygon),
        _station("EW-START", "EWL", "Origin", start_polygon),
        _station("NS-END", "NSL", "Destination", end_polygon),
        _station("EW-END", "EWL", "Destination", end_polygon),
    ]
    line = TrainLineGeometry(EPSG_Type.EPSG_4326, [(0.0, 0.0), (0.001, 0.0)])

    assigned = MainRoutine.task_train_line_assign_train_stations((line, stations))

    assert assigned.start_station is stations[1]
    assert assigned.end_station is stations[3]


def test_assigns_both_endpoints_for_different_station_codes_on_same_line() -> None:
    start_polygon = [(-0.00001, -0.00001), (0.00001, -0.00001), (0.00001, 0.00001), (-0.00001, 0.00001), (-0.00001, -0.00001)]
    end_polygon = [(0.00099, -0.00001), (0.00101, -0.00001), (0.00101, 0.00001), (0.00099, 0.00001), (0.00099, -0.00001)]
    stations = [
        _station("CODE-1", "LINE", "Same Station Name", start_polygon),
        _station("CODE-2", "LINE", "Same Station Name", end_polygon),
    ]
    line = TrainLineGeometry(EPSG_Type.EPSG_4326, [(0.0, 0.0), (0.001, 0.0)])

    assigned = MainRoutine.task_train_line_assign_train_stations((line, stations))

    assert assigned.start_station is stations[0]
    assert assigned.end_station is stations[1]


def test_nearest_station_index_preserves_containment_first_and_station_multiplicity() -> None:
    containing_polygon = [(0.0, 0.0), (1.0, 0.0), (1.0, 1.0), (0.0, 1.0), (0.0, 0.0)]
    nearby_polygon = [(2.0, 0.0), (3.0, 0.0), (3.0, 1.0), (2.0, 1.0), (2.0, 0.0)]
    station_a = TrainStation(("A", "L1", "", "Alpha", "", "", "", "", "", 0.0, 0.0, 0))
    station_a.polygons.extend(
        [
            TrainStationGeometry(EPSG_Type.EPSG_3857, [containing_polygon]),
            TrainStationGeometry(EPSG_Type.EPSG_3857, [containing_polygon]),
        ]
    )
    station_b = TrainStation(("B", "L2", "", "Beta", "", "", "", "", "", 0.0, 0.0, 0))
    station_b.polygons.append(TrainStationGeometry(EPSG_Type.EPSG_3857, [containing_polygon]))
    station_c = TrainStation(("C", "L3", "", "Nearby", "", "", "", "", "", 0.0, 0.0, 0))
    station_c.polygons.append(TrainStationGeometry(EPSG_Type.EPSG_3857, [nearby_polygon]))
    endpoint = GeometryPoint(EPSG_Type.EPSG_3857, 0.5, 0.5)

    matches = TrainLineGeometry.nearest_train_stations([station_a, station_b, station_c], endpoint, 10.0)

    assert [match.station for match in matches] == [station_a, station_b]
    assert [match.distance for match in matches] == [0.0, 0.0]


def test_nearest_station_index_keeps_polygon_multiplicity_and_includes_radius_boundary() -> None:
    polygon = [(0.0, 0.0), (1.0, 0.0), (1.0, 1.0), (0.0, 1.0), (0.0, 0.0)]
    station_a = TrainStation(("A", "L1", "", "Alpha", "", "", "", "", "", 0.0, 0.0, 0))
    station_a.polygons.extend(
        [
            TrainStationGeometry(EPSG_Type.EPSG_3857, [polygon]),
            TrainStationGeometry(EPSG_Type.EPSG_3857, [polygon]),
        ]
    )
    station_b = TrainStation(("B", "L2", "", "Beta", "", "", "", "", "", 0.0, 0.0, 0))
    station_b.polygons.append(TrainStationGeometry(EPSG_Type.EPSG_3857, [polygon]))
    endpoint = GeometryPoint(EPSG_Type.EPSG_3857, 0.5, 11.0)

    matches = TrainLineGeometry.nearest_train_stations([station_a, station_b], endpoint, 10.0)
    outside = TrainLineGeometry.nearest_train_stations(
        [station_a, station_b],
        GeometryPoint(EPSG_Type.EPSG_3857, 0.5, 11.001),
        10.0,
    )

    assert [match.station.code for match in matches] == ["A", "A", "B"]
    assert [match.distance for match in matches] == [10.0, 10.0, 10.0]
    assert outside == []
    assert (
        TrainLineGeometry.nearest_train_stations(
            [TrainStation(("EMPTY", "L0", "", "Empty", "", "", "", "", "", 0.0, 0.0, 0))],
            endpoint,
            10.0,
        )
        == []
    )
