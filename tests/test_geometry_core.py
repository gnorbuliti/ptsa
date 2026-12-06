from ptsa.geospatial.geometry.enumeration import EPSG_Type
from ptsa.geospatial.geometry.point import GeometryPoint


def test_geometry_projection_is_cached_and_reset_invalidates_it() -> None:
    point = GeometryPoint(EPSG_Type.EPSG_4326, 1.0, 2.0)
    original = point.EPSG_4326

    projected = point.EPSG_3857
    assert point.EPSG_3857 is projected
    assert point.EPSG_4326 is original

    point.reset(EPSG_Type.EPSG_4326, (3.0, 4.0))

    assert point.EPSG_4326 is not original
    assert point.EPSG_3857 is not projected
    assert point.EPSG_4326.equals_exact(point.item, 0.0)
