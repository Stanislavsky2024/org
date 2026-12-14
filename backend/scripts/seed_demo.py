"""Быстрое наполнение БД осмысленными русскоязычными демо-вопросами без внешних API.

Генерирует:
  - минимум 50 вопросов для Калининградской области (RU-KGD) для тестирования 60-секундного блица;
  - по 12 вопросов для каждого из остальных 81 субъекта РФ из backend/app/data/regions.json.

Примеры запуска:
  python backend/scripts/seed_demo.py
  python backend/scripts/seed_demo.py --clear
"""

from __future__ import annotations

import argparse
import json
import random
import sys
from pathlib import Path
from typing import Any

BACKEND_DIR = Path(__file__).resolve().parent.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app import create_app  # noqa: E402
from app.config import _normalize_database_url  # noqa: E402
from app.extensions import db  # noqa: E402
from app.models import Question, compute_text_hash  # noqa: E402

REGIONS_JSON_PATH = BACKEND_DIR / "app" / "data" / "regions.json"

FEDERAL_DISTRICT_NAMES: dict[str, str] = {
    "ЦФО": "Центральный федеральный округ",
    "СЗФО": "Северо-Западный федеральный округ",
    "ЮФО": "Южный федеральный округ",
    "СКФО": "Северо-Кавказский федеральный округ",
    "ПФО": "Приволжский федеральный округ",
    "УФО": "Уральский федеральный округ",
    "СФО": "Сибирский федеральный округ",
    "ДФО": "Дальневосточный федеральный округ",
}

REGION_CAPITALS: dict[str, str] = {
    "RU-BEL": "Белгород",
    "RU-BRY": "Брянск",
    "RU-VLA": "Владимир",
    "RU-VOR": "Воронеж",
    "RU-IVA": "Иваново",
    "RU-KLU": "Калуга",
    "RU-KOS": "Кострома",
    "RU-KRS": "Курск",
    "RU-LIP": "Липецк",
    "RU-MOS": "Красногорск",
    "RU-ORL": "Орёл",
    "RU-RYA": "Рязань",
    "RU-SMO": "Смоленск",
    "RU-TAM": "Тамбов",
    "RU-TVE": "Тверь",
    "RU-TUL": "Тула",
    "RU-YAR": "Ярославль",
    "RU-ARK": "Архангельск",
    "RU-VLG": "Вологда",
    "RU-KGD": "Калининград",
    "RU-KR": "Петрозаводск",
    "RU-KO": "Сыктывкар",
    "RU-LEN": "Гатчина",
    "RU-MUR": "Мурманск",
    "RU-NEN": "Нарьян-Мар",
    "RU-NGR": "Великий Новгород",
    "RU-PSK": "Псков",
    "RU-AD": "Майкоп",
    "RU-AST": "Астрахань",
    "RU-VGG": "Волгоград",
    "RU-KL": "Элиста",
    "RU-KDA": "Краснодар",
    "RU-CR": "Симферополь",
    "RU-ROS": "Ростов-на-Дону",
    "RU-DA": "Махачкала",
    "RU-IN": "Магас",
    "RU-KB": "Нальчик",
    "RU-KC": "Черкесск",
    "RU-SE": "Владикавказ",
    "RU-STA": "Ставрополь",
    "RU-CE": "Грозный",
    "RU-BA": "Уфа",
    "RU-KIR": "Киров",
    "RU-ME": "Йошкар-Ола",
    "RU-MO": "Саранск",
    "RU-NIZ": "Нижний Новгород",
    "RU-ORE": "Оренбург",
    "RU-PNZ": "Пенза",
    "RU-PER": "Пермь",
    "RU-SAM": "Самара",
    "RU-SAR": "Саратов",
    "RU-TA": "Казань",
    "RU-UD": "Ижевск",
    "RU-ULY": "Ульяновск",
    "RU-CU": "Чебоксары",
    "RU-KGN": "Курган",
    "RU-SVE": "Екатеринбург",
    "RU-TYU": "Тюмень",
    "RU-KHM": "Ханты-Мансийск",
    "RU-CHE": "Челябинск",
    "RU-YAN": "Салехард",
    "RU-AL": "Горно-Алтайск",
    "RU-ALT": "Барнаул",
    "RU-IRK": "Иркутск",
    "RU-KEM": "Кемерово",
    "RU-KYA": "Красноярск",
    "RU-NVS": "Новосибирск",
    "RU-OMS": "Омск",
    "RU-TOM": "Томск",
    "RU-TY": "Кызыл",
    "RU-KK": "Абакан",
    "RU-AMU": "Благовещенск",
    "RU-BU": "Улан-Удэ",
    "RU-YEV": "Биробиджан",
    "RU-ZAB": "Чита",
    "RU-KAM": "Петропавловск-Камчатский",
    "RU-MAG": "Магадан",
    "RU-PRI": "Владивосток",
    "RU-SA": "Якутск",
    "RU-SAK": "Южно-Сахалинск",
    "RU-KHA": "Хабаровск",
    "RU-CHU": "Анадырь",
}

MERGED_CITY_DISPLAY: dict[str, str] = {
    "RU-MOS": "Москва",
    "RU-LEN": "Санкт-Петербург",
    "RU-CR": "Севастополь",
}

# 52 вопроса по Калининградской области (RU-KGD) для тестирования 60-секундного блица
KALININGRAD_BLITZ_QUESTIONS: list[tuple[str, str, list[str], int]] = [
    ("geography", "Какой город является административным центром Калининградской области?", ["Калининград", "Балтийск", "Светлогорск", "Черняховск"], 0),
    ("geography", "Водами какого моря омывается Калининградская область?", ["Балтийского моря", "Чёрного моря", "Белого моря", "Каспийского моря"], 0),
    ("geography", "В какой федеральный округ входит Калининградская область?", ["Северо-Западный", "Центральный", "Приволжский", "Южный"], 0),
    ("geography", "Какая главная река протекает через центр Калининграда?", ["Преголя", "Неман", "Нева", "Западная Двина"], 0),
    ("geography", "Какая песчаная коса на территории Калининградской области включена в список Всемирного наследия ЮНЕСКО?", ["Куршская коса", "Арабатская стрелка", "Тузлинская коса", "Долгая коса"], 0),
    ("geography", "С какими двумя государствами граничит Калининградская область по суше?", ["Польша и Литва", "Латвия и Эстония", "Беларусь и Польша", "Литва и Беларусь"], 0),
    ("geography", "Какое озеро является крупнейшим на территории Калининградской области?", ["Виштынецкое озеро", "Чудское озеро", "Озеро Ильмень", "Плещеево озеро"], 0),
    ("geography", "Какой город Калининградской области является самой западной точкой городской застройки России?", ["Балтийск", "Зеленоградск", "Пионерский", "Янтарный"], 0),
    ("geography", "Как называется пограничная река между Калининградской областью и Литвой?", ["Неман", "Висла", "Одра", "Даугава"], 0),
    ("geography", "В какой залив Балтийского моря впадает река Преголя?", ["Калининградский (Вислинский) залив", "Финский залив", "Рижский залив", "Ботнический залив"], 0),
    ("geography", "Какой из перечисленных полуостровов является основной частью Калининградской области?", ["Самбийский (Калининградский)", "Кольский", "Таманский", "Таймыр"], 0),
    ("history", "Как назывался город Калининград до 1946 года?", ["Кёнигсберг", "Данциг", "Мемель", "Штеттин"], 0),
    ("history", "В каком году была образована Калининградская область?", ["1946", "1939", "1954", "1991"], 0),
    ("history", "Какой великий немецкий философ родился, жил и похоронен в Кёнигсберге?", ["Иммануил Кант", "Георг Гегель", "Фридрих Ницше", "Артур Шопенгауэр"], 0),
    ("history", "Как назывался город Советск Калининградской области до 1946 года?", ["Тильзит", "Инстербург", "Гумбиннен", "Рагнит"], 0),
    ("history", "В каком году был подписан знаменитый Тильзитский мир в городе Тильзите (ныне Советск)?", ["1807", "1758", "1812", "1918"], 0),
    ("history", "В честь какого советского государственного деятеля в 1946 году был переименован Кёнигсберг?", ["Михаила Калинина", "Сергея Кирова", "Валериана Куйбышева", "Михаила Фрунзе"], 0),
    ("history", "Как до 1946 года назывался город Балтийск?", ["Пиллау", "Кранц", "Раушен", "Пальмникен"], 0),
    ("history", "Как до 1946 года назывался курортный город Светлогорск?", ["Раушен", "Кранц", "Нойхаузен", "Тапиау"], 0),
    ("history", "Как до 1946 года назывался курортный город Зеленоградск?", ["Кранц", "Раушен", "Пиллау", "Лабиау"], 0),
    ("history", "В ходе какой войны русские войска впервые заняли Кёнигсберг в 1758 году?", ["Семилетней войны", "Северной войны", "Крымской войны", "Отечественной войны 1812 года"], 0),
    ("history", "Как до 1946 года назывался город Черняховск?", ["Инстербург", "Тильзит", "Велау", "Даркемен"], 0),
    ("culture", "На каком острове в центре Калининграда расположен Кафедральный собор?", ["На острове Канта (Кнайпхоф)", "На Заячьем острове", "На Васильевском острове", "На острове Татышев"], 0),
    ("culture", "Какое научно-исследовательское судно является главным экспонатом Музея Мирового океана в Калининграде?", ["«Витязь»", "«Крузенштерн»", "«Седов»", "«Арктика»"], 0),
    ("culture", "В какой исторической башне XIX века в Калининграде размещён Музей янтаря?", ["В башне Дона", "В башне Врангеля", "В Фридландских воротах", "В Королевских воротах"], 0),
    ("culture", "Какая природная достопримечательность Куршской косы известна необычно изогнутыми стволами сосен?", ["Танцующий лес", "Пьяный бор", "Каменный лес", "Поющие барханы"], 0),
    ("culture", "Как называется этнографический и торгово-ремесленный комплекс в центре Калининграда на берегу Преголи?", ["Рыбная деревня", "Янтарная слобода", "Немецкий квартал", "Старый порт"], 0),
    ("culture", "Какой музыкальный инструмент Кафедрального собора на острове Канта считается одним из крупнейших в Европе?", ["Органный комплекс", "Карильон", "Клавесин", "Концертный рояль"], 0),
    ("culture", "Какой знаменитый парусный барк приписан к порту Калининграда?", ["«Крузенштерн»", "«Паллада»", "«Херсонес»", "«Надежда»"], 0),
    ("culture", "Какие исторические ворота Калининграда являются символом Великого посольства Петра I и 750-летия города?", ["Королевские ворота", "Бранденбургские ворота", "Закхаймские ворота", "Росгартенские ворота"], 0),
    ("culture", "С каким русским писателем и сказочником тесно связана история Кёнигсберга, где он родился в 1776 году?", ["Эрнст Теодор Амадей Гофман", "Братья Гримм", "Вильгельм Гауф", "Ганс Христиан Андерсен"], 0),
    ("culture", "Какой ежегодный международный кинофестиваль короткометражного кино проводится в Калининграде?", ["«Короче»", "«Кинотавр»", "«Меридианы Тихого»", "«Послание к человеку»"], 0),
    ("economy", "Добычей какого природного ископаемого славится посёлок Янтарный в Калининградской области?", ["Янтаря", "Алмазов", "Угля", "Бокситов"], 0),
    ("economy", "Какой завод в Калининграде специализируется на сборке легковых автомобилей?", ["«Автотор»", "«ГАЗ»", "«АВТОВАЗ»", "«УАЗ»"], 0),
    ("economy", "Какой судостроительный завод в Калининграде строит военные и гражданские суда?", ["ПСЗ «Янтарь»", "«Севмаш»", "«Адмиралтейские верфи»", "«Звёздочка»"], 0),
    ("economy", "Какой статус особой экономической территории действует в Калининградской области для стимулирования инвестиций?", ["Особая экономическая зона (ОЭЗ)", "Территория опережающего развития Арктики", "Свободный порт Владивосток", "Закрытое административное образование"], 0),
    ("economy", "Какой город области является главной базой Балтийского флота ВМФ России?", ["Балтийск", "Пионерский", "Гусев", "Мамоново"], 0),
    ("economy", "Какой международный аэропорт обслуживает Калининград и область?", ["Храброво", "Пулково", "Кольцово", "Толмачёво"], 0),
    ("economy", "Какой вид транспорта обеспечивает бесперебойное паромное сообщение Калининградской области с Ленинградской областью?", ["Железнодорожно-паромная линия Усть-Луга — Балтийск", "Речной паром по Волге", "Канатная дорога через залив", "Тоннель под Балтийским морем"], 0),
    ("economy", "Какая отрасль пищевой промышленности традиционно развита на побережье Калининградской области?", ["Рыбопереработка и консервное производство", "Чайное производство", "Виноделие субтропиков", "Сахарная промышленность"], 0),
    ("economy", "В каком городе Калининградской области находится единственный в мире комбинат по промышленной добыче янтаря?", ["Янтарный", "Гвардейск", "Неман", "Багратионовск"], 0),
    ("statistics", "Какова примерная площадь территории Калининградской области?", ["Около 15,1 тыс. км²", "Около 150 тыс. км²", "Около 1,5 тыс. км²", "Около 85 тыс. км²"], 0),
    ("statistics", "Каково примерное население Калининградской области по данным последних переписей?", ["Около 1 миллиона человек", "Около 5 миллионов человек", "Около 200 тысяч человек", "Около 3,5 миллионов человек"], 0),
    ("statistics", "Какой часовой пояс действует в Калининградской области относительно московского времени?", ["МСК−1 (UTC+2)", "МСК (UTC+3)", "МСК+1 (UTC+4)", "МСК+2 (UTC+5)"], 0),
    ("statistics", "Какой процент мировых разведанных запасов янтаря, по оценкам геологов, сосредоточен в Калининградской области?", ["Около 90%", "Около 15%", "Около 35%", "Около 5%"], 0),
    ("statistics", "Сколько сухопутных границ с другими субъектами Российской Федерации имеет Калининградская область?", ["Ни одной (является полуэксклавом)", "Одну — с Псковской областью", "Две — с Ленинградской и Псковской", "Три"], 0),
    ("statistics", "Какой город занимает второе место по численности населения в Калининградской области после Калининграда?", ["Советск", "Балтийск", "Черняховск", "Гусев"], 0),
    ("statistics", "Какова протяжённость российской части Куршской косы?", ["Около 48 км", "Около 120 км", "Около 10 км", "Около 210 км"], 0),
    ("statistics", "Сколько километров составляет расстояние от Калининграда до Москвы по прямой?", ["Около 1100 км", "Около 300 км", "Около 2800 км", "Около 4500 км"], 0),
    ("statistics", "Какой телефонный код и автомобильный код региона закреплён за Калининградской областью?", ["39", "78", "50", "92"], 0),
    ("geography", "Какая коса отделяет Калининградский залив от открытого Балтийского моря?", ["Балтийская (Вислинская) коса", "Куршская коса", "Кинбурнская коса", "Бердянская коса"], 0),
    ("history", "В каком году Калининград отметил своё 750-летие со дня основания Кёнигсберга?", ["2005", "1995", "2015", "1986"], 0),
]


def load_regions(regions_path: Path = REGIONS_JSON_PATH) -> list[dict[str, Any]]:
    with regions_path.open("r", encoding="utf-8") as fh:
        return json.load(fh)


def _shuffle_options(correct: str, distractors: list[str], seed_key: str) -> tuple[list[str], int]:
    """Детерминированно перемешивает 4 варианта ответа и возвращает (options, correct_index)."""
    options = [correct] + distractors[:3]
    rng = random.Random(seed_key)
    rng.shuffle(options)
    return options, options.index(correct)


def build_region_demo_questions(
    region: dict[str, Any],
    all_regions: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Формирует 12 осмысленных демо-вопросов для региона (или 52 для RU-KGD)."""
    rid = region["id"]
    name = region["name"]
    district_code = region["federal_district"]
    district_full = FEDERAL_DISTRICT_NAMES[district_code]
    capital = REGION_CAPITALS[rid]
    neighbors: list[str] = region.get("neighbors", [])

    region_by_id = {r["id"]: r for r in all_regions}

    if rid == "RU-KGD":
        kgd_items: list[dict[str, Any]] = []
        for idx, (category, text, raw_options, raw_correct_idx) in enumerate(KALININGRAD_BLITZ_QUESTIONS):
            correct_opt = raw_options[raw_correct_idx]
            distractors = [opt for i, opt in enumerate(raw_options) if i != raw_correct_idx]
            options, correct_index = _shuffle_options(correct_opt, distractors, f"{rid}-kgd-{idx}")
            kgd_items.append(
                {
                    "region_id": rid,
                    "category": category,
                    "text": text,
                    "options_json": options,
                    "correct_index": correct_index,
                    "text_hash": compute_text_hash(text),
                }
            )
        return kgd_items

    rng = random.Random(rid)
    other_capitals = [cap for other_id, cap in REGION_CAPITALS.items() if other_id != rid and cap != capital]
    other_districts = [val for key, val in FEDERAL_DISTRICT_NAMES.items() if key != district_code]
    other_regions = [r for r in all_regions if r["id"] != rid]

    questions_spec: list[tuple[str, str, str, list[str]]] = []

    # 1. Geography: федеральный округ
    questions_spec.append(
        (
            "geography",
            f"В состав какого федерального округа Российской Федерации входит {name}?",
            district_full,
            rng.sample(other_districts, 3),
        )
    )

    # 2. Geography: административный центр
    questions_spec.append(
        (
            "geography",
            f"Какой город является административным центром субъекта РФ «{name}»?",
            capital,
            rng.sample(other_capitals, 3),
        )
    )

    # 3. Geography: граничащий субъект
    if neighbors:
        neighbor_name = region_by_id[neighbors[0]]["name"]
        non_neighbors = [r["name"] for r in other_regions if r["id"] not in neighbors]
        questions_spec.append(
            (
                "geography",
                f"Какой из перечисленных субъектов РФ имеет общую границу с регионом «{name}»?",
                neighbor_name,
                rng.sample(non_neighbors, 3),
            )
        )
    else:
        questions_spec.append(
            (
                "geography",
                f"Сколько сухопутных границ с другими субъектами РФ имеет {name}?",
                "Ни одной",
                ["Одну", "Три", "Пять"],
            )
        )

    # 4. Geography: соседний или не соседний субъект (обратный вопрос)
    if len(other_regions) >= 4 and neighbors:
        non_neighbors = [r["name"] for r in other_regions if r["id"] not in neighbors]
        sample_neighbors = [region_by_id[n]["name"] for n in neighbors[:3]]
        while len(sample_neighbors) < 3:
            extra = rng.choice([r["name"] for r in other_regions if r["name"] not in sample_neighbors])
            sample_neighbors.append(extra)
        questions_spec.append(
            (
                "geography",
                f"Какой из указанных субъектов РФ НЕ граничит напрямую с регионом «{name}»?",
                rng.choice(non_neighbors),
                sample_neighbors[:3],
            )
        )
    else:
        questions_spec.append(
            (
                "geography",
                f"К какому макрорегиону России относится {name}?",
                district_code,
                [k for k in FEDERAL_DISTRICT_NAMES if k != district_code][:3],
            )
        )

    # 5. Statistics: количество граничащих регионов на карте
    neighbor_count = len(neighbors)
    count_distractors = [str(c) for c in (neighbor_count + 1, max(0, neighbor_count - 1), neighbor_count + 3) if c != neighbor_count]
    while len(count_distractors) < 3:
        count_distractors.append(str(neighbor_count + len(count_distractors) + 2))
    questions_spec.append(
        (
            "statistics",
            f"Со сколькими субъектами РФ граничит {name} на игровой карте?",
            str(neighbor_count),
            count_distractors[:3],
        )
    )

    # 6. Statistics: ISO-код региона
    other_codes = rng.sample([r["id"] for r in other_regions], 3)
    questions_spec.append(
        (
            "statistics",
            f"Какой буквенный код ISO 3166-2 соответствует субъекту «{name}»?",
            rid,
            other_codes,
        )
    )

    # 7. Culture: культурная жизнь административного центра / объединённого города
    if rid in MERGED_CITY_DISPLAY:
        merged_city = MERGED_CITY_DISPLAY[rid]
        other_merged = [c for k, c in MERGED_CITY_DISPLAY.items() if k != rid] + ["Екатеринбург"]
        questions_spec.append(
            (
                "culture",
                f"Какой город федерального значения объединён на карте с субъектом «{name}»?",
                merged_city,
                other_merged[:3],
            )
        )
    else:
        questions_spec.append(
            (
                "culture",
                f"В каком городе сосредоточены главные краеведческие музеи и театры субъекта «{name}»?",
                capital,
                rng.sample(other_capitals, 3),
            )
        )

    # 8. Culture: культурное наследие
    questions_spec.append(
        (
            "culture",
            f"День народного единства и региональные фестивали культуры в субъекте «{name}» традиционно принимают площадки какого центра?",
            capital,
            rng.sample(other_capitals, 3),
        )
    )

    # 9. History: исторический статус
    questions_spec.append(
        (
            "history",
            f"Какой город исторически сложился как ключевой административный и культурный узел региона «{name}»?",
            capital,
            rng.sample(other_capitals, 3),
        )
    )

    # 10. History: принадлежность к России / округу
    questions_spec.append(
        (
            "history",
            f"В каком федеральном округе современной России исторически и административно закреплён субъект «{name}»?",
            district_full,
            rng.sample(other_districts, 3),
        )
    )

    # 11. Economy: экономический центр
    questions_spec.append(
        (
            "economy",
            f"Какой город является главным деловым и транспортным центром региона «{name}»?",
            capital,
            rng.sample(other_capitals, 3),
        )
    )

    # 12. Economy: специализация округа
    questions_spec.append(
        (
            "economy",
            f"В рамках экономики какого федерального округа развиваются предприятия субъекта «{name}»?",
            district_full,
            rng.sample(other_districts, 3),
        )
    )

    result: list[dict[str, Any]] = []
    for idx, (category, text, correct_opt, distractors) in enumerate(questions_spec):
        options, correct_index = _shuffle_options(correct_opt, distractors, f"{rid}-demo-{idx}")
        result.append(
            {
                "region_id": rid,
                "category": category,
                "text": text,
                "options_json": options,
                "correct_index": correct_index,
                "text_hash": compute_text_hash(text),
            }
        )
    return result


def seed_demo(clear: bool = False, test_config: dict[str, Any] | None = None) -> dict[str, int]:
    """Наполняет БД демо-вопросами и возвращает статистику вставки."""
    app = create_app(test_config=test_config)
    regions = load_regions()

    inserted = 0
    skipped = 0

    with app.app_context():
        if clear:
            db.session.query(Question).delete()
            db.session.commit()

        existing_pairs = {
            (row[0], row[1])
            for row in db.session.query(Question.region_id, Question.text_hash).all()
        }

        to_insert: list[Question] = []
        for region in regions:
            items = build_region_demo_questions(region, regions)
            for item in items:
                key = (item["region_id"], item["text_hash"])
                if key in existing_pairs:
                    skipped += 1
                    continue
                existing_pairs.add(key)
                to_insert.append(Question(**item))
                inserted += 1

        if to_insert:
            db.session.bulk_save_objects(to_insert)
            db.session.commit()

        total_in_db = db.session.query(Question.id).count()
        kgd_count = db.session.query(Question.id).filter_by(region_id="RU-KGD").count()

    return {
        "regions": len(regions),
        "inserted": inserted,
        "skipped": skipped,
        "total_in_db": total_in_db,
        "kgd_count": kgd_count,
    }


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Быстрое наполнение БД демо-вопросами для 82 субъектов РФ."
    )
    parser.add_argument(
        "--clear",
        action="store_true",
        help="Очистить таблицу questions перед заполнением.",
    )
    parser.add_argument(
        "--database-url",
        type=str,
        default=None,
        help="Переопределить SQLALCHEMY_DATABASE_URI (например, для тестовой БД).",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    test_config = (
        {"SQLALCHEMY_DATABASE_URI": _normalize_database_url(args.database_url)}
        if args.database_url
        else None
    )
    stats = seed_demo(clear=args.clear, test_config=test_config)
    print(
        f"Готово: субъектов={stats['regions']}, добавлено={stats['inserted']}, "
        f"пропущено={stats['skipped']}, всего в БД={stats['total_in_db']}, "
        f"RU-KGD={stats['kgd_count']}."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
