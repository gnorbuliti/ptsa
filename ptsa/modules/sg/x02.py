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
from ptsa.modules.sg.containers.train_line import TrainLineGeometry
from ptsa.modules.sg.containers.train_station import TrainStation, TrainStationDistance, TrainStationGeometry
from ptsa.workflow.task_manager import ApplicationModulePackage
from ptsa.workflow.task_queue import WorkerPool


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
        for i in self.train_stations:
            i.polygons.extend(j for j in self.train_station_geometries if i.code in j.codes)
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
        cursor = connection.cursor()
        cursor.execute(f"PRAGMA table_info({table_name})")
        columns = [row[1] for row in cursor.fetchall()]

        if column_name not in columns:
            cursor.execute(f"ALTER TABLE {table_name} ADD COLUMN {column_name} {column_type}")
            connection.commit()

        for train_station in self.train_stations:
            if train_station.polygons:
                polygon: str = ",".join([f"{i[1]},{i[0]}" for i in train_station.polygons[0].EPSG_4326.exterior.coords])
                cursor.execute(f"UPDATE {table_name} SET Geometry=? WHERE Code=?", (polygon, train_station.code))
                connection.commit()
            else:
                cursor.execute(f"UPDATE {table_name} SET Geometry=? WHERE Code=?", ("", train_station.code))
            connection.commit()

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

        grouped = defaultdict(list)
        for item in self.train_line_geometries:
            grouped[item.tags["OBJECTID"]].append(item)

        grouped_dict: dict[str, list[TrainStationGeometry]] = dict(grouped)
        for items in grouped_dict.values():
            for index, item in enumerate(items):
                item.identifier = f"{item.tags['OBJECTID']}_{index}"

        self.train_line_geometries = self.split_train_line_geometry_intersection(self.train_line_geometries)
        self.train_line_geometries = self.split_train_line_geometry_intersection_near_endpoints(self.train_line_geometries)
        self.train_line_geometries = [segment for line in self.train_line_geometries for segment in self.split_train_line_geometry_direction(line)]
    
    @staticmethod
    def split_train_line_geometry_intersection(lines: list[TrainLineGeometry]) -> list[TrainLineGeometry]:
        """Split lines at unique point intersections near another line's endpoint."""
        if len(lines) < 2:
            return lines

        geometries = [line.EPSG_4326 for line in lines]
        tree = shapely.STRtree(geometries)
        split_points: defaultdict[int, list[shapely.Point]] = defaultdict(list)

        for line_a_index, line_a in enumerate(lines):
            intersecting_line_indices = [
                int(line_b_index)
                for line_b_index in tree.query(geometries[line_a_index], predicate="intersects")
                if line_a_index != line_b_index
            ]
            if len(intersecting_line_indices) != 1:
                continue

            line_b_index = intersecting_line_indices[0]
            intersection = geometries[line_a_index].intersection(geometries[line_b_index])
            if intersection.geom_type != "Point":
                continue

            intersection_point = GeometryPoint.from_coordinate(EPSG_Type.EPSG_4326, intersection.coords[0])
            if min(
                intersection_point.EPSG_3857.distance(line_a.start.vertex.EPSG_3857),
                intersection_point.EPSG_3857.distance(line_a.end.vertex.EPSG_3857),
            ) <= x02_MAXIMUM_DISPLACEMENT_METRE_LINE_TO_LINE:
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
            segments = [
                shapely.ops.substring(geometry, start, end)
                for start, end in zip(boundaries, boundaries[1:])
            ]
            for segment_index, segment in enumerate(segments):
                split_line = TrainLineGeometry(EPSG_Type.EPSG_4326, list(segment.coords))
                split_line.identifier = f"{line.identifier}_{segment_index}" if line.identifier else ""
                split_line.tags.update(line.tags)
                result.append(split_line)

        return result

    @staticmethod
    def split_train_line_geometry_intersection_near_endpoints(lines: list[TrainLineGeometry]) -> list[TrainLineGeometry]:
        """Split line interiors near either endpoint of another line within the displacement threshold."""
        if len(lines) < 2:
            return lines

        geometries_4326 = [line.EPSG_4326 for line in lines]
        geometries_3857 = [line.EPSG_3857 for line in lines]
        split_points: defaultdict[int, list[shapely.Point]] = defaultdict(list)
        tree = shapely.STRtree(geometries_3857)

        for line_a_index, line_a in enumerate(lines):
            for endpoint in (line_a.start.vertex.EPSG_3857, line_a.end.vertex.EPSG_3857):
                candidate_indices = sorted(
                    int(index)
                    for index in tree.query(endpoint.buffer(x02_MAXIMUM_DISPLACEMENT_METRE_LINE_TO_LINE))
                )
                for line_b_index in candidate_indices:
                    if line_a_index == line_b_index:
                        continue
                    if geometries_4326[line_a_index].intersects(geometries_4326[line_b_index]):
                        continue

                    line_b_3857 = geometries_3857[line_b_index]
                    nearest = shapely.ops.nearest_points(endpoint, line_b_3857)[1]
                    if nearest.distance(endpoint) > x02_MAXIMUM_DISPLACEMENT_METRE_LINE_TO_LINE:
                        continue

                    line_b_coordinates = list(geometries_3857[line_b_index].coords)
                    line_b_start = shapely.Point(line_b_coordinates[0])
                    line_b_end = shapely.Point(line_b_coordinates[-1])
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
            segments = [
                shapely.ops.substring(geometry, start, end)
                for start, end in zip(boundaries, boundaries[1:])
            ]
            for segment_index, segment in enumerate(segments):
                split_line = TrainLineGeometry(EPSG_Type.EPSG_4326, list(segment.coords))
                split_line.identifier = f"{line.identifier}_{segment_index}" if line.identifier else ""
                split_line.tags.update(line.tags)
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
            split_geometries.append(segment)
            segment_coordinates = [vertex]

        segment_coordinates.append(coordinates[-1])
        segment = TrainLineGeometry(EPSG_Type.EPSG_4326, segment_coordinates)
        segment.tags.update(line.tags)
        split_geometries.append(segment)

        for index, segment in enumerate(split_geometries):
            segment.identifier = f"{line.identifier}_{index}" if len(split_geometries) > 1 and line.identifier else line.identifier
        return split_geometries

    async def task_export_train_lines_geojson_original(self, output_path: pathlib.Path) -> None:
        output_path.parent.mkdir(parents=True, exist_ok=True)
        data = [{"geometry": linestring.EPSG_4326, "id": linestring.identifier} for linestring in self.train_line_geometries]
        df = geopandas.GeoDataFrame(data, crs="EPSG:4326")
        df.to_file(output_path, driver="GeoJSON")

    async def task_train_lines_merge_1(self) -> None:
        """Merge uniquely shared, direction-aligned train-line endpoints."""
        active = list(self.train_line_geometries)
        merge_again = True
        while merge_again:
            merge_again = False
            endpoint_indices: defaultdict[tuple[float, ...], set[int]] = defaultdict(set)
            coordinates_by_index: list[list[tuple[float, ...]]] = []
            for index, line in enumerate(active):
                coordinates = list(line.EPSG_4326.coords)
                coordinates_by_index.append(coordinates)
                endpoint_indices[coordinates[0]].add(index)
                endpoint_indices[coordinates[-1]].add(index)

            for reference_index, reference in enumerate(active):
                reference_coordinates = coordinates_by_index[reference_index]
                for joint_index, joint in ((0, reference_coordinates[0]), (-1, reference_coordinates[-1])):
                    candidate_indices = endpoint_indices[joint] - {reference_index}
                    if len(candidate_indices) != 1:
                        continue

                    candidate_index = candidate_indices.pop()
                    candidate = active[candidate_index]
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

                    combined = TrainLineGeometry(EPSG_Type.EPSG_4326, coordinates)
                    combined.identifier = reference.identifier or candidate.identifier
                    combined.tags.update(reference.tags)
                    combined.tags.update(candidate.tags)
                    active.pop(candidate_index)
                    if candidate_index < reference_index:
                        reference_index -= 1
                    active[reference_index] = combined
                    merge_again = True
                    break
                if merge_again:
                    break

        self.train_line_geometries = active

    async def task_train_lines_merge_2(self) -> None:
        """Merge uniquely matched train-line endpoints within displacement and angle tolerances."""
        active = list(self.train_line_geometries)
        merged:bool = True
        while merged:
            coordinates_by_index = [list(line.EPSG_4326.coords) for line in active]
            endpoint_keys: list[tuple[int, int]] = []
            endpoint_points: list[shapely.Point] = []
            for line_index, coordinates in enumerate(coordinates_by_index):
                for endpoint_index, coordinate_index in ((0, 0), (-1, -1)):
                    endpoint_keys.append((line_index, endpoint_index))
                    endpoint_points.append(
                        GeometryPoint.from_coordinate(
                            EPSG_Type.EPSG_4326,
                            coordinates[coordinate_index],
                        ).EPSG_3857
                    )

            endpoint_matches: defaultdict[tuple[int, int], list[tuple[tuple[int, int], float]]] = defaultdict(list)
            if endpoint_points:
                endpoint_tree = shapely.STRtree(endpoint_points)
                for left_index, left_point in enumerate(endpoint_points):
                    left_key = endpoint_keys[left_index]
                    candidate_indices = sorted(
                        int(index)
                        for index in endpoint_tree.query(
                            left_point.buffer(x02_MAXIMUM_DISPLACEMENT_METRE_LINE_TO_LINE)
                        )
                    )
                    for right_index in candidate_indices:
                        if right_index <= left_index:
                            continue

                        right_key = endpoint_keys[right_index]
                        if left_key[0] == right_key[0]:
                            continue

                        right_point = endpoint_points[right_index]
                        distance = left_point.distance(right_point)
                        if distance <= x02_MAXIMUM_DISPLACEMENT_METRE_LINE_TO_LINE:
                            endpoint_matches[left_key].append((right_key, distance))
                            endpoint_matches[right_key].append((left_key, distance))

            merged = False
            for left_key, candidates in endpoint_matches.items():
                if len(candidates) != 1:
                    continue
                right_key, distance = candidates[0]
                if left_key >= right_key:
                    continue
                reverse_candidates = endpoint_matches[right_key]
                if len(reverse_candidates) != 1 or reverse_candidates[0][0] != left_key:
                    continue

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
                if left_coordinates[-1][:2] == right_coordinates[0][:2]:
                    aligned = GeometryCore.are_same_direction_degree(
                        incoming.bearing_degree,
                        outgoing.bearing_degree,
                        x03_MAXIMUM_ANGLE_DEGREE,
                    )
                    coordinates = left_coordinates + right_coordinates[1:]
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
                    continue

                combined = TrainLineGeometry(EPSG_Type.EPSG_4326, coordinates)
                combined.identifier = active[left_index].identifier or active[right_index].identifier
                combined.tags.update(active[left_index].tags)
                combined.tags.update(active[right_index].tags)
                active[left_index] = combined
                active.pop(right_index)
                merged = True
                break

        self.train_line_geometries = active

    async def task_train_lines_assign_train_stations(self) -> None:
        arguments = [(geometry, self.train_stations) for geometry in self.train_line_geometries]
        worker_pool = WorkerPool()
        try:
            futures = worker_pool.submit_chunks(self.task_train_line_assign_train_stations, arguments)
            assigned_geometries: list[TrainLineGeometry] = []
            for future in futures:
                result = future.result()
                if isinstance(result, BaseException):
                    raise result
                assigned_geometries.extend(result)
            self.train_line_geometries = assigned_geometries
        finally:
            worker_pool.shutdown()

    @staticmethod
    def task_train_line_assign_train_stations(args: tuple[TrainLineGeometry, list[TrainStation]]) -> TrainLineGeometry:
        geometry, train_stations = args
        start_stations: list[TrainStationDistance] = TrainLineGeometry.nearest_train_stations(train_stations, geometry.start.vertex, x02_MAXIMUM_DISPLACEMENT_METRE_LINE_TO_STATION)
        end_stations: list[TrainStationDistance] = TrainLineGeometry.nearest_train_stations(train_stations, geometry.end.vertex, x02_MAXIMUM_DISPLACEMENT_METRE_LINE_TO_STATION)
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

                candidates: list[tuple[float, TrainStationDistance, TrainStationDistance]] = []
                for line in common_lines:
                    start = starts.get(line)
                    end = ends.get(line)
                    candidates.append((start.distance + end.distance, start, end))

                _, best_start, best_end = min(candidates, key=lambda x: x[0])
                if best_start.station.english_lower != best_end.station.english_lower:
                    geometry.start_station = best_start.station
                    geometry.end_station = best_end.station
                elif best_start.distance < best_end.distance:
                    geometry.start_station = best_start.station
                else:
                    geometry.end_station = best_end.station
            elif start_stations[0].station.english_lower != end_stations[0].station.english_lower:
                geometry.start_station = start_stations[0].station
                geometry.end_station = end_stations[0].station

        return geometry

    async def task_export_train_lines_geojson_processed(self, output_path: pathlib.Path) -> None:
        output_path.parent.mkdir(parents=True, exist_ok=True)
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
        df.to_file(output_path, driver="GeoJSON")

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
