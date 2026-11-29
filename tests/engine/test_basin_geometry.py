import pytest

from soakhydro.hydraulics.basin_geometry import StageStorageGeometry, StageStoragePoint


def test_interpolation_volume_completion_and_crest_extension():
    geometry = StageStorageGeometry([
        StageStoragePoint(10, 10),
        StageStoragePoint(11, 20),
        StageStoragePoint(12, 30),
    ], aspect_ratio=2)
    assert geometry.storage(0.5) == pytest.approx(7.5)
    assert geometry.depth(7.5) == pytest.approx(0.5)
    assert geometry.plan_area(0.5) == pytest.approx(15)
    assert geometry.max_storage_m3 == pytest.approx(40)
    assert geometry.storage(3) == pytest.approx(70)
    assert geometry.depth(70) == pytest.approx(3)
    assert geometry.length_m * geometry.width_m == pytest.approx(20)
    assert geometry.effective_floor_m_ahd == pytest.approx(10.25)


def test_representative_area_is_validated():
    points = [StageStoragePoint(10, 10), StageStoragePoint(11, 20)]
    with pytest.raises(ValueError, match="crest area"):
        StageStorageGeometry(points, hantush_area_m2=21)


@pytest.mark.parametrize("points", [
    [StageStoragePoint(10, 10), StageStoragePoint(10, 20)],
    [StageStoragePoint(10, 10), StageStoragePoint(11, 5)],
    [StageStoragePoint(10, 10, 1), StageStoragePoint(11, 20, 2)],
    [StageStoragePoint(10, 10, 0), StageStoragePoint(11, 20, 0)],
    [StageStoragePoint(10, 10), StageStoragePoint(11, 20, wetted_area_m2=10)],
])
def test_invalid_tables_are_rejected(points):
    with pytest.raises(ValueError):
        StageStorageGeometry(points)
