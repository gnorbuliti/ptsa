from ptsa.geospatial.geometry.enumeration import EPSG_Type
from ptsa.modules.sg.containers.train_line import TrainLineGeometry
from ptsa.modules.sg.containers.train_station import TrainStation, TrainStationGeometry
from ptsa.modules.sg.x02 import MainRoutine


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
