"""Загрузка справочника 82 регионов РФ и расчёт BFS-дистанций по графу смежности."""

from __future__ import annotations

import json
from collections import deque
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Iterable

KALININGRAD_ID = "RU-KGD"
DEFAULT_REGIONS_PATH = Path(__file__).resolve().parent.parent / "data" / "regions.json"


@dataclass(frozen=True)
class RegionInfo:
    id: str
    name: str
    federal_district: str
    neighbors: tuple[str, ...]

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "name": self.name,
            "federal_district": self.federal_district,
            "neighbors": list(self.neighbors),
        }


class RegionGraph:
    """Граф смежности 82 регионов РФ с предвычисленными BFS-дистанциями."""

    def __init__(self, regions: list[RegionInfo]) -> None:
        self._regions_list: tuple[RegionInfo, ...] = tuple(regions)
        self._by_id: dict[str, RegionInfo] = {r.id: r for r in regions}
        self._adjacency: dict[str, frozenset[str]] = {
            r.id: frozenset(r.neighbors) for r in regions
        }
        self._distances: dict[str, dict[str, int]] = {
            r.id: self._compute_bfs_from(r.id) for r in regions
        }

    def _compute_bfs_from(self, start_id: str) -> dict[str, int]:
        dist: dict[str, int] = {start_id: 0}
        queue: deque[str] = deque([start_id])
        while queue:
            current = queue.popleft()
            next_dist = dist[current] + 1
            for neighbor in self._adjacency[current]:
                if neighbor not in dist:
                    dist[neighbor] = next_dist
                    queue.append(neighbor)
        return dist

    @property
    def regions(self) -> tuple[RegionInfo, ...]:
        return self._regions_list

    @property
    def region_ids(self) -> tuple[str, ...]:
        return tuple(self._by_id.keys())

    def __len__(self) -> int:
        return len(self._by_id)

    def __contains__(self, region_id: str) -> bool:
        return region_id in self._by_id

    def get(self, region_id: str) -> RegionInfo:
        if region_id not in self._by_id:
            raise KeyError(f"Неизвестный субъект РФ: {region_id}")
        return self._by_id[region_id]

    def neighbors(self, region_id: str) -> frozenset[str]:
        if region_id not in self._adjacency:
            raise KeyError(f"Неизвестный субъект РФ: {region_id}")
        return self._adjacency[region_id]

    def are_neighbors(self, region_a: str, region_b: str) -> bool:
        return region_a in self._adjacency and region_b in self._adjacency[region_a]

    def distance(self, region_a: str, region_b: str) -> int | None:
        """Кратчайшее расстояние по графу (BFS). Возвращает None, если пути нет (например, Калининград)."""
        if region_a not in self._distances or region_b not in self._by_id:
            raise KeyError(f"Неизвестный субъект РФ: {region_a} или {region_b}")
        return self._distances[region_a].get(region_b)

    def regions_within_distance(self, origin_id: str, max_distance: int) -> set[str]:
        """Возвращает все регионы на расстоянии <= max_distance от origin_id (включая origin_id)."""
        if origin_id not in self._distances:
            raise KeyError(f"Неизвестный субъект РФ: {origin_id}")
        return {
            rid for rid, d in self._distances[origin_id].items() if d <= max_distance
        }

    def blocked_start_regions(
        self, locked_region_ids: Iterable[str], min_distance: int = 3
    ) -> set[str]:
        """Регионы, недоступные для стартового выбора: Калининград + все на расстоянии < min_distance."""
        blocked: set[str] = {KALININGRAD_ID}
        max_blocked_dist = max(0, min_distance - 1)
        for locked_id in locked_region_ids:
            blocked.update(self.regions_within_distance(locked_id, max_blocked_dist))
        return blocked

    def valid_start_regions(
        self, locked_region_ids: Iterable[str], min_distance: int = 3
    ) -> list[str]:
        """Список ID субъектов, доступных для стартового выбора (BFS >= min_distance и не Калининград)."""
        blocked = self.blocked_start_regions(locked_region_ids, min_distance=min_distance)
        return [r.id for r in self._regions_list if r.id not in blocked]

    def is_valid_start_region(
        self, region_id: str, locked_region_ids: Iterable[str], min_distance: int = 3
    ) -> bool:
        if region_id not in self._by_id or region_id == KALININGRAD_ID:
            return False
        for locked_id in locked_region_ids:
            dist = self.distance(locked_id, region_id)
            if dist is not None and dist < min_distance:
                return False
        return True

    def attackable_regions(self, owned_region_ids: Iterable[str]) -> set[str]:
        """Соседние незахваченные субъекты, доступные для атаки (кроме Калининграда)."""
        owned = set(owned_region_ids)
        targets: set[str] = set()
        for rid in owned:
            for nb in self.neighbors(rid):
                if nb not in owned and nb != KALININGRAD_ID:
                    targets.add(nb)
        return targets

    def validate(self) -> list[str]:
        """Проверка целостности графа: 82 региона, симметричность, отсутствие петель, связность (кроме КГД)."""
        errors: list[str] = []
        if len(self._by_id) != 82:
            errors.append(f"Ожидалось 82 региона, найдено {len(self._by_id)}")

        if KALININGRAD_ID not in self._by_id:
            errors.append(f"Отсутствует {KALININGRAD_ID}")
        elif self._adjacency[KALININGRAD_ID]:
            errors.append(f"{KALININGRAD_ID} должен иметь пустой список соседей")

        for rid, nbs in self._adjacency.items():
            if rid in nbs:
                errors.append(f"Петля (сам себе сосед): {rid}")
            for nb in nbs:
                if nb not in self._by_id:
                    errors.append(f"Несуществующий сосед {nb} у {rid}")
                elif rid not in self._adjacency[nb]:
                    errors.append(f"Нарушена симметричность: {rid} -> {nb}, но нет {nb} -> {rid}")

        non_kgd = {rid for rid in self._by_id if rid != KALININGRAD_ID}
        if non_kgd:
            start = next(iter(non_kgd))
            reachable = set(self._distances[start].keys())
            missing = non_kgd - reachable
            if missing:
                errors.append(f"Граф несвязен (кроме Калининграда), недостижимы: {sorted(missing)}")

        return errors

    def to_list(self) -> list[dict]:
        return [r.to_dict() for r in self._regions_list]


def load_region_graph(path: Path | str | None = None) -> RegionGraph:
    file_path = Path(path) if path is not None else DEFAULT_REGIONS_PATH
    with file_path.open("r", encoding="utf-8") as fh:
        raw = json.load(fh)
    regions = [
        RegionInfo(
            id=item["id"],
            name=item["name"],
            federal_district=item["federal_district"],
            neighbors=tuple(item["neighbors"]),
        )
        for item in raw
    ]
    return RegionGraph(regions)


@lru_cache(maxsize=1)
def get_region_graph() -> RegionGraph:
    return load_region_graph()
