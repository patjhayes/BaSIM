"""Stage-storage geometry independent of the Hantush rectangle."""

from __future__ import annotations

from dataclasses import dataclass
import math
from typing import Optional, Sequence

import numpy as np


@dataclass(frozen=True)
class StageStoragePoint:
    elevation_m_ahd: float
    area_m2: float
    volume_m3: Optional[float] = None
    wetted_area_m2: Optional[float] = None


class StageStorageGeometry:
    """Monotonic stage-storage table with a vertical-wall extension at crest."""

    def __init__(
        self,
        points: Sequence[StageStoragePoint],
        aspect_ratio: float = 1.5,
        effective_floor_m_ahd: Optional[float] = None,
        hantush_area_m2: Optional[float] = None,
    ) -> None:
        if len(points) < 2:
            raise ValueError("A stage-storage table needs at least two rows.")
        if not math.isfinite(aspect_ratio) or aspect_ratio <= 0:
            raise ValueError("Aspect ratio must be finite and positive.")
        elevations = np.asarray([p.elevation_m_ahd for p in points], dtype=float)
        areas = np.asarray([p.area_m2 for p in points], dtype=float)
        wet = np.asarray(
            [p.wetted_area_m2 if p.wetted_area_m2 is not None else p.area_m2 for p in points],
            dtype=float,
        )
        if not (np.all(np.isfinite(elevations)) and np.all(np.isfinite(areas))
                and np.all(np.isfinite(wet))):
            raise ValueError("Elevations and areas must be finite.")
        if np.any(np.diff(elevations) <= 0):
            raise ValueError("Elevations must be strictly increasing.")
        if np.any(areas < 0) or areas[-1] <= 0 or np.any(np.diff(areas) < 0):
            raise ValueError("Plan areas must be nonnegative and nondecreasing, with a positive crest area.")
        if np.any(wet < areas) or np.any(np.diff(wet) < 0):
            raise ValueError("Wetted areas must be nondecreasing and at least the plan area.")

        volumes = []
        for i, point in enumerate(points):
            volume = point.volume_m3
            if volume is None:
                volume = (0.0 if i == 0 else
                          volumes[-1] + (areas[i - 1] + areas[i])
                          * (elevations[i] - elevations[i - 1]) / 2.0)
            if not math.isfinite(volume):
                raise ValueError("Storage volumes must be finite.")
            volumes.append(volume)
        if volumes[0] != 0 or np.any(np.diff(volumes) <= 0):
            raise ValueError("Storage must start at zero and increase strictly.")

        self.elevations = elevations
        self.depths = elevations - elevations[0]
        self.areas = areas
        self.wetted_areas = wet
        self.volumes = np.asarray(volumes)
        self.aspect_ratio = aspect_ratio
        self.invert_m_ahd = float(elevations[0])
        self.max_depth_m = float(self.depths[-1])
        self.max_storage_m3 = float(self.volumes[-1])
        rep_depth = self.max_depth_m * 0.5
        rep_area = self.plan_area(rep_depth)
        if rep_area <= 0:
            raise ValueError("Representative plan area must be positive.")
        if hantush_area_m2 is None:
            hantush_area_m2 = rep_area
        if (not math.isfinite(hantush_area_m2)
                or not 0 < hantush_area_m2 <= areas[-1]):
            raise ValueError("Hantush footprint area must be positive and no greater than the crest area.")
        self.hantush_area_m2 = hantush_area_m2
        self.length_m = math.sqrt(hantush_area_m2 * aspect_ratio)
        self.width_m = math.sqrt(hantush_area_m2 / aspect_ratio)
        if effective_floor_m_ahd is None:
            effective_floor_m_ahd = (
                self.invert_m_ahd + rep_depth - self.storage(rep_depth) / rep_area
            )
        if (not math.isfinite(effective_floor_m_ahd)
                or not self.invert_m_ahd <= effective_floor_m_ahd <= elevations[-1]):
            raise ValueError("Effective floor must lie between the invert and crest.")
        self.effective_floor_m_ahd = effective_floor_m_ahd

    def storage(self, depth_m: float) -> float:
        depth = max(0.0, depth_m)
        if depth > self.max_depth_m:
            return self.max_storage_m3 + (depth - self.max_depth_m) * self.areas[-1]
        return float(np.interp(depth, self.depths, self.volumes))

    def depth(self, storage_m3: float) -> float:
        storage = max(0.0, storage_m3)
        if storage > self.max_storage_m3:
            return self.max_depth_m + (storage - self.max_storage_m3) / self.areas[-1]
        return float(np.interp(storage, self.volumes, self.depths))

    def plan_area(self, depth_m: float) -> float:
        return float(np.interp(max(0.0, depth_m), self.depths, self.areas))

    def wetted_area(self, depth_m: float) -> float:
        return float(np.interp(max(0.0, depth_m), self.depths, self.wetted_areas))
