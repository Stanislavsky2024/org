"""Автотесты графа смежности 82 регионов РФ и BFS-расстояний."""

from app.game.graph import KALININGRAD_ID, load_region_graph


def test_exactly_82_unique_regions():
    graph = load_region_graph()
    assert len(graph) == 82
    assert len(set(graph.region_ids)) == 82
    for merged_city in ("RU-MOW", "RU-SPE", "RU-SEV"):
        assert merged_city not in graph


def test_graph_symmetry_no_self_loops_and_connectivity():
    graph = load_region_graph()
    errors = graph.validate()
    assert errors == [], f"Ошибки целостности графа: {errors}"

    for rid in graph.region_ids:
        neighbors = graph.neighbors(rid)
        assert rid not in neighbors
        for nb in neighbors:
            assert rid in graph.neighbors(nb), f"Нет обратного ребра {nb} -> {rid}"


def test_kaliningrad_is_isolated():
    graph = load_region_graph()
    assert KALININGRAD_ID in graph
    assert graph.neighbors(KALININGRAD_ID) == frozenset()
    for rid in graph.region_ids:
        assert KALININGRAD_ID not in graph.neighbors(rid)
    assert graph.distance("RU-MOS", KALININGRAD_ID) is None


def test_all_81_non_kaliningrad_regions_connected():
    graph = load_region_graph()
    non_kgd = [rid for rid in graph.region_ids if rid != KALININGRAD_ID]
    assert len(non_kgd) == 81
    for rid in non_kgd:
        dist = graph.distance("RU-MOS", rid)
        assert dist is not None and dist >= 0, f"Регион {rid} недостижим из RU-MOS"


def test_special_adjacency_rules():
    graph = load_region_graph()

    # Сахалинская область граничит с Хабаровским и Камчатским краями
    assert graph.neighbors("RU-SAK") == frozenset({"RU-KHA", "RU-KAM"})
    assert graph.are_neighbors("RU-KHA", "RU-SAK")
    assert graph.are_neighbors("RU-KAM", "RU-SAK")

    # Крымский мост (2018): Республика Крым <-> Краснодарский край
    assert graph.are_neighbors("RU-CR", "RU-KDA")
    assert graph.are_neighbors("RU-KDA", "RU-CR")


def test_bfs_starting_distance_and_blocking():
    graph = load_region_graph()

    # От Московской области (RU-MOS):
    # dist 0: RU-MOS
    # dist 1: соседи RU-MOS (RU-TVE, RU-YAR, RU-VLA, RU-RYA, RU-TUL, RU-KLU, RU-SMO)
    # dist 2: например, RU-NGR, RU-ORL, RU-NIZ, RU-IVA
    # dist 3: например, RU-LEN, RU-KRS, RU-KIR
    assert graph.distance("RU-MOS", "RU-MOS") == 0
    assert graph.distance("RU-MOS", "RU-TVE") == 1
    assert graph.distance("RU-MOS", "RU-NGR") == 2
    assert graph.distance("RU-MOS", "RU-LEN") == 3

    blocked = graph.blocked_start_regions(["RU-MOS"], min_distance=2)
    assert KALININGRAD_ID in blocked
    assert "RU-MOS" in blocked
    assert "RU-TVE" in blocked
    assert "RU-NGR" not in blocked
    assert "RU-LEN" not in blocked

    assert not graph.is_valid_start_region(KALININGRAD_ID, [])
    assert not graph.is_valid_start_region("RU-TVE", ["RU-MOS"])
    assert graph.is_valid_start_region("RU-NGR", ["RU-MOS"])
    assert graph.is_valid_start_region("RU-LEN", ["RU-MOS"])


def test_attackable_regions_excludes_owned_and_kaliningrad():
    graph = load_region_graph()
    targets = graph.attackable_regions(["RU-MOS"])
    assert "RU-MOS" not in targets
    assert KALININGRAD_ID not in targets
    assert {"RU-TVE", "RU-YAR", "RU-VLA", "RU-RYA", "RU-TUL", "RU-KLU", "RU-SMO"} == targets
