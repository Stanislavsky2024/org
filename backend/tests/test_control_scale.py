"""Юнит-тесты чистого детерминированного КА шкалы контроля (control_scale.py)."""

import pytest

from app.game.control_scale import (
    ScaleState,
    apply_scale_step,
    build_scale_cells,
    is_scale_damaged,
)


def test_solo_capture_neutral_region_and_mistakes():
    L = 3
    state = ScaleState(owner_team_id=None, scale_team_id=None, scale_value=0)

    # Ошибка на нуле оставляет 0
    tr = apply_scale_step(state, L, acting_team_id=1, is_correct=False, opponent_team_id=None)
    assert tr.current == ScaleState(None, None, 0)
    assert not tr.captured

    # +1 -> +2 -> ошибка (-1 -> 1) -> +2 -> +3 (захват!)
    tr = apply_scale_step(tr.current, L, acting_team_id=1, is_correct=True)
    assert tr.current == ScaleState(None, 1, 1)
    assert not tr.captured

    tr = apply_scale_step(tr.current, L, acting_team_id=1, is_correct=True)
    assert tr.current == ScaleState(None, 1, 2)
    assert build_scale_cells(tr.current.scale_team_id, tr.current.scale_value, L) == [1, 1, None]

    tr = apply_scale_step(tr.current, L, acting_team_id=1, is_correct=False)
    assert tr.current == ScaleState(None, 1, 1)

    tr = apply_scale_step(tr.current, L, acting_team_id=1, is_correct=True)
    assert tr.current == ScaleState(None, 1, 2)

    tr = apply_scale_step(tr.current, L, acting_team_id=1, is_correct=True)
    assert tr.current == ScaleState(1, 1, 3)
    assert tr.captured is True
    assert tr.captured_by_team_id == 1
    assert tr.previous_owner_team_id is None
    assert build_scale_cells(tr.current.scale_team_id, tr.current.scale_value, L) == [1, 1, 1]


def test_solo_capture_neutral_with_foreign_residual():
    L = 3
    # На нейтральном регионе остался остаток команды 2 (2 ячейки)
    state = ScaleState(owner_team_id=None, scale_team_id=2, scale_value=2)

    # Ошибка команды 1 в одиночном режиме НЕ увеличивает чужую шкалу команды 2
    tr = apply_scale_step(state, L, acting_team_id=1, is_correct=False, opponent_team_id=None)
    assert tr.current == ScaleState(None, 2, 2)

    # Верные ответы команды 1 сначала списывают чужой остаток до 0, затем растят свою шкалу
    tr = apply_scale_step(tr.current, L, acting_team_id=1, is_correct=True)
    assert tr.current == ScaleState(None, 2, 1)
    tr = apply_scale_step(tr.current, L, acting_team_id=1, is_correct=True)
    assert tr.current == ScaleState(None, None, 0)
    tr = apply_scale_step(tr.current, L, acting_team_id=1, is_correct=True)
    assert tr.current == ScaleState(None, 1, 1)
    tr = apply_scale_step(tr.current, L, acting_team_id=1, is_correct=True)
    assert tr.current == ScaleState(None, 1, 2)
    tr = apply_scale_step(tr.current, L, acting_team_id=1, is_correct=True)
    assert tr.current == ScaleState(1, 1, 3)
    assert tr.captured is True


def test_solo_owner_restoration_of_damaged_scale():
    L = 3
    # Повреждённая шкала владельца Z=1: 1/3
    state = ScaleState(owner_team_id=1, scale_team_id=1, scale_value=1)
    assert is_scale_damaged(state, L) is True

    # Ошибка владельца в одиночку уменьшает до 0, владелец сохраняется
    tr = apply_scale_step(state, L, acting_team_id=1, is_correct=False, opponent_team_id=None)
    assert tr.current == ScaleState(1, None, 0)
    assert not tr.captured
    assert not tr.restored_full

    # Восстановление 0 -> 1 -> 2 -> 3
    tr = apply_scale_step(tr.current, L, acting_team_id=1, is_correct=True)
    assert tr.current == ScaleState(1, 1, 1)
    tr = apply_scale_step(tr.current, L, acting_team_id=1, is_correct=True)
    assert tr.current == ScaleState(1, 1, 2)
    assert not tr.restored_full
    tr = apply_scale_step(tr.current, L, acting_team_id=1, is_correct=True)
    assert tr.current == ScaleState(1, 1, 3)
    assert tr.captured is False
    assert tr.restored_full is True
    assert is_scale_damaged(tr.current, L) is False


def test_solo_owner_restoration_from_residual_attacker_scale():
    L = 3
    # Владелец Z=1 восстанавливает регион с остатком ушедшего захватчика K=2
    state = ScaleState(owner_team_id=1, scale_team_id=2, scale_value=2)
    assert is_scale_damaged(state, L) is True

    # Ошибка Z в одиночку НЕ усиливает ушедшего K=2
    tr = apply_scale_step(state, L, acting_team_id=1, is_correct=False, opponent_team_id=None)
    assert tr.current == ScaleState(1, 2, 2)

    # Верные ответы Z списывают K=2 (2->1->0) и растят Z (1->2->3)
    for expected in [
        ScaleState(1, 2, 1),
        ScaleState(1, None, 0),
        ScaleState(1, 1, 1),
        ScaleState(1, 1, 2),
        ScaleState(1, 1, 3),
    ]:
        tr = apply_scale_step(tr.current, L, acting_team_id=1, is_correct=True)
        assert tr.current == expected
    assert tr.restored_full is True
    assert tr.captured is False


def test_duel_on_owned_region_and_mistakes_favor_opponent():
    L = 3
    # Занятый регион owner=1 (3/3), атакует команда 2 (соперник = 1 даже при 0 защитниках)
    state = ScaleState(owner_team_id=1, scale_team_id=1, scale_value=3)

    # 3 верных ответа атакующего 2 сбивают шкалу владельца до 0 (владелец всё ещё 1!)
    tr = apply_scale_step(state, L, acting_team_id=2, is_correct=True, opponent_team_id=1)
    assert tr.current == ScaleState(1, 1, 2)
    tr = apply_scale_step(tr.current, L, acting_team_id=2, is_correct=True, opponent_team_id=1)
    assert tr.current == ScaleState(1, 1, 1)

    # Ошибка атакующего 2 идёт в пользу владельца 1!
    tr = apply_scale_step(tr.current, L, acting_team_id=2, is_correct=False, opponent_team_id=1)
    assert tr.current == ScaleState(1, 1, 2)

    # Защитник 1 ошибается в дуэли с 2 — шаг в пользу 2!
    tr = apply_scale_step(tr.current, L, acting_team_id=1, is_correct=False, opponent_team_id=2)
    assert tr.current == ScaleState(1, 1, 1)

    # Атакующий 2 дожимает 1->0->2(1)->2(2) и защитник 1 ошибается -> 2(3) захват!
    tr = apply_scale_step(tr.current, L, acting_team_id=2, is_correct=True, opponent_team_id=1)
    assert tr.current == ScaleState(1, None, 0)
    assert tr.current.owner_team_id == 1

    tr = apply_scale_step(tr.current, L, acting_team_id=2, is_correct=True, opponent_team_id=1)
    assert tr.current == ScaleState(1, 2, 1)
    tr = apply_scale_step(tr.current, L, acting_team_id=2, is_correct=True, opponent_team_id=1)
    assert tr.current == ScaleState(1, 2, 2)

    tr = apply_scale_step(tr.current, L, acting_team_id=1, is_correct=False, opponent_team_id=2)
    assert tr.current == ScaleState(2, 2, 3)
    assert tr.captured is True
    assert tr.captured_by_team_id == 2
    assert tr.previous_owner_team_id == 1


def test_third_team_attacks_owned_region_with_residual_scale():
    L = 3
    # Владелец Z=1, после ухода захватчика K=2 осталась промежуточная шкала (1, 2, 2)
    # Атакует третья команда B=3 (соперник = владелец Z=1)
    state = ScaleState(owner_team_id=1, scale_team_id=2, scale_value=2)

    # Верный ответ B=3 сначала списывает остаток K=2: 2 -> 1 -> 0
    tr = apply_scale_step(state, L, acting_team_id=3, is_correct=True, opponent_team_id=1)
    assert tr.current == ScaleState(1, 2, 1)
    tr = apply_scale_step(tr.current, L, acting_team_id=3, is_correct=True, opponent_team_id=1)
    assert tr.current == ScaleState(1, None, 0)

    # Затем B=3 растит свою шкалу до L=3 и перехватывает владение у Z=1
    tr = apply_scale_step(tr.current, L, acting_team_id=3, is_correct=True, opponent_team_id=1)
    assert tr.current == ScaleState(1, 3, 1)
    tr = apply_scale_step(tr.current, L, acting_team_id=3, is_correct=True, opponent_team_id=1)
    assert tr.current == ScaleState(1, 3, 2)
    tr = apply_scale_step(tr.current, L, acting_team_id=3, is_correct=True, opponent_team_id=1)
    assert tr.current == ScaleState(3, 3, 3)
    assert tr.captured is True
    assert tr.captured_by_team_id == 3
    assert tr.previous_owner_team_id == 1


def test_duel_two_teams_on_neutral_region_and_scale_length_1():
    # Дуэль на нейтральном регионе при L=1
    state = ScaleState(owner_team_id=None, scale_team_id=None, scale_value=0)
    # Ошибка команды 1 в дуэли с командой 2 сразу отдаёт регион команде 2 (L=1)
    tr = apply_scale_step(state, 1, acting_team_id=1, is_correct=False, opponent_team_id=2)
    assert tr.current == ScaleState(2, 2, 1)
    assert tr.captured is True
    assert tr.captured_by_team_id == 2


def test_validation_guards():
    state = ScaleState(None, None, 0)
    with pytest.raises(ValueError):
        apply_scale_step(state, 0, acting_team_id=1, is_correct=True)
    with pytest.raises(ValueError):
        apply_scale_step(state, 3, acting_team_id=1, is_correct=True, opponent_team_id=1)
    with pytest.raises(ValueError):
        build_scale_cells(1, 1, 0)
