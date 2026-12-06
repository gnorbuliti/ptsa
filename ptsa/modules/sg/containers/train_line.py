import shapely

from ptsa.geospatial.geometry.core import Coordinate
from ptsa.geospatial.geometry.enumeration import EPSG_Type
from ptsa.geospatial.geometry.linestring import GeometryLineString
from ptsa.geospatial.geometry.point import GeometryPoint
from ptsa.modules.sg.containers.train_station import TrainStation, TrainStationDistance, TrainStationGeometry


class TrainStationSpatialIndex:
    def __init__(self, train_stations: list[TrainStation]) -> None:
        self.train_stations = train_stations
        self.station_by_polygon: list[TrainStation] = []
        self.station_index_by_polygon: list[int] = []
        self.polygons: list[TrainStationGeometry] = []
        self.projected_polygons: list[shapely.Polygon] = []

        for station_index, station in enumerate(train_stations):
            for polygon in station.polygons:
                self.station_by_polygon.append(station)
                self.station_index_by_polygon.append(station_index)
                self.polygons.append(polygon)
                self.projected_polygons.append(polygon.EPSG_3857)

        self.tree = shapely.STRtree(self.projected_polygons) if self.projected_polygons else None

    def nearest(self, endpoint: GeometryPoint, threshold_distance: float) -> list[TrainStationDistance]:
        if self.tree is None:
            return []

        endpoint_4326 = endpoint.EPSG_4326
        endpoint_3857 = endpoint.EPSG_3857
        containing_station_indices = {
            self.station_index_by_polygon[int(index)]
            for index in self.tree.query(endpoint_3857)
            if self.polygons[int(index)].EPSG_4326.covers(endpoint_4326)
        }
        if containing_station_indices:
            return [
                TrainStationDistance(station, 0.0)
                for station_index, station in enumerate(self.train_stations)
                if station_index in containing_station_indices
            ]

        if threshold_distance < 0:
            return []

        search_area = endpoint_3857 if threshold_distance == 0 else endpoint_3857.buffer(threshold_distance)
        polygon_indices = sorted(int(index) for index in self.tree.query(search_area))
        distances = []
        for polygon_index in polygon_indices:
            station = self.station_by_polygon[polygon_index]
            distance = self.projected_polygons[polygon_index].distance(endpoint_3857)
            if distance <= threshold_distance:
                distances.append(TrainStationDistance(station, distance))

        distances.sort(key=lambda item: item.distance)
        return distances


class TrainLineGeometry(GeometryLineString):
    def __init__(self, EPSG: EPSG_Type, coordinates: list[Coordinate]) -> None:
        super().__init__(EPSG, coordinates)
        self.start_station: TrainStation | None = None
        self.end_station: TrainStation | None = None

    def simplify_geometry(self, tolerance_metre: float) -> None:
        item: GeometryLineString = self.simplify(tolerance_metre)
        super().__init__(EPSG_Type.EPSG_4326, list(item.EPSG_4326.coords))

    @staticmethod
    def nearest_train_stations(
        train_stations: list[TrainStation],
        endpoint: GeometryPoint,
        threshold_distance: float,
        station_index: TrainStationSpatialIndex | None = None,
    ) -> list[TrainStationDistance]:
        index = station_index or TrainStationSpatialIndex(train_stations)
        return index.nearest(endpoint, threshold_distance)
