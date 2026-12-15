"""Асинхронный CLI-генератор вопросов для «Гонка за регионами» через DeepSeek API.

Использует OpenAI-совместимый AsyncOpenAI клиент (DEEPSEEK_API_KEY из .env,
base_url="https://api.deepseek.com"), модели из backend/app/models.py,
фабрику create_app() из backend/app/__init__.py и список 82 субъектов из
backend/app/data/regions.json.

Примеры запуска:
  python backend/scripts/generate_questions.py --region RU-KGD --count 50
  python backend/scripts/generate_questions.py --count 150 --resume --concurrency 5 --batch-size 15
"""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import sys
from pathlib import Path
from typing import Any

from openai import AsyncOpenAI
from sqlalchemy.exc import IntegrityError

BACKEND_DIR = Path(__file__).resolve().parent.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app import create_app  # noqa: E402
from app.extensions import db  # noqa: E402
from app.models import (  # noqa: E402
    VALID_QUESTION_CATEGORIES,
    Question,
    compute_text_hash,
)

REGIONS_JSON_PATH = BACKEND_DIR / "app" / "data" / "regions.json"
GENERATION_CATEGORIES = ("history", "culture", "economy", "geography")
DEFAULT_TEMPERATURE = 0.55

# Особые правила для объединённых городов федерального значения
MERGED_CITY_NOTES: dict[str, str] = {
    "RU-MOS": (
        "Субъект включает как саму Московскую область, так и город федерального значения Москву. "
        "Явно разрешается и приветствуется включать вопросы как по Московской области, так и по Москве."
    ),
    "RU-LEN": (
        "Субъект включает как саму Ленинградскую область, так и город федерального значения Санкт-Петербург. "
        "Явно разрешается и приветствуется включать вопросы как по Ленинградской области, так и по Санкт-Петербургу."
    ),
    "RU-CR": (
        "Субъект включает как саму Республику Крым, так и город федерального значения Севастополь. "
        "Явно разрешается и приветствуется включать вопросы как по Республике Крым, так и по Севастополю."
    ),
}

logger = logging.getLogger("generate_questions")


def load_regions(regions_path: Path = REGIONS_JSON_PATH) -> list[dict[str, Any]]:
    """Загружает список 82 субъектов РФ из regions.json."""
    with regions_path.open("r", encoding="utf-8") as fh:
        data = json.load(fh)
    if not isinstance(data, list):
        raise ValueError(f"Ожидался список субъектов в {regions_path}")
    return data


def build_system_prompt(region: dict[str, Any]) -> str:
    """Формирует системный промпт для генерации вопросов под кругозор студента."""
    region_id = region["id"]
    region_name = region["name"]
    district = region.get("federal_district", "")

    merged_note = MERGED_CITY_NOTES.get(region_id, "")
    merged_block = f"\nОсобое правило для данного субъекта:\n{merged_note}\n" if merged_note else ""

    return (
        "Ты — составитель интеллектуальной викторины о регионах России «Гонка за регионами».\n"
        f"Твоя задача — составлять точные, проверяемые и интересные вопросы на русском языке про субъект РФ: "
        f"{region_name} ({region_id}, округ: {district}).\n"
        f"{merged_block}\n"
        "ЦЕЛЕВОЙ УРОВЕНЬ (ЭРУДИЦИЯ СТУДЕНТА 18–22 ЛЕТ):\n"
        "- Вопросы рассчитаны на быструю викторину (30 секунд на ответ) и кругозор образованного российского студента вуза "
        "(школьная программа + общий культурный, исторический, географический и экономический кругозор).\n"
        "- Вопрос должен быть интересным и заставлять на секунду задуматься, но решаться за счёт общих знаний, логики или ассоциаций — без узкой специализации.\n"
        "- Формулировка: чёткая, живая, 1–2 предложения (до 140–150 символов), без канцелярита.\n\n"
        "ПРИОРИТЕТНЫЕ ТЕМЫ ПО КАТЕГОРИЯМ:\n"
        f"Поле category строго одно из: {', '.join(GENERATION_CATEGORIES)}.\n"
        "- history: ключевые события истории России, связанные с регионом (сражения, торговые пути, освоение территорий, известные исторические личности).\n"
        "- culture: знаменитые писатели, поэты, художники, учёные, места действия известных произведений, архитектурные памятники и узнаваемые промыслы.\n"
        "- economy: известные на всю страну бренды, крупные заводы, главные отрасли и природные ресурсы субъекта (в качественном виде, без точных цифр).\n"
        "- geography: крупные реки, моря, горные системы, известные заповедники, уникальные природные объекты; административные центры — "
        "ТОЛЬКО для субъектов, где название столицы не совпадает с названием региона и требует кругозора "
        "(например, Салехард, Нарьян-Мар, Ханты-Мансийск, Сыктывкар, Майкоп, Магас).\n\n"
        "СТРОГО ЗАПРЕЩЕНО:\n"
        "- Точная статистика (численность населения, площадь в км², проценты, количество районов или муниципалитетов).\n"
        "- Точные годы второстепенных событий, даты основания заводов и годы жизни локальных деятелей.\n"
        "- Примитивные вопросы уровня «Какой город является столицей Московской / Воронежской / Свердловской области?».\n"
        "- Однотипные варианты ответа с разницей в одну цифру или букву (все 4 варианта должны быть содержательными и правдоподобными).\n\n"
        "КАЛИБРОВКА СЛОЖНОСТИ (ПЛОХО / ХОРОШО):\n"
        "- Слишком примитивно (ЗАПРЕЩЕНО): «Какой город является административным центром Свердловской области?»\n"
        "- Слишком сложно (ЗАПРЕЩЕНО): «Сколько муниципальных образований входит в состав Свердловской области?» / "
        "«В каком году был основан Нижнетагильский металлургический завод?»\n"
        "- Эталон — кругозор студента (ДЕЛАТЬ ТАК): "
        "«Какой уральский писатель прославил Свердловскую область сказами о Хозяйке Медной горы и Даниле-мастере?» (ответ: Павел Бажов) / "
        "«Какой крупный завод в Нижнем Тагиле известен на всю страну выпуском железнодорожных вагонов и бронетехники?» (ответ: Уралвагонзавод).\n\n"
        "ТЕХНИЧЕСКИЕ ТРЕБОВАНИЯ:\n"
        "1. Строго 4 содержательных и правдоподобных варианта ответа (options) в виде массива из 4 непустых различных строк.\n"
        "2. Строго 1 верный вариант ответа — индекс correct_index (целое число от 0 до 3).\n"
        "3. Текст вопроса (text) не должен содержать подсказки или самого ответа.\n"
        "4. Все вопросы должны быть уникальными и без фактических ошибок.\n\n"
        "Формат ответа — строго JSON-объект вида:\n"
        '{"questions": [{"category": "culture", "text": "...", "options": ["...", "...", "...", "..."], "correct_index": 0}]}'
    )


def build_user_prompt(
    region: dict[str, Any],
    batch_size: int,
    focus_category: str | None = None,
    avoid_texts: list[str] | None = None,
) -> str:
    """Формирует пользовательский промпт для одного батча генерации."""
    region_name = region["name"]
    region_id = region["id"]

    category_instruction = (
        f"Сделай акцент на категории '{focus_category}', но допускаются и другие из 4 разрешённых категорий ({', '.join(GENERATION_CATEGORIES)})."
        if focus_category
        else f"Распредели вопросы максимально равномерно по 4 категориям: {', '.join(GENERATION_CATEGORIES)}."
    )

    avoid_block = ""
    if avoid_texts:
        sample = avoid_texts[-25:]
        joined = "\n".join(f"- {t}" for t in sample)
        avoid_block = f"\nНе повторяй и не перефразируй уже имеющиеся вопросы:\n{joined}\n"

    return (
        f"Сгенерируй ровно {batch_size} уникальных вопросов о регионе {region_name} ({region_id}) "
        "уровня кругозора современного российского студента (18–22 года) для быстрой викторины (30 секунд на вопрос).\n"
        f"{category_instruction}\n"
        "Помни: 1–2 живых предложения до 150 символов, без сухой статистики, редких дат и очевидных столиц.\n"
        f"{avoid_block}"
        "Верни только валидный JSON-объект с ключом \"questions\"."
    )


def parse_and_validate_questions(
    raw_content: str,
    region_id: str,
    seen_hashes: set[str],
) -> list[dict[str, Any]]:
    """Парсит JSON-ответ модели, валидирует структуру и дедуплицирует по (region_id, text_hash)."""
    cleaned = raw_content.strip()
    if cleaned.startswith("```"):
        lines = cleaned.splitlines()
        if lines and lines[0].startswith("```"):
            lines = lines[1:]
        if lines and lines[-1].strip().startswith("```"):
            lines = lines[:-1]
        cleaned = "\n".join(lines).strip()

    payload = json.loads(cleaned)
    items = payload.get("questions") if isinstance(payload, dict) else payload
    if not isinstance(items, list):
        return []

    valid_items: list[dict[str, Any]] = []
    for item in items:
        if not isinstance(item, dict):
            continue

        category = str(item.get("category", "")).strip().lower()
        if category not in VALID_QUESTION_CATEGORIES:
            continue

        text = " ".join(str(item.get("text", "")).strip().split())
        if len(text) < 10:
            continue

        options_raw = item.get("options")
        if not isinstance(options_raw, list) or len(options_raw) != 4:
            continue
        options = [" ".join(str(opt).strip().split()) for opt in options_raw]
        if any(not opt for opt in options) or len(set(options)) != 4:
            continue

        correct_index = item.get("correct_index")
        if isinstance(correct_index, bool) or not isinstance(correct_index, int) or not (0 <= correct_index <= 3):
            continue

        text_hash = compute_text_hash(text)
        if text_hash in seen_hashes:
            continue

        seen_hashes.add(text_hash)
        valid_items.append(
            {
                "region_id": region_id,
                "category": category,
                "text": text,
                "options_json": options,
                "correct_index": correct_index,
                "text_hash": text_hash,
            }
        )

    return valid_items


async def generate_for_region(
    client: AsyncOpenAI,
    semaphore: asyncio.Semaphore,
    region: dict[str, Any],
    needed_count: int,
    existing_hashes: set[str],
    batch_size: int,
    model: str,
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """Генерирует needed_count уникальных вопросов для одного субъекта РФ."""
    region_id = region["id"]
    seen_hashes = set(existing_hashes)
    collected: list[dict[str, Any]] = []
    avoid_texts: list[str] = []

    system_prompt = build_system_prompt(region)
    max_attempts = max(4, (needed_count // max(1, batch_size)) * 3 + 3)
    attempt = 0

    while len(collected) < needed_count and attempt < max_attempts:
        remaining = needed_count - len(collected)
        current_batch = min(batch_size, remaining)
        focus_category = GENERATION_CATEGORIES[attempt % len(GENERATION_CATEGORIES)]
        user_prompt = build_user_prompt(
            region=region,
            batch_size=current_batch,
            focus_category=focus_category,
            avoid_texts=avoid_texts,
        )
        attempt += 1

        try:
            async with semaphore:
                response = await client.chat.completions.create(
                    model=model,
                    messages=[
                        {"role": "system", "content": system_prompt},
                        {"role": "user", "content": user_prompt},
                    ],
                    response_format={"type": "json_object"},
                    temperature=DEFAULT_TEMPERATURE,
                )
            content = response.choices[0].message.content or ""
            batch_items = parse_and_validate_questions(content, region_id, seen_hashes)
            for q in batch_items:
                if len(collected) >= needed_count:
                    break
                collected.append(q)
                avoid_texts.append(q["text"])
        except Exception as exc:
            logger.warning("[%s] Ошибка батча %d/%d: %s", region_id, attempt, max_attempts, exc)
            await asyncio.sleep(min(2.0 * attempt, 10.0))

    return region, collected


def reset_questions(region_id: str | None = None) -> int:
    """Удаляет вопросы из БД: только для region_id или всю таблицу questions."""
    query = db.session.query(Question)
    if region_id:
        query = query.filter(Question.region_id == region_id)
    deleted = query.delete(synchronize_session=False)
    db.session.commit()
    return int(deleted)


def save_region_questions(region_id: str, items: list[dict[str, Any]]) -> int:
    """Сохраняет сгенерированные вопросы субъекта в БД, игнорируя возможные дубликаты."""
    if not items:
        return 0

    saved = 0
    for item in items:
        db.session.add(Question(**item))
        saved += 1

    try:
        db.session.commit()
        return saved
    except IntegrityError:
        db.session.rollback()
        # Поэлементная вставка при редкой коллизии уникального индекса
        saved = 0
        for item in items:
            exists = (
                db.session.query(Question.id)
                .filter_by(region_id=item["region_id"], text_hash=item["text_hash"])
                .first()
            )
            if exists:
                continue
            db.session.add(Question(**item))
            try:
                db.session.commit()
                saved += 1
            except IntegrityError:
                db.session.rollback()
        return saved


async def run_generation(args: argparse.Namespace) -> int:
    """Основной асинхронный цикл генерации с сохранением в БД после каждого субъекта."""
    app = create_app()
    regions = load_regions()

    if args.region:
        target_id = args.region.strip().upper()
        regions = [r for r in regions if r["id"] == target_id]
        if not regions:
            logger.error("Неизвестный код субъекта: %s", args.region)
            return 1

    api_key = args.api_key or app.config.get("DEEPSEEK_API_KEY", "")
    base_url = args.base_url or app.config.get("DEEPSEEK_BASE_URL", "https://api.deepseek.com")
    model = args.model or app.config.get("DEEPSEEK_MODEL", "deepseek-chat")

    if not api_key:
        logger.error("Не задан DEEPSEEK_API_KEY (проверьте backend/.env или передайте --api-key).")
        return 1

    client = AsyncOpenAI(api_key=api_key, base_url=base_url)
    semaphore = asyncio.Semaphore(max(1, args.concurrency))

    tasks = []
    with app.app_context():
        if args.reset:
            target_rid = regions[0]["id"] if args.region else None
            deleted = reset_questions(target_rid)
            if target_rid:
                logger.info("Очищены старые вопросы для %s (удалено: %d).", target_rid, deleted)
            else:
                logger.info("Очищена вся таблица questions (удалено: %d).", deleted)

        for region in regions:
            rid = region["id"]
            existing_rows = (
                db.session.query(Question.text_hash)
                .filter(Question.region_id == rid)
                .all()
            )
            existing_hashes = {row[0] for row in existing_rows}
            existing_count = len(existing_hashes)

            if args.resume:
                needed = max(0, args.count - existing_count)
                if needed == 0:
                    logger.info("[%s] %s: уже %d/%d вопросов, пропуск (--resume).", rid, region["name"], existing_count, args.count)
                    continue
            else:
                needed = args.count

            tasks.append(
                asyncio.create_task(
                    generate_for_region(
                        client=client,
                        semaphore=semaphore,
                        region=region,
                        needed_count=needed,
                        existing_hashes=existing_hashes,
                        batch_size=args.batch_size,
                        model=model,
                    )
                )
            )

        if not tasks:
            logger.info("Нет субъектов, требующих генерации.")
            await client.close()
            return 0

        total_saved = 0
        total_tasks = len(tasks)
        for idx, coro in enumerate(asyncio.as_completed(tasks), start=1):
            region, items = await coro
            rid = region["id"]
            saved = save_region_questions(rid, items)
            total_saved += saved
            current_total = db.session.query(Question.id).filter_by(region_id=rid).count()
            logger.info(
                "[%d/%d] %s (%s): добавлено %d, всего в БД %d",
                idx,
                total_tasks,
                rid,
                region["name"],
                saved,
                current_total,
            )

    await client.close()
    logger.info("Готово. Всего добавлено вопросов: %d", total_saved)
    return 0


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Асинхронная генерация вопросов по субъектам РФ через DeepSeek API."
    )
    parser.add_argument(
        "--count",
        type=int,
        default=150,
        help="Целевое количество вопросов на субъект (по умолчанию: 150).",
    )
    parser.add_argument(
        "--region",
        type=str,
        default=None,
        help="Код одного субъекта (например, RU-MOS) для точечной генерации.",
    )
    parser.add_argument(
        "--resume",
        action="store_true",
        help="Пропускать субъекты с >= --count вопросов и догенерировать только недостающее.",
    )
    parser.add_argument(
        "--reset",
        action="store_true",
        help="Очистить таблицу questions перед генерацией (либо только вопросы --region, если он указан).",
    )
    parser.add_argument(
        "--concurrency",
        type=int,
        default=5,
        help="Максимум одновременных запросов к API (по умолчанию: 5).",
    )
    parser.add_argument(
        "--batch-size",
        type=int,
        default=15,
        help="Количество вопросов за один запрос к API (по умолчанию: 15).",
    )
    parser.add_argument(
        "--api-key",
        type=str,
        default=None,
        help="Переопределить DEEPSEEK_API_KEY из .env.",
    )
    parser.add_argument(
        "--base-url",
        type=str,
        default=None,
        help="Переопределить base_url (по умолчанию https://api.deepseek.com).",
    )
    parser.add_argument(
        "--model",
        type=str,
        default=None,
        help="Переопределить модель DeepSeek (по умолчанию deepseek-chat).",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(message)s",
        datefmt="%H:%M:%S",
    )
    args = parse_args(argv)
    return asyncio.run(run_generation(args))


if __name__ == "__main__":
    raise SystemExit(main())
