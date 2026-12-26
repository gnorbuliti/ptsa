import argparse
import asyncio
import enum
import pathlib
import sqlite3
from collections import defaultdict

import geopandas
import shapely
import shapely.ops

from ptsa.geospatial.geometry.core import GeometryCore
from ptsa.geospatial.geometry.enumeration import EPSG_Type
from ptsa.geospatial.geometry.point import GeometryPoint, GeometryPointBearing
from ptsa.modules.sg.constants import PRECISION, SIMPLIFICATION_METRE, x02_MAXIMUM_DISPLACEMENT_METRE_LINE_TO_LINE, x02_MAXIMUM_DISPLACEMENT_METRE_LINE_TO_STATION, x03_MAXIMUM_ANGLE_DEGREE
from ptsa.modules.sg.containers.train_line import TrainLineGeometry, TrainStationSpatialIndex
from ptsa.modules.sg.containers.train_station import TrainStation, TrainStationDistance, TrainStationGeometry
from ptsa.workflow.task_manager import ApplicationModulePackage


class TaskType(enum.IntEnum):
    TrainStation_Load_Database = 100
    TrainStation_Load_GeoJSON = 101
    TrainLine_Load_GeoJSON = 102

    TrainStation_AssignGeometry = 200
    TrainStation_Export_GeoJSON = 201
    TrainStation_Export_Database = 202

    TrainLine_Export_GeoJSON_Original = 300
    TrainLine_Merge_1 = 310
    TrainLine_Merge_2 = 311
    TrainLine_AssignTrainStation = 320
    TrainLine_Export_GeoJSON_Processed = 330


class MainRoutine(ApplicationModulePackage):
    def __init__(self) -> None:
        super().__init__(
            {
                TaskType.TrainStation_Load_Database: [TaskType.TrainStation_AssignGeometry],
                TaskType.TrainStation_Load_GeoJSON: [TaskType.TrainStation_AssignGeometry],
                TaskType.TrainStation_AssignGeometry: [TaskType.TrainStation_Export_GeoJSON],
                TaskType.TrainLine_Load_GeoJSON: [TaskType.TrainLine_Export_GeoJSON_Original],
                TaskType.TrainLine_Export_GeoJSON_Original: [TaskType.TrainLine_Merge_1],
                TaskType.TrainLine_Merge_1: [TaskType.TrainLine_Merge_2],
                TaskType.TrainLine_Merge_2: [TaskType.TrainLine_AssignTrainStation],
                TaskType.TrainLine_AssignTrainStation: [TaskType.TrainLine_Export_GeoJSON_Processed],
            },
            {
                TaskType.TrainStation_AssignGeometry: [TaskType.TrainStation_Load_Database, TaskType.TrainStation_Load_GeoJSON],
                TaskType.TrainStation_Export_GeoJSON: [TaskType.TrainStation_AssignGeometry],
                TaskType.TrainLine_Export_GeoJSON_Original: [TaskType.TrainLine_Load_GeoJSON],
                TaskType.TrainLine_Merge_1: [TaskType.TrainLine_Export_GeoJSON_Original],
                TaskType.TrainLine_Merge_2: [TaskType.TrainLine_Merge_1],
                TaskType.TrainLine_AssignTrainStation: [TaskType.TrainStation_AssignGeometry, TaskType.TrainLine_Merge_2],
                TaskType.TrainLine_Export_GeoJSON_Processed: [TaskType.TrainLine_AssignTrainStation],
            },
        )

        self.train_station_geometries: list[TrainStationGeometry] = []
        self.train_stations: list[TrainStation] = []
        self.train_line_geometries: list[TrainLineGeometry] = []

    async def run(
        self,
        database_path: str,
        train_station_input_path: pathlib.Path,
        train_station_output_path: pathlib.Path,
        train_line_input_path: pathlib.Path,
        train_line_output_path_original: pathlib.Path,
        train_line_output_path_processed: pathlib.Path,
    ) -> None:
        self.tracker.start("x02")
        self.task_add(TaskType.TrainStation_Load_Database, self.task_load_train_stations_database, database_path)
        self.task_add(TaskType.TrainStation_Load_GeoJSON, self.task_load_train_stations_geojson, train_station_input_path)
        self.task_add(TaskType.TrainLine_Load_GeoJSON, self.task_load_geojson_train_lines, train_line_input_path)
        while self.tasks:
            next_tasks: set[TaskType] = await self.task_next()
            for i in next_tasks:
                match i:
                    case TaskType.TrainStation_AssignGeometry:
                        self.task_add(i, self.task_train_stations_assign_geometry)
                    case TaskType.TrainStation_Export_GeoJSON:
                        self.task_add(i, self.task_export_train_station_geojson, train_station_output_path)
                    case TaskType.TrainStation_Export_Database:
                        self.task_add(i, self.task_export_train_station_database, database_path)
                    case TaskType.TrainLine_Export_GeoJSON_Original:
                        self.task_add(i, self.task_export_train_lines_geojson_original, train_line_output_path_original)
                    case TaskType.TrainLine_Merge_1:
                        self.task_add(i, self.task_train_lines_merge_1)
                    case TaskType.TrainLine_Merge_2:
                        self.task_add(i, self.task_train_lines_merge_2)
                    case TaskType.TrainLine_AssignTrainStation:
                        self.task_add(i, self.task_train_lines_assign_train_stations)
                    case TaskType.TrainLine_Export_GeoJSON_Processed:
                        self.task_add(i, self.task_export_train_lines_geojson_processed, train_line_output_path_processed)
        self.tracker.stop()

    async def task_load_train_stations_database(self, database_path: str) -> None:
        self.train_stations = [TrainStation(i) for i in MainRoutine.task_read_database_table(database_path, "TrainStation")]

    async def task_load_train_stations_geojson(self, input_path: pathlib.Path) -> None:
        df: geopandas.GeoDataFrame = geopandas.read_file(input_path, engine="pyogrio", on_invalid="ignore")
        df: geopandas.GeoDataFrame = df.to_crs(epsg=4326)
        for i in df.itertuples(index=False):
            if i.retain:
                coordinates = [list(i.geometry.exterior.coords), [list(interior.coords) for interior in i.geometry.interiors]]
                item = TrainStationGeometry(EPSG_Type.EPSG_4326, coordinates)
                item.identifier = i.id
                item.codes = set(str(i.codes).split(","))
                self.train_station_geometries.append(item)

    async def task_train_stations_assign_geometry(self) -> None:
        polygons_by_code: defaultdict[str, list[TrainStationGeometry]] = defaultdict(list)
        for polygon in self.train_station_geometries:
            for code in polygon.codes:
                polygons_by_code[code].append(polygon)
        for station in self.train_stations:
            station.polygons.extend(polygons_by_code.get(station.code, ()))
        polygon_none: list[str] = []
        polygon_many: list[str] = []
        for i in self.train_stations:
            match len(i.polygons):
                case 0:
                    polygon_none.append(i.code)
                case 1:
                    continue
                case _:
                    polygon_many.append(i.code)
        if polygon_none:
            print(f"No polygon was assigned to [{(', '.join(polygon_none))}].")
        if polygon_many:
            print(f"Multiple polygons were assigned to [{(', '.join(polygon_many))}].")

    async def task_export_train_station_geojson(self, output_path: pathlib.Path) -> None:
        output_path.parent.mkdir(parents=True, exist_ok=True)
        data = [{"geometry": polygon.EPSG_4326, "id": polygon.identifier, "codes": ",".join(sorted(polygon.codes))} for polygon in self.train_station_geometries]
        df = geopandas.GeoDataFrame(data, crs="EPSG:4326")
        df.to_file(output_path, driver="GeoJSON")

    async def task_export_train_station_database(self, database_path: str) -> None:
        table_name = "TrainStation"
        column_name = "Geometry"
        column_type = "TEXT"

        connection = sqlite3.connect(database_path)
        try:
            with connection:
                connection.execute("BEGIN")
                cursor = connection.cursor()
                cursor.execute(f"PRAGMA table_info({table_name})")
                columns = [row[1] for row in cursor.fetchall()]

                if column_name not in columns:
                    cursor.execute(f"ALTER TABLE {table_name} ADD COLUMN {column_name} {column_type}")

                updates = []
                for train_station in self.train_stations:
                    if train_station.polygons:
                        polygon = ",".join(f"{coordinate[1]},{coordinate[0]}" for coordinate in train_station.polygons[0].EPSG_4326.exterior.coords)
                    else:
                        polygon = ""
                    updates.append((polygon, train_station.code))
                cursor.executemany(f"UPDATE {table_name} SET {column_name}=? WHERE Code=?", updates)
        finally:
            connection.close()

    async def task_load_geojson_train_lines(self, input_path: pathlib.Path) -> None:
        df: geopandas.GeoDataFrame = geopandas.read_file(input_path, engine="pyogrio", on_invalid="ignore")
        df = df.to_crs(epsg=4326).explode(ignore_index=True)
        df = df[df.geometry.notnull() & ~df.geometry.is_empty & df.geometry.is_valid]
        df["geometry"] = shapely.set_precision(df.geometry, grid_size=PRECISION)
        df = df[df.geometry.apply(lambda geom: not (geom.geom_type == "LineString" and len(geom.coords) <= 1))]
        wkb = df.geometry.to_wkb()
        df = df.loc[~wkb.duplicated()].copy()
        for i in df.itertuples(index=False):
            item = TrainLineGeometry(EPSG_Type.EPSG_4326, i.geometry.coords)
            item.simplify_geometry(SIMPLIFICATION_METRE)
            item.tags["OBJECTID"] = str(i.OBJECTID)
            self.train_line_geometries.append(item)

        self.train_line_geometries = self.split_train_line_geometry_intersection(self.train_line_geometries)
        self.train_line_geometries = self.split_train_line_geometry_intersection_near_endpoints(self.train_line_geometries)
        self.train_line_geometries = [segment for line in self.train_line_geometries for segment in self.split_train_line_geometry_direction(line)]
        self.train_line_geometries = [segment for line in self.train_line_geometries for segment in self.split_train_line_geometry_passing_through_train_station(line)]

        grouped = defaultdict(list)
        for item in self.train_line_geometries:
            grouped[item.tags["OBJECTID"]].append(item)

        grouped_dict: dict[str, list[TrainStationGeometry]] = dict(grouped)
        for items in grouped_dict.values():
            for index, item in enumerate(items):
                item.identifier = f"{item.tags['OBJECTID']}_{index}"
                item.identifier_lineage = {item.identifier}
        self.normalize_train_line_identifiers(self.train_line_geometries)

    @staticmethod
    def split_train_line_geometry_intersection(lines: list[TrainLineGeometry]) -> list[TrainLineGeometry]:
        """Split lines at unique point intersections near another line's endpoint."""
        if len(lines) < 2:
            return lines

        geometries = [line.EPSG_4326 for line in lines]
        endpoints_3857 = [(line.start.vertex.EPSG_3857, line.end.vertex.EPSG_3857) for line in lines]
        tree = shapely.STRtree(geometries)
        split_points: defaultdict[int, list[shapely.Point]] = defaultdict(list)

        for line_a_index, _ in enumerate(lines):
            intersecting_line_indices = [int(line_b_index) for line_b_index in tree.query(geometries[line_a_index], predicate="intersects") if line_a_index != line_b_index]
            if len(intersecting_line_indices) != 1:
                continue

            line_b_index = intersecting_line_indices[0]
            intersection = geometries[line_a_index].intersection(geometries[line_b_index])
            if intersection.geom_type != "Point":
                continue

            intersection_point = GeometryPoint.from_coordinate(EPSG_Type.EPSG_4326, intersection.coords[0]).EPSG_3857
            if (
                min(
                    intersection_point.distance(endpoints_3857[line_a_index][0]),
                    intersection_point.distance(endpoints_3857[line_a_index][1]),
                )
                <= x02_MAXIMUM_DISPLACEMENT_METRE_LINE_TO_LINE
            ):
                split_points[line_b_index].append(intersection)

        result: list[TrainLineGeometry] = []
        for line_index, line in enumerate(lines):
            points = split_points.get(line_index)
            if not points:
                result.append(line)
                continue

            geometry = line.EPSG_4326
            length = geometry.length
            split_distances = sorted({geometry.project(point) for point in points})
            split_distances = [distance for distance in split_distances if 0 < distance < length]
            if not split_distances:
                result.append(line)
                continue

            boundaries = [0.0, *split_distances, length]
            segments = [shapely.ops.substring(geometry, start, end) for start, end in zip(boundaries, boundaries[1:])]
            base = str(line.tags.get("OBJECTID") or line.identifier or "unidentified")
            main, separator, sub = base.rpartition("_")
            if separator and sub.isdigit():
                base = main
            for index, segment in enumerate(segments):
                split_line = TrainLineGeometry(EPSG_Type.EPSG_4326, list(segment.coords))
                split_line.tags.update(line.tags)
                split_line.identifier = f"{base}_{index}"
                split_line.identifier_lineage = {split_line.identifier}
                result.append(split_line)

        return result

    @staticmethod
    def split_train_line_geometry_intersection_near_endpoints(lines: list[TrainLineGeometry]) -> list[TrainLineGeometry]:
        """Split line interiors near either endpoint of another line within the displacement threshold."""
        if len(lines) < 2:
            return lines

        geometries_4326 = [line.EPSG_4326 for line in lines]
        geometries_3857 = [line.EPSG_3857 for line in lines]
        endpoints_3857 = [(shapely.Point(geometry.coords[0]), shapely.Point(geometry.coords[-1])) for geometry in geometries_3857]
        split_points: defaultdict[int, list[shapely.Point]] = defaultdict(list)
        tree = shapely.STRtree(geometries_3857)

        for line_a_index, line_a in enumerate(lines):
            for endpoint in (line_a.start.vertex.EPSG_3857, line_a.end.vertex.EPSG_3857):
                candidate_indices = sorted(int(index) for index in tree.query(endpoint.buffer(x02_MAXIMUM_DISPLACEMENT_METRE_LINE_TO_LINE)))
                for line_b_index in candidate_indices:
                    if line_a_index == line_b_index:
                        continue
                    if geometries_4326[line_a_index].intersects(geometries_4326[line_b_index]):
                        continue

                    line_b_3857 = geometries_3857[line_b_index]
                    nearest = shapely.ops.nearest_points(endpoint, line_b_3857)[1]
                    if nearest.distance(endpoint) > x02_MAXIMUM_DISPLACEMENT_METRE_LINE_TO_LINE:
                        continue

                    line_b_start, line_b_end = endpoints_3857[line_b_index]
                    if nearest.distance(line_b_start) <= x02_MAXIMUM_DISPLACEMENT_METRE_LINE_TO_LINE:
                        continue
                    if nearest.distance(line_b_end) <= x02_MAXIMUM_DISPLACEMENT_METRE_LINE_TO_LINE:
                        continue

                    nearest_4326 = GeometryPoint(
                        EPSG_Type.EPSG_3857,
                        nearest.y,
                        nearest.x,
                    ).EPSG_4326
                    split_points[line_b_index].append(nearest_4326)

        result: list[TrainLineGeometry] = []
        for line_index, line in enumerate(lines):
            points = split_points.get(line_index)
            if not points:
                result.append(line)
                continue

            geometry = geometries_4326[line_index]
            length = geometry.length
            split_distances = sorted({geometry.project(point) for point in points})
            split_distances = [distance for distance in split_distances if 0 < distance < length]
            if not split_distances:
                result.append(line)
                continue

            boundaries = [0.0, *split_distances, length]
            segments = [shapely.ops.substring(geometry, start, end) for start, end in zip(boundaries, boundaries[1:])]
            base = str(line.tags.get("OBJECTID") or line.identifier or "unidentified")
            main, separator, sub = base.rpartition("_")
            if separator and sub.isdigit():
                base = main
            for index, segment in enumerate(segments):
                split_line = TrainLineGeometry(EPSG_Type.EPSG_4326, list(segment.coords))
                split_line.tags.update(line.tags)
                split_line.identifier = f"{base}_{index}"
                split_line.identifier_lineage = {split_line.identifier}
                result.append(split_line)

        return result

    @staticmethod
    def split_train_line_geometry_direction(line: TrainLineGeometry) -> list[TrainLineGeometry]:
        """Split a line at vertices where adjacent segments change direction abruptly."""
        coordinates = list(line.EPSG_4326.coords)
        if len(coordinates) < 3:
            return [line]

        split_geometries: list[TrainLineGeometry] = []
        segment_coordinates = [coordinates[0]]
        for index in range(1, len(coordinates) - 1):
            preceding = coordinates[index - 1]
            vertex = coordinates[index]
            following = coordinates[index + 1]
            segment_coordinates.append(vertex)

            if preceding[:2] == vertex[:2] or vertex[:2] == following[:2]:
                continue

            incoming = GeometryPointBearing.from_coordinates(EPSG_Type.EPSG_4326, preceding, vertex)
            outgoing = GeometryPointBearing.from_coordinates(EPSG_Type.EPSG_4326, vertex, following)
            if GeometryCore.are_same_direction_degree(
                incoming.bearing_degree,
                outgoing.bearing_degree,
                x03_MAXIMUM_ANGLE_DEGREE,
            ):
                continue

            segment = TrainLineGeometry(EPSG_Type.EPSG_4326, segment_coordinates)
            segment.tags.update(line.tags)
            if line.identifier or line.tags.get("OBJECTID"):
                base = str(line.tags.get("OBJECTID") or line.identifier)
                main, separator, sub = base.rpartition("_")
                if separator and sub.isdigit():
                    base = main
                segment.identifier = f"{base}_{len(split_geometries)}"
                segment.identifier_lineage = {segment.identifier}
            split_geometries.append(segment)
            segment_coordinates = [vertex]

        segment_coordinates.append(coordinates[-1])
        segment = TrainLineGeometry(EPSG_Type.EPSG_4326, segment_coordinates)
        segment.tags.update(line.tags)
        if line.identifier or line.tags.get("OBJECTID"):
            base = str(line.tags.get("OBJECTID") or line.identifier)
            main, separator, sub = base.rpartition("_")
            if separator and sub.isdigit():
                base = main
            segment.identifier = f"{base}_{len(split_geometries)}"
            segment.identifier_lineage = {segment.identifier}
        split_geometries.append(segment)

        return split_geometries

    def split_train_line_geometry_passing_through_train_station(self, line: TrainLineGeometry) -> list[TrainLineGeometry]:
        geometry = line.EPSG_4326
        endpoints = (shapely.Point(geometry.coords[0]), shapely.Point(geometry.coords[-1]))
        station_polygons: list[shapely.Polygon] = []

        for station in self.train_station_geometries:
            polygon = station.EPSG_4326
            if polygon.covers(endpoints[0]) or polygon.covers(endpoints[1]):
                continue

            intersection = geometry.intersection(polygon)
            if intersection.difference(polygon.boundary).length == 0:
                continue
            station_polygons.append(polygon)

        if not station_polygons:
            return [line]

        remainder = geometry
        for polygon in station_polygons:
            remainder = remainder.difference(polygon)

        result: list[TrainLineGeometry] = []
        for segment in shapely.get_parts(remainder):
            if segment.geom_type != "LineString" or segment.is_empty or len(segment.coords) < 2:
                continue
            split_line = TrainLineGeometry(EPSG_Type.EPSG_4326, list(segment.coords))
            split_line.tags.update(line.tags)
            base = str(line.tags.get("OBJECTID") or line.identifier or "unidentified")
            split_line.identifier = f"{base}_{len(result)}"
            split_line.identifier_lineage = {split_line.identifier}
            result.append(split_line)

        return result

    async def task_export_train_lines_geojson_original(self, output_path: pathlib.Path) -> None:
        output_path.parent.mkdir(parents=True, exist_ok=True)
        data = [{"geometry": linestring.EPSG_4326, "id": linestring.identifier} for linestring in self.train_line_geometries]
        df = geopandas.GeoDataFrame(data, crs="EPSG:4326")
        df.to_file(output_path, driver="GeoJSON")

    async def task_train_lines_merge_1(self) -> None:
        """Merge aligned shared endpoints unless another line endpoint is nearby."""
        lines_by_index = dict(enumerate(self.train_line_geometries))
        order = list(lines_by_index)
        endpoint_indices: defaultdict[tuple[float, ...], set[int]] = defaultdict(set)
        coordinates_by_index: dict[int, list[tuple[float, ...]]] = {}
        endpoint_points: dict[tuple[int, int], shapely.Point] = {}
        endpoint_cells: dict[tuple[int, int], tuple[int, int]] = {}
        endpoint_grid: defaultdict[tuple[int, int], set[tuple[int, int]]] = defaultdict(set)
        cell_size = max(x02_MAXIMUM_DISPLACEMENT_METRE_LINE_TO_LINE, 1.0)
        cell_radius = 1 if x02_MAXIMUM_DISPLACEMENT_METRE_LINE_TO_LINE > 0 else 0

        def endpoint_cell(point: shapely.Point) -> tuple[int, int]:
            return int(point.x // cell_size), int(point.y // cell_size)

        def remove_line(index: int) -> None:
            for endpoint in set((coordinates_by_index[index][0], coordinates_by_index[index][-1])):
                endpoint_indices[endpoint].discard(index)
                if not endpoint_indices[endpoint]:
                    del endpoint_indices[endpoint]
            for endpoint_index in (0, -1):
                key = (index, endpoint_index)
                cell = endpoint_cells.pop(key)
                endpoint_grid[cell].remove(key)
                if not endpoint_grid[cell]:
                    del endpoint_grid[cell]
                del endpoint_points[key]

        def add_line(index: int, line: TrainLineGeometry) -> None:
            coordinates = list(line.EPSG_4326.coords)
            lines_by_index[index] = line
            coordinates_by_index[index] = coordinates
            for endpoint_index, coordinate in ((0, coordinates[0]), (-1, coordinates[-1])):
                endpoint_indices[coordinate].add(index)
                key = (index, endpoint_index)
                point = GeometryPoint.from_coordinate(EPSG_Type.EPSG_4326, coordinate).EPSG_3857
                cell = endpoint_cell(point)
                endpoint_points[key] = point
                endpoint_cells[key] = cell
                endpoint_grid[cell].add(key)

        def has_nearby_endpoint(joint: tuple[float, ...], excluded_indices: set[int]) -> bool:
            if x02_MAXIMUM_DISPLACEMENT_METRE_LINE_TO_LINE <= 0:
                return False

            point = GeometryPoint.from_coordinate(EPSG_Type.EPSG_4326, joint).EPSG_3857
            cell_x, cell_y = endpoint_cell(point)
            for x_offset in range(-cell_radius, cell_radius + 1):
                for y_offset in range(-cell_radius, cell_radius + 1):
                    for key in endpoint_grid.get((cell_x + x_offset, cell_y + y_offset), ()):
                        if key[0] in excluded_indices:
                            continue
                        if point.distance(endpoint_points[key]) <= x02_MAXIMUM_DISPLACEMENT_METRE_LINE_TO_LINE:
                            return True
            return False

        for index, line in lines_by_index.items():
            add_line(index, line)

        while True:
            merge_again = False
            for reference_index in order:
                reference = lines_by_index[reference_index]
                reference_coordinates = coordinates_by_index[reference_index]
                for joint_index, joint in ((0, reference_coordinates[0]), (-1, reference_coordinates[-1])):
                    candidate_indices = endpoint_indices[joint] - {reference_index}
                    if len(candidate_indices) != 1:
                        continue

                    candidate_index = next(iter(candidate_indices))
                    candidate = lines_by_index[candidate_index]
                    candidate_coordinates = list(coordinates_by_index[candidate_index])
                    if joint_index == 0:
                        if joint == candidate_coordinates[0]:
                            candidate_coordinates.reverse()
                        incoming_coordinates = candidate_coordinates[-2:]
                        outgoing_coordinates = reference_coordinates[:2]
                        coordinates = candidate_coordinates[:-1] + reference_coordinates
                    else:
                        if joint == candidate_coordinates[-1]:
                            candidate_coordinates.reverse()
                        incoming_coordinates = reference_coordinates[-2:]
                        outgoing_coordinates = candidate_coordinates[:2]
                        coordinates = reference_coordinates + candidate_coordinates[1:]

                    incoming = GeometryPointBearing.from_coordinates(
                        EPSG_Type.EPSG_4326,
                        incoming_coordinates[0],
                        incoming_coordinates[1],
                    )
                    outgoing = GeometryPointBearing.from_coordinates(
                        EPSG_Type.EPSG_4326,
                        outgoing_coordinates[0],
                        outgoing_coordinates[1],
                    )
                    if not GeometryCore.are_same_direction_degree(
                        incoming.bearing_degree,
                        outgoing.bearing_degree,
                        x03_MAXIMUM_ANGLE_DEGREE,
                    ):
                        continue
                    if has_nearby_endpoint(joint, {reference_index, candidate_index}):
                        continue

                    combined = TrainLineGeometry(EPSG_Type.EPSG_4326, coordinates)
                    combined.identifier_lineage = (
                        (reference.identifier_lineage or {reference.identifier})
                        | (candidate.identifier_lineage or {candidate.identifier})
                    )
                    combined.identifier = reference.identifier or candidate.identifier
                    combined.tags.update(reference.tags)
                    combined.tags.update(candidate.tags)
                    reference_position = order.index(reference_index)
                    candidate_position = order.index(candidate_index)
                    target_index = reference_index if reference_position < candidate_position else candidate_index
                    removed_index = candidate_index if target_index == reference_index else reference_index
                    remove_line(reference_index)
                    remove_line(candidate_index)
                    order.remove(removed_index)
                    add_line(target_index, combined)
                    merge_again = True
                    break
                if merge_again:
                    break
            if not merge_again:
                break

        self.train_line_geometries = [lines_by_index[index] for index in order]

    async def task_train_lines_merge_2(self) -> None:
        """Merge direction-aligned nearby endpoints, duplicating a shared line for branches."""
        lines_by_index = dict(enumerate(self.train_line_geometries))
        order = list(lines_by_index)
        coordinates_by_index: dict[int, list[tuple[float, ...]]] = {}
        endpoint_points: dict[tuple[int, int], shapely.Point] = {}
        endpoint_cells: dict[tuple[int, int], tuple[int, int]] = {}
        endpoint_grid: defaultdict[tuple[int, int], set[tuple[int, int]]] = defaultdict(set)
        cell_size = max(x02_MAXIMUM_DISPLACEMENT_METRE_LINE_TO_LINE, 1.0)
        cell_radius = 1 if x02_MAXIMUM_DISPLACEMENT_METRE_LINE_TO_LINE > 0 else 0

        def endpoint_cell(point: shapely.Point) -> tuple[int, int]:
            return int(point.x // cell_size), int(point.y // cell_size)

        def update_line(index: int, line: TrainLineGeometry, add: bool) -> None:
            if not add:
                for endpoint_index in (0, -1):
                    key = (index, endpoint_index)
                    cell = endpoint_cells.pop(key)
                    endpoint_grid[cell].remove(key)
                    if not endpoint_grid[cell]:
                        del endpoint_grid[cell]
                    del endpoint_points[key]
                del coordinates_by_index[index]
                return

            coordinates = list(line.EPSG_4326.coords)
            coordinates_by_index[index] = coordinates
            for endpoint_index, coordinate in ((0, coordinates[0]), (-1, coordinates[-1])):
                key = (index, endpoint_index)
                point = GeometryPoint.from_coordinate(EPSG_Type.EPSG_4326, coordinate).EPSG_3857
                cell = endpoint_cell(point)
                endpoint_points[key] = point
                endpoint_cells[key] = cell
                endpoint_grid[cell].add(key)

        for line_index, line in lines_by_index.items():
            update_line(line_index, line, True)

        def combine_lines(left_key: tuple[int, int], right_key: tuple[int, int]) -> TrainLineGeometry | None:
            left_index, left_endpoint = left_key
            right_index, right_endpoint = right_key
            left_coordinates = list(coordinates_by_index[left_index])
            right_coordinates = list(coordinates_by_index[right_index])
            if left_endpoint == 0:
                left_coordinates.reverse()
            if right_endpoint == -1:
                right_coordinates.reverse()

            incoming = GeometryPointBearing.from_coordinates(
                EPSG_Type.EPSG_4326,
                left_coordinates[-2],
                left_coordinates[-1],
            )
            outgoing = GeometryPointBearing.from_coordinates(
                EPSG_Type.EPSG_4326,
                right_coordinates[0],
                right_coordinates[1],
            )
            endpoints_coincide = left_coordinates[-1][:2] == right_coordinates[0][:2]
            endpoints_are_near = endpoint_points[left_key].distance(endpoint_points[right_key]) <= SIMPLIFICATION_METRE
            if endpoints_coincide or endpoints_are_near:
                aligned = GeometryCore.are_same_direction_degree(
                    incoming.bearing_degree,
                    outgoing.bearing_degree,
                    x03_MAXIMUM_ANGLE_DEGREE,
                )
                coordinates = left_coordinates + (right_coordinates[1:] if endpoints_coincide else right_coordinates)
            else:
                connector = GeometryPointBearing.from_coordinates(
                    EPSG_Type.EPSG_4326,
                    left_coordinates[-1],
                    right_coordinates[0],
                )
                aligned = GeometryCore.are_same_direction_degree(
                    incoming.bearing_degree,
                    connector.bearing_degree,
                    x03_MAXIMUM_ANGLE_DEGREE,
                ) and GeometryCore.are_same_direction_degree(
                    connector.bearing_degree,
                    outgoing.bearing_degree,
                    x03_MAXIMUM_ANGLE_DEGREE,
                )
                coordinates = left_coordinates + right_coordinates
            if not aligned:
                return None

            combined = TrainLineGeometry(EPSG_Type.EPSG_4326, coordinates)
            combined.identifier_lineage = (
                (lines_by_index[left_index].identifier_lineage or {lines_by_index[left_index].identifier})
                | (lines_by_index[right_index].identifier_lineage or {lines_by_index[right_index].identifier})
            )
            combined.identifier = MainRoutine.canonical_train_line_identifier(combined.identifier_lineage)
            combined.tags.update(lines_by_index[left_index].tags)
            combined.tags.update(lines_by_index[right_index].tags)
            return combined

        while True:
            endpoint_keys = [(line_index, endpoint_index) for line_index in order for endpoint_index in (0, -1)]
            key_order = {key: index for index, key in enumerate(endpoint_keys)}
            endpoint_matches: defaultdict[tuple[int, int], list[tuple[tuple[int, int], float]]] = defaultdict(list)
            for left_index, left_key in enumerate(endpoint_keys):
                left_point = endpoint_points[left_key]
                cell_x, cell_y = endpoint_cells[left_key]
                candidate_keys = set()
                for x_offset in range(-cell_radius, cell_radius + 1):
                    for y_offset in range(-cell_radius, cell_radius + 1):
                        candidate_keys.update(endpoint_grid.get((cell_x + x_offset, cell_y + y_offset), ()))
                candidate_indices = sorted(key_order[key] for key in candidate_keys if key_order[key] > left_index and key[0] != left_key[0])
                for right_index in candidate_indices:
                    right_key = endpoint_keys[right_index]
                    right_point = endpoint_points[right_key]
                    distance = left_point.distance(right_point)
                    if distance <= x02_MAXIMUM_DISPLACEMENT_METRE_LINE_TO_LINE:
                        endpoint_matches[left_key].append((right_key, distance))
                        endpoint_matches[right_key].append((left_key, distance))

            aligned_matches: defaultdict[tuple[int, int], list[tuple[int, int]]] = defaultdict(list)
            combined_by_pair: dict[tuple[tuple[int, int], tuple[int, int]], TrainLineGeometry] = {}
            for left_key, candidates in endpoint_matches.items():
                for right_key, _ in candidates:
                    if key_order[left_key] >= key_order[right_key]:
                        continue
                    combined = combine_lines(left_key, right_key)
                    if combined is None:
                        continue
                    aligned_matches[left_key].append(right_key)
                    aligned_matches[right_key].append(left_key)
                    combined_by_pair[(left_key, right_key)] = combined

            branch_merges: list[tuple[tuple[int, int], list[tuple[int, int]]]] = []
            claimed_line_indices: set[int] = set()
            for center_key in endpoint_keys:
                leaves_by_line = {key[0]: key for key in aligned_matches.get(center_key, ()) if len(aligned_matches[key]) == 1 and aligned_matches[key][0] == center_key}
                leaves = list(leaves_by_line.values())
                if len(leaves) < 2:
                    continue

                line_indices = {center_key[0], *(key[0] for key in leaves)}
                if line_indices & claimed_line_indices:
                    continue
                claimed_line_indices.update(line_indices)
                branch_merges.append((center_key, leaves))

            if branch_merges:
                removed_indices = {center_key[0] for center_key, _ in branch_merges}
                for center_key, leaves in branch_merges:
                    for line_index in {center_key[0], *(key[0] for key in leaves)}:
                        update_line(line_index, lines_by_index[line_index], False)

                for center_key, leaves in branch_merges:
                    for leaf_key in leaves:
                        leaf_index = leaf_key[0]
                        pair = (center_key, leaf_key) if key_order[center_key] < key_order[leaf_key] else (leaf_key, center_key)
                        combined = combined_by_pair[pair]
                        lines_by_index[leaf_index] = combined
                        update_line(leaf_index, combined, True)
                order = [line_index for line_index in order if line_index not in removed_indices]
            else:
                pair_merges: list[tuple[tuple[int, int], tuple[int, int], TrainLineGeometry]] = []
                claimed_line_indices = set()
                for left_key in endpoint_keys:
                    candidates = endpoint_matches.get(left_key, ())
                    if len(candidates) != 1:
                        continue
                    right_key, _ = candidates[0]
                    if key_order[left_key] >= key_order[right_key]:
                        continue
                    reverse_candidates = endpoint_matches[right_key]
                    if len(reverse_candidates) != 1 or reverse_candidates[0][0] != left_key:
                        continue

                    line_indices = {left_key[0], right_key[0]}
                    if line_indices & claimed_line_indices:
                        continue
                    combined = combined_by_pair.get((left_key, right_key))
                    if combined is None:
                        continue
                    claimed_line_indices.update(line_indices)
                    pair_merges.append((left_key, right_key, combined))

                removed_indices = set()
                for left_key, right_key, combined in pair_merges:
                    left_index, _ = left_key
                    right_index, _ = right_key
                    update_line(left_index, lines_by_index[left_index], False)
                    update_line(right_index, lines_by_index[right_index], False)
                    lines_by_index[left_index] = combined
                    update_line(left_index, combined, True)
                    removed_indices.add(right_index)
                order = [line_index for line_index in order if line_index not in removed_indices]

            if not branch_merges and not pair_merges:
                break

        self.train_line_geometries = [lines_by_index[index] for index in order]
        self.normalize_train_line_identifiers(self.train_line_geometries)

    async def task_train_lines_assign_train_stations(self) -> None:
        station_index = TrainStationSpatialIndex(self.train_stations)
        self.train_line_geometries = [self.task_train_line_assign_train_stations((geometry, self.train_stations), station_index) for geometry in self.train_line_geometries]

    @staticmethod
    def task_train_line_assign_train_stations(
        args: tuple[TrainLineGeometry, list[TrainStation]],
        station_index: TrainStationSpatialIndex | None = None,
    ) -> TrainLineGeometry:
        geometry, train_stations = args
        station_index = station_index or TrainStationSpatialIndex(train_stations)
        start_stations: list[TrainStationDistance] = TrainLineGeometry.nearest_train_stations(train_stations, geometry.start.vertex, x02_MAXIMUM_DISPLACEMENT_METRE_LINE_TO_STATION, station_index)
        end_stations: list[TrainStationDistance] = TrainLineGeometry.nearest_train_stations(train_stations, geometry.end.vertex, x02_MAXIMUM_DISPLACEMENT_METRE_LINE_TO_STATION, station_index)
        if not start_stations and not end_stations:
            return geometry
        elif not start_stations:
            geometry.end_station = end_stations[0].station
        elif not end_stations:
            geometry.start_station = start_stations[0].station
        else:
            common_lines: set[str] = {i.station.line for i in start_stations} & {i.station.line for i in end_stations}
            if common_lines:
                starts: dict[str, TrainStationDistance] = {i.station.line: i for i in start_stations}
                ends: dict[str, TrainStationDistance] = {i.station.line: i for i in end_stations}
                start_line_order = {item.station.line: index for index, item in enumerate(start_stations) if item.station.line in common_lines}

                candidates: list[tuple[float, TrainStationDistance, TrainStationDistance]] = []
                for line in sorted(common_lines, key=lambda item: start_line_order[item], reverse=True):
                    start = starts.get(line)
                    end = ends.get(line)
                    candidates.append((start.distance + end.distance, start, end))

                _, best_start, best_end = min(candidates, key=lambda x: x[0])
                if best_start.station.english_lower != best_end.station.english_lower and best_start.station.code != best_end.station.code and best_start.station.line == best_end.station.line:
                    geometry.start_station = best_start.station
                    geometry.end_station = best_end.station
                elif best_start.distance < best_end.distance:
                    geometry.start_station = best_start.station
                else:
                    geometry.end_station = best_end.station
            else:
                best_start = start_stations[0]
                best_end = end_stations[0]
                if best_start.station.english_lower != best_end.station.english_lower and best_start.station.code != best_end.station.code and best_start.station.line == best_end.station.line:
                    geometry.start_station = best_start.station
                    geometry.end_station = best_end.station

        return geometry

    async def task_export_train_lines_geojson_processed(self, output_path: pathlib.Path) -> None:
        output_path.parent.mkdir(parents=True, exist_ok=True)
        self.normalize_train_line_identifiers(self.train_line_geometries)
        data = [
            {
                "geometry": linestring.EPSG_4326,
                "id": linestring.identifier,
                "start": linestring.start_station.code if linestring.start_station else "",
                "end": linestring.end_station.code if linestring.end_station else "",
                "merge": "",
                "retain": True,
            }
            for linestring in sorted(
                self.train_line_geometries,
                key=lambda linestring: MainRoutine.train_line_identifier_sort_key(linestring.identifier),
            )
        ]
        df = geopandas.GeoDataFrame(data, crs="EPSG:4326")
        wkb = df.geometry.to_wkb()
        df = df.loc[~wkb.duplicated()].copy()
        ordered_indices = sorted(df.index, key=lambda index: int(df.at[index, "id"]))
        df = df.loc[ordered_indices]
        df.to_file(output_path, driver="GeoJSON")

    @staticmethod
    def normalize_train_line_identifiers(lines: list[TrainLineGeometry]) -> None:
        """Assign deterministic, unique identifiers to merged and branched lines."""
        keyed_lines: list[tuple[str, bytes, TrainLineGeometry]] = []
        for line in lines:
            lineage = line.identifier_lineage or ({line.identifier} if line.identifier else set())
            base = MainRoutine.canonical_train_line_identifier(lineage)
            keyed_lines.append((base, line.EPSG_4326.wkb, line))

        def numeric_base(identifier: str) -> int | None:
            main, separator, sub = identifier.rpartition("_")
            candidate = main if separator and sub.isdigit() else identifier
            return int(candidate) if candidate.isdigit() else None

        reserved = {
            numeric_base(base)
            for base, _, _ in keyed_lines
            if numeric_base(base) is not None
        }
        reserved.discard(None)

        used: set[str] = set()
        used_numbers: set[int] = set()
        next_fallback = 0
        for base, _, line in sorted(
            keyed_lines,
            key=lambda item: (
                numeric_base(item[0]) is None,
                numeric_base(item[0]) if numeric_base(item[0]) is not None else 0,
                item[1],
            ),
        ):
            candidate = numeric_base(base)
            if candidate is not None and candidate not in used_numbers:
                reconciled = candidate
            else:
                if candidate is not None:
                    reconciled = candidate + 1
                    while reconciled in reserved or reconciled in used_numbers:
                        reconciled += 1
                else:
                    reconciled = next_fallback
                    while reconciled in reserved or reconciled in used_numbers:
                        reconciled += 1
                    next_fallback = reconciled + 1

            identifier = str(reconciled)
            line.identifier = identifier
            used.add(identifier)
            used_numbers.add(reconciled)

    @staticmethod
    def canonical_train_line_identifier(lineage: set[str]) -> str:
        identifiers = {str(identifier) for identifier in lineage if str(identifier)}
        if not identifiers:
            return "unidentified"
        return min(identifiers, key=MainRoutine.train_line_identifier_sort_key)

    @staticmethod
    def train_line_identifier_sort_key(identifier: str) -> tuple[int, int | str, int, int | str, str]:
        main, separator, sub = str(identifier).rpartition("_")
        if not separator:
            return 1, str(identifier), 1, "", str(identifier)

        main_key: int | str = int(main) if main.isdigit() else main
        sub_key: int | str = int(sub) if sub.isdigit() else sub
        main_category = 0 if isinstance(main_key, int) else 1
        sub_category = 0 if isinstance(sub_key, int) else 1
        return main_category, main_key, sub_category, sub_key, str(identifier)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("database_path", type=pathlib.Path, help="Path to the SQLite database file")
    parser.add_argument("train_station_input_path", type=pathlib.Path, help="Path to the Train Station Input GeoJSON file")
    parser.add_argument("train_station_output_path", type=pathlib.Path, help="Path to the Train Station Output GeoJSON file")
    parser.add_argument("train_Line_input_path", type=pathlib.Path, help="Path to the Train Line Input GeoJSON file")
    parser.add_argument("train_Line_output_path_original", type=pathlib.Path, help="Path to the Original Train Line Output GeoJSON file")
    parser.add_argument("train_Line_output_path_processed", type=pathlib.Path, help="Path to the Processed Train Line Output GeoJSON file")
    args: argparse.Namespace = parser.parse_args()

    routine = MainRoutine()
    try:
        asyncio.run(
            routine.run(
                args.database_path,
                args.train_station_input_path,
                args.train_station_output_path,
                args.train_Line_input_path,
                args.train_Line_output_path_original,
                args.train_Line_output_path_processed,
            )
        )
    except KeyboardInterrupt:
        pass
