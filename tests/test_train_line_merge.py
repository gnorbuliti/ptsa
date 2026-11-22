from ptsa.geospatial.geometry.enumeration import EPSG_Type
from ptsa.modules.sg.x03 import MainRoutine, TrainLineGeometryx03, TrainLineMergedGeometry, TrainLineMergedType


def test_merge_does_not_duplicate_endpoint_code() -> None:
    segment_1 = TrainLineGeometryx03(
        EPSG_Type.EPSG_4326,
        [(103.86080406, 1.27245251), (103.86078566, 1.27244616)],
    )
    segment_1.identifier = "1396_1"
    segment_1.merge_ids = {"1396_2", "1396_3"}

    segment_2 = TrainLineGeometryx03(
        EPSG_Type.EPSG_4326,
        [(103.86080406, 1.27245251), (103.86234954, 1.27338672)],
    )
    segment_2.identifier = "1396_2"
    segment_2.end_code = "TE21"
    segment_2.merge_ids = {"1396_1"}

    segment_3 = TrainLineGeometryx03(
        EPSG_Type.EPSG_4326,
        [(103.85805435, 1.27295993), (103.86078566, 1.27244616)],
    )
    segment_3.identifier = "1396_3"
    segment_3.merge_ids = {"1396_1"}

    routine = MainRoutine()
    routine.merge(segment_2, segment_1, 4.0, 5.0)
    routine.merge(segment_1, segment_3, 4.0, 5.0)

    assert segment_3.start_code == "TE21"
    assert segment_3.end_code == ""
    assert segment_3.start_code != segment_3.end_code


def test_merge_refreshes_endpoints_between_joins() -> None:
    segment_1038 = TrainLineGeometryx03(
        EPSG_Type.EPSG_4326,
        [(103.989402, 1.35707149), (103.9903262, 1.3566763)],
    )
    segment_1038.identifier = "1038_0"
    segment_1038.start_code = "CG2"
    segment_1038.merge_ids = {"1381_1"}

    segment_1381_1 = TrainLineGeometryx03(
        EPSG_Type.EPSG_4326,
        [(103.99040475, 1.35664289), (103.99032627, 1.35667646)],
    )
    segment_1381_1.identifier = "1381_1"
    segment_1381_1.merge_ids = {"1038_0", "1381_0"}

    segment_1381_0 = TrainLineGeometryx03(
        EPSG_Type.EPSG_4326,
        [(103.99269376, 1.32601246), (103.99040471, 1.35664278)],
    )
    segment_1381_0.identifier = "1381_0"
    segment_1381_0.start_code = "TE32"
    segment_1381_0.merge_ids = {"1381_1"}

    routine = MainRoutine()
    routine.merge(segment_1038, segment_1381_1, 4.0, 5.0)
    routine.merge(segment_1381_1, segment_1381_0, 4.0, 5.0)

    assert segment_1381_0.start_code == "CG2"
    assert segment_1381_0.end_code == "TE32"
    assert segment_1381_0.is_matched


def test_merge_coordinates_falls_back_when_bearing_search_runs_out_of_points() -> None:
    reference = TrainLineGeometryx03(EPSG_Type.EPSG_4326, [(0.0, 0.0), (1.0, 0.0)])
    candidate = TrainLineGeometryx03(EPSG_Type.EPSG_4326, [(2.0, 0.0), (1.0, 0.0)])
    merged = TrainLineMergedGeometry(TrainLineMergedType.ES, reference, candidate, 4.0, 0.0)

    assert merged.EPSG_4326_coordinates == [(0.0, 0.0), (1.0, 0.0), (2.0, 0.0), (1.0, 0.0)]


def test_merge_keeps_aligned_segments_for_bezier_connection() -> None:
    reference = TrainLineGeometryx03(EPSG_Type.EPSG_4326, [(0.0, 0.0), (0.001, 0.0)])
    candidate = TrainLineGeometryx03(EPSG_Type.EPSG_4326, [(0.0011, 0.0), (0.0021, 0.0)])
    merged = TrainLineMergedGeometry(TrainLineMergedType.ES, reference, candidate, 4.0, 5.0)

    coordinates = merged.EPSG_4326_coordinates

    assert coordinates[0] == (0.0, 0.0)
    assert coordinates[-1] == (0.0021, 0.0)
    assert len(coordinates) > 4


def test_merge_ignores_nearly_degenerate_segment_endpoints() -> None:
    reference = TrainLineGeometryx03(EPSG_Type.EPSG_4326, [(0.0, 0.0), (1.0, 0.0)])
    candidate = TrainLineGeometryx03(EPSG_Type.EPSG_4326, [(1.0, 0.0), (1.0 + 1e-9, 0.0)])
    merged = TrainLineMergedGeometry(TrainLineMergedType.ES, reference, candidate, 4.0, 0.0)

    coordinates = merged.EPSG_4326_coordinates
    assert coordinates[0] == (0.0, 0.0)
    assert coordinates[-1] == (1.0 + 1e-9, 0.0)


def test_merge_fallback_preserves_full_reference_when_near_endpoint_is_not_aligned() -> None:
    reference = TrainLineGeometryx03(
        EPSG_Type.EPSG_4326,
        [(0.0, 0.0), (0.001, 0.0), (0.002, 0.0)],
    )
    candidate = TrainLineGeometryx03(
        EPSG_Type.EPSG_4326,
        [(0.0021, 0.001), (0.0031, 0.002)],
    )
    merged = TrainLineMergedGeometry(TrainLineMergedType.ES, reference, candidate, 4.0, 5.0)

    coordinates = merged.EPSG_4326_coordinates

    assert coordinates[:3] == [(0.0, 0.0), (0.001, 0.0), (0.002, 0.0)]
    assert coordinates[-1] == (0.0031, 0.002)
