"""Чистый детерминированный конечный автомат шкалы контроля региона длины L."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class ScaleState:
    """Состояние владения и шкалы контроля региона."""

    owner_team_id: int | None
    scale_team_id: int | None
    scale_value: int

    def normalized(self, scale_length: int) -> "ScaleState":
        if scale_length < 1:
            raise ValueError("scale_length должен быть >= 1")
        clamped = max(0, min(scale_length, int(self.scale_value)))
        if clamped == 0 or self.scale_team_id is None:
            return ScaleState(owner_team_id=self.owner_team_id, scale_team_id=None, scale_value=0)
        return ScaleState(
            owner_team_id=self.owner_team_id,
            scale_team_id=self.scale_team_id,
            scale_value=clamped,
        )


@dataclass(frozen=True)
class ScaleTransition:
    """Результат одного шага КА шкалы контроля."""

    previous: ScaleState
    current: ScaleState
    captured: bool
    captured_by_team_id: int | None
    previous_owner_team_id: int | None
    restored_full: bool


def build_scale_cells(
    scale_team_id: int | None,
    scale_value: int,
    scale_length: int,
) -> list[int | None]:
    """Формирует массив ячеек шкалы длины L для сериализации в JSON."""
    if scale_length < 1:
        raise ValueError("scale_length должен быть >= 1")
    clamped = max(0, min(scale_length, int(scale_value)))
    if clamped == 0 or scale_team_id is None:
        return [None] * scale_length
    return [scale_team_id] * clamped + [None] * (scale_length - clamped)


def is_scale_damaged(state: ScaleState, scale_length: int) -> bool:
    """Возвращает True, если регион принадлежит команде, но его шкала не полна (не L/L владельца)."""
    norm = state.normalized(scale_length)
    if norm.owner_team_id is None:
        return False
    return not (norm.scale_team_id == norm.owner_team_id and norm.scale_value == scale_length)


def _step_towards(
    scale_team_id: int | None,
    scale_value: int,
    target_team_id: int,
    scale_length: int,
) -> tuple[int | None, int]:
    """Сдвигает шкалу на 1 шаг в пользу target_team_id.

    Если на шкале накоплен прогресс другой команды (включая остаточную шкалу
    третьей команды K), сначала списывает его на -1 до 0, и только затем растит target_team_id.
    """
    if scale_value == 0 or scale_team_id is None:
        return target_team_id, 1
    if scale_team_id == target_team_id:
        return target_team_id, min(scale_length, scale_value + 1)
    # На шкале чужой прогресс — списываем на 1 к нулю
    next_value = scale_value - 1
    if next_value <= 0:
        return None, 0
    return scale_team_id, next_value


def apply_scale_step(
    state: ScaleState,
    scale_length: int,
    acting_team_id: int,
    is_correct: bool,
    opponent_team_id: int | None = None,
) -> ScaleTransition:
    """Выполняет один детерминированный переход КА шкалы контроля.

    Правила:
    1. Верный ответ (`is_correct=True`):
       Сдвиг на +1 в пользу `acting_team_id` (если на шкале чужой остаток — сначала
       списывает его до 0, затем растит `acting_team_id` до `scale_length`).
    2. Ошибка или таймаут (`is_correct=False`):
       - Если есть соперник (`opponent_team_id is not None`, т.е. дуэль 2 команд или
         атака на занятый регион, где слот №1 закреплён за `owner_team_id`):
         сдвиг на 1 шаг в пользу `opponent_team_id`.
       - Если соперника нет (`opponent_team_id is None`, т.е. одиночный захват
         нейтрального региона или одиночное восстановление владельцем своей
         повреждённой шкалы): уменьшает собственный прогресс `acting_team_id`
         на -1 до 0; чужой остаточный прогресс при этом не увеличивается.
    3. Смена владельца:
       Происходит строго при достижении `new_scale_value == scale_length` новой
       командой (`new_scale_team_id != previous.owner_team_id`).
    """
    if scale_length < 1:
        raise ValueError("scale_length должен быть >= 1")
    if opponent_team_id is not None and opponent_team_id == acting_team_id:
        raise ValueError("opponent_team_id не может совпадать с acting_team_id")

    prev = state.normalized(scale_length)

    if is_correct:
        new_scale_team_id, new_scale_value = _step_towards(
            prev.scale_team_id,
            prev.scale_value,
            acting_team_id,
            scale_length,
        )
    elif opponent_team_id is not None:
        new_scale_team_id, new_scale_value = _step_towards(
            prev.scale_team_id,
            prev.scale_value,
            opponent_team_id,
            scale_length,
        )
    else:
        # Одиночный режим без соперника: ошибка/таймаут списывает только свой прогресс до 0
        if prev.scale_team_id == acting_team_id and prev.scale_value > 0:
            next_val = prev.scale_value - 1
            new_scale_value = next_val
            new_scale_team_id = acting_team_id if next_val > 0 else None
        else:
            new_scale_team_id = prev.scale_team_id
            new_scale_value = prev.scale_value

    new_owner = prev.owner_team_id
    captured = False
    captured_by_team_id: int | None = None
    previous_owner_team_id: int | None = None

    if (
        new_scale_value == scale_length
        and new_scale_team_id is not None
        and new_scale_team_id != prev.owner_team_id
    ):
        previous_owner_team_id = prev.owner_team_id
        new_owner = new_scale_team_id
        captured = True
        captured_by_team_id = new_scale_team_id

    current = ScaleState(
        owner_team_id=new_owner,
        scale_team_id=new_scale_team_id,
        scale_value=new_scale_value,
    )

    restored_full = (
        is_scale_damaged(prev, scale_length)
        and not captured
        and current.owner_team_id is not None
        and current.scale_team_id == current.owner_team_id
        and current.scale_value == scale_length
    )

    return ScaleTransition(
        previous=prev,
        current=current,
        captured=captured,
        captured_by_team_id=captured_by_team_id,
        previous_owner_team_id=previous_owner_team_id,
        restored_full=restored_full,
    )
