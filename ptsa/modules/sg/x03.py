import argparse
import asyncio
import enum
import math
import pathlib

import geographiclib.geodesic
import geopandas
import shapely

from ptsa.geospatial.geometry.core import Coordinate
from ptsa.geospatial.geometry.enumeration import EPSG_Type
from ptsa.geospatial.geometry.point import GeometryPoint
from ptsa.geospatial.geometry.tools import bezier_connection
from ptsa.modules.sg.constants import PRECISION, SIMPLIFICATION_METRE, x03_BEZIER_POINT_SPACING_METRE, x03_MAXIMUM_ANGLE_DEGREE, x03_MAXIMUM_DISPLACEMENT_METRE
from ptsa.modules.sg.containers.train_line import TrainLineGeometry
from ptsa.workflow.task_manager import ApplicationModulePackage


class TrainLineMergedType(enum.IntEnum):
    ES = 1
    EE = 2
    SS = 3
    SE = 4


class TrainLineGeometryx03(TrainLineGeometry):
    @property
    def is_matched(self) -> bool:
        return bool(self.start_code and self.end_code and not self.merge_ids) and self.start_code != self.end_code

    @property
    def is_merging(self) -> bool:
        return bool(self.start_code) != bool(self.end_code) and bool(self.merge_ids)

    def __init__(self, EPSG: EPSG_Type, coordinates: list[Coordinate]):
        super().__init__(EPSG, coordinates)
        self.start_code: str = ""
        self.end_code: str = ""
        self.merge_ids: set[str] = set()
        self.merged_with: set[str] = set()


class TrainLineMergedGeometry:
    def __init__(self, CAT: TrainLineMergedType, reference: TrainLineGeometryx03, candidate: TrainLineGeometryx03, maximum_displacement_metre: float, maximum_angle_degree: float):
        self.CAT = CAT
        self.reference: TrainLineGeometryx03 = reference
        self.candidate: TrainLineGeometryx03 = candidate
        self.maximum_displacement_metre: float = maximum_displacement_metre
        self.maximum_angle_degree: float = maximum_angle_degree

        match CAT:
            case TrainLineMergedType.ES:
                self.distance: float = reference.end.vertex.EPSG_3857.distance(candidate.start.vertex.EPSG_3857)
            case TrainLineMergedType.EE:
                self.distance: float = reference.end.vertex.EPSG_3857.distance(candidate.end.vertex.EPSG_3857)
            case TrainLineMergedType.SS:
                self.distance: float = reference.start.vertex.EPSG_3857.distance(candidate.start.vertex.EPSG_3857)
            case TrainLineMergedType.SE:
                self.distance: float = reference.start.vertex.EPSG_3857.distance(candidate.end.vertex.EPSG_3857)

    @staticmethod
    def is_equal(reference: Coordinate, candidate: Coordinate) -> bool:
        return all(math.isclose(a, b) for a, b in zip(reference, candidate))

    @property
    def start_code(self) -> str:
        match self.CAT:
            case TrainLineMergedType.ES:
                return self.reference.start_code
            case TrainLineMergedType.EE:
                return self.reference.start_code
            case TrainLineMergedType.SS:
                return self.reference.end_code
            case TrainLineMergedType.SE:
                return self.reference.end_code

    @property
    def end_code(self) -> str:
        match self.CAT:
            case TrainLineMergedType.ES:
                return self.candidate.end_code
            case TrainLineMergedType.EE:
                return self.candidate.start_code
            case TrainLineMergedType.SS:
                return self.candidate.end_code
            case TrainLineMergedType.SE:
                return self.candidate.start_code

    @property
    def EPSG_4326_coordinates(self) -> list[Coordinate]:
        match self.CAT:
            case TrainLineMergedType.ES:
                reference_coordinates = list(self.reference.EPSG_4326.coords)
                candidate_coordinates = list(self.candidate.EPSG_4326.coords)
            case TrainLineMergedType.EE:
                reference_coordinates = list(self.reference.EPSG_4326.coords)
                candidate_coordinates = list(self.candidate.EPSG_4326.coords)[::-1]
            case TrainLineMergedType.SS:
                reference_coordinates = list(self.reference.EPSG_4326.coords)[::-1]
                candidate_coordinates = list(self.candidate.EPSG_4326.coords)
                r0 = reference_coordinates[-1]
                c0 = candidate_coordinates[0]
            case TrainLineMergedType.SE:
                reference_coordinates = list(self.reference.EPSG_4326.coords)[::-1]
                candidate_coordinates = list(self.candidate.EPSG_4326.coords)[::-1]

        r0 = reference_coordinates[-1]
        c0 = candidate_coordinates[0]
        if self.is_equal(r0, c0):
            return reference_coordinates + candidate_coordinates[1:]

        while True:
            r1 = reference_coordinates[-2]
            c1 = candidate_coordinates[1]

            bearing_r: float = geographiclib.geodesic.Geodesic.WGS84.Inverse(r1[1], r1[0], r0[1], r0[0])["azi1"]
            bearing_rc: float = geographiclib.geodesic.Geodesic.WGS84.Inverse(r0[1], r0[0], c0[1], c0[0])["azi1"]
            bearing_c: float = geographiclib.geodesic.Geodesic.WGS84.Inverse(c0[1], c0[0], c1[1], c1[0])["azi1"]

            if GeometryPoint.are_same_direction_degree(bearing_r, bearing_rc, self.maximum_angle_degree) and GeometryPoint.are_same_direction_degree(bearing_rc, bearing_c, self.maximum_angle_degree):
                break

            r0 = r1
            c0 = c1
            if len(reference_coordinates) > 2:
                reference_coordinates = reference_coordinates[:-1]
            if len(candidate_coordinates) > 2:
                candidate_coordinates = candidate_coordinates[1:]
            if len(reference_coordinates) <= 2 and len(candidate_coordinates) <= 2:
                return reference_coordinates + candidate_coordinates

        concatenated_coordinates = reference_coordinates + candidate_coordinates
        if len(reference_coordinates) < 2 or len(candidate_coordinates) < 2:
            return concatenated_coordinates
        if self.is_equal(r1, r0) or self.is_equal(c0, c1):
            return concatenated_coordinates

        try:
            curve = bezier_connection(
                GeometryPoint.from_coordinate(EPSG_Type.EPSG_4326, reference_coordinates[-2]),
                GeometryPoint.from_coordinate(EPSG_Type.EPSG_4326, reference_coordinates[-1]),
                GeometryPoint.from_coordinate(EPSG_Type.EPSG_4326, candidate_coordinates[0]),
                GeometryPoint.from_coordinate(EPSG_Type.EPSG_4326, candidate_coordinates[1]),
                n=max(3, math.ceil(self.distance / x03_BEZIER_POINT_SPACING_METRE) + 1),
            )
            curve_coordinates = list(curve.EPSG_4326.coords)
            if len(curve_coordinates) < 3 or not curve.EPSG_4326.is_valid or any(not math.isfinite(value) for point in curve_coordinates for value in point):
                return concatenated_coordinates
        except (ArithmeticError, AttributeError, IndexError, RuntimeWarning, TypeError, ValueError, shapely.errors.GEOSException):
            return concatenated_coordinates

        return reference_coordinates + curve_coordinates[1:] + candidate_coordinates[1:]


class TaskType(enum.IntEnum):
    TrainLine_Load_GeoJSON = 100
    TrainLine_Merge = 101
    TrainLine_Export_GeoJSON_Merged = 102
    TrainLine_Export_GeoJSON_Unmerged = 103


class MainRoutine(ApplicationModulePackage):
    def __init__(self):
        super().__init__(
            {
                TaskType.TrainLine_Load_GeoJSON: [TaskType.TrainLine_Merge],
                TaskType.TrainLine_Merge: [TaskType.TrainLine_Export_GeoJSON_Merged, TaskType.TrainLine_Export_GeoJSON_Unmerged],
            },
            {
                TaskType.TrainLine_Merge: [TaskType.TrainLine_Load_GeoJSON],
                TaskType.TrainLine_Export_GeoJSON_Merged: [TaskType.TrainLine_Merge],
                TaskType.TrainLine_Export_GeoJSON_Unmerged: [TaskType.TrainLine_Merge],
            },
        )

        self.train_line_geometries: list[TrainLineGeometryx03] = []
        self.merged: list[TrainLineGeometryx03] = []
        self.unmerged: list[TrainLineGeometryx03] = []

    async def run(self, train_line_input_path: pathlib.Path, train_line_output_path_merged: pathlib.Path, train_line_output_path_unmerged: pathlib.Path):
        self.tracker.start("x03")
        self.task_add(TaskType.TrainLine_Load_GeoJSON, self.task_load_geojson_train_lines, train_line_input_path)
        while self.tasks:
            next_tasks: set[TaskType] = await self.task_next()
            for i in next_tasks:
                match i:
                    case TaskType.TrainLine_Merge:
                        self.task_add(i, self.task_train_lines_merge)
                    case TaskType.TrainLine_Export_GeoJSON_Merged:
                        self.task_add(i, self.task_export_train_lines_geojson, self.merged, train_line_output_path_merged)
                    case TaskType.TrainLine_Export_GeoJSON_Unmerged:
                        self.task_add(i, self.task_export_train_lines_geojson, self.unmerged, train_line_output_path_unmerged)
        self.tracker.stop()

    async def task_load_geojson_train_lines(self, input_path: pathlib.Path):
        df: geopandas.GeoDataFrame = geopandas.read_file(input_path, engine="pyogrio", on_invalid="ignore")
        df = df.to_crs(epsg=4326).explode(ignore_index=True)
        df = df[df.geometry.notnull() & ~df.geometry.is_empty & df.geometry.is_valid]
        df["geometry"] = shapely.set_precision(df.geometry, grid_size=PRECISION)
        df = df[df.geometry.apply(lambda geom: not (geom.geom_type == "LineString" and len(geom.coords) <= 1))]
        wkb = df.geometry.to_wkb()
        df = df.loc[~wkb.duplicated()].copy()
        for i in df.itertuples(index=False):
            if bool(i.retain):
                item = TrainLineGeometryx03(EPSG_Type.EPSG_4326, i.geometry.coords)
                item.simplify_geometry(SIMPLIFICATION_METRE)
                item.identifier = str(i.id)
                item.start_code = str(i.start)
                item.end_code = str(i.end)
                item.merge_ids = {j for j in str(i.merge).split(",") if j and j != item.identifier}
                item.merged_with.add(item.identifier)
                self.train_line_geometries.append(item)

    async def task_train_lines_merge(self) -> str:
        for i in self.train_line_geometries:
            if bool(i.start_code and i.end_code):
                if i.start_code == i.end_code or i.merge_ids:
                    print(f"Item '{i.identifier}' has common origin and destination.")
                else:
                    self.merged.append(i)
            else:
                self.unmerged.append(i)

        segments: dict[str, TrainLineGeometryx03] = {i.identifier: i for i in self.unmerged}

        for i in self.unmerged:
            for j in i.merge_ids:
                segment: TrainLineGeometryx03 | None = segments.get(j)
                if segment is not None:
                    segment.merge_ids.add(i.identifier)

        is_skipping: set[str] = set()
        while True:
            valid_items = [i for i in segments.values() if i.is_merging and i.identifier not in is_skipping]
            valid_items.sort(key=lambda x: len(x.merge_ids), reverse=True)
            if not valid_items:
                break

            reference: TrainLineGeometryx03 = valid_items[0]
            if not self.task_train_lines_merge_item(segments, reference):
                is_skipping.add(reference.identifier)

        self.unmerged = list(segments.values())

    def task_train_lines_merge_item(self, segments: dict[str, TrainLineGeometryx03], reference: TrainLineGeometryx03) -> bool:
        candidates: list[TrainLineGeometryx03] = []
        for i in list(reference.merge_ids):
            item: TrainLineGeometryx03 | None = segments.get(i)
            if item is None:
                continue
            self.merge(reference, item, x03_MAXIMUM_DISPLACEMENT_METRE, x03_MAXIMUM_ANGLE_DEGREE)
            candidates.append(item)

        if not candidates:
            return False

        if reference.identifier in segments:
            del segments[reference.identifier]

        for i in candidates:
            if i.is_matched:
                self.merged.append(i)
                del segments[i.identifier]

        for i in candidates:
            if not i.is_matched:
                self.task_train_lines_merge_item(segments, i)

        return True

    def merge(self, reference: TrainLineGeometryx03, candidate: TrainLineGeometryx03, maximum_displacement_metre: float, maximum_angle_degree: float):
        distances: list[TrainLineMergedGeometry] = [
            TrainLineMergedGeometry(TrainLineMergedType.ES, reference, candidate, maximum_displacement_metre, maximum_angle_degree),
            TrainLineMergedGeometry(TrainLineMergedType.EE, reference, candidate, maximum_displacement_metre, maximum_angle_degree),
            TrainLineMergedGeometry(TrainLineMergedType.SS, reference, candidate, maximum_displacement_metre, maximum_angle_degree),
            TrainLineMergedGeometry(TrainLineMergedType.SE, reference, candidate, maximum_displacement_metre, maximum_angle_degree),
        ]
        distances = [i for i in distances]

        distances.sort(key=lambda x: x.distance)
        nearest: TrainLineMergedGeometry = distances[0]

        coordinates: list[Coordinate] = nearest.EPSG_4326_coordinates
        start_code: str = nearest.start_code
        end_code: str = nearest.end_code

        candidate.reset(EPSG_Type.EPSG_4326, coordinates)
        candidate.start_code = start_code
        candidate.end_code = end_code

        reference.merge_ids.remove(candidate.identifier)
        candidate.merge_ids.remove(reference.identifier)

        reference.merged_with.add(candidate.identifier)
        candidate.merged_with.add(reference.identifier)

        candidate.merged_with = candidate.merged_with.union(reference.merged_with)
        reference = reference.merged_with.union(candidate.merged_with)

        return self

    async def task_export_train_lines_geojson(self, items: list[TrainLineGeometryx03], output_path: pathlib.Path):
        output_path.parent.mkdir(parents=True, exist_ok=True)
        for i in items:
            i.simplify_geometry(SIMPLIFICATION_METRE)
        data = [{"geometry": i.EPSG_4326, "start": i.start_code, "end": i.end_code, "rotate": False, "merged": ",".join(i.merged_with)} for i in items]
        df = geopandas.GeoDataFrame(data, crs="EPSG:4326")
        df.to_file(output_path, driver="GeoJSON")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("train_Line_input_path", type=pathlib.Path, help="Path to the Train Line Input GeoJSON file")
    parser.add_argument("train_Line_output_path_merged", type=pathlib.Path, help="Path to the Merged Train Line Output GeoJSON file")
    parser.add_argument("train_Line_output_path_unmerged", type=pathlib.Path, help="Path to the Unmerged Train Line Output GeoJSON file")
    args: argparse.Namespace = parser.parse_args()

    routine = MainRoutine()
    try:
        asyncio.run(routine.run(args.train_Line_input_path, args.train_Line_output_path_merged, args.train_Line_output_path_unmerged))
    except KeyboardInterrupt:
        pass
