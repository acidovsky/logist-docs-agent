"""Текстовые признаки типов документов.

Используются двумя способами:
* OCR выбирает проход распознавания, в котором признаков больше всего;
* классификатор определяет тип по тексту, даже если это не первая страница
  документа и в тексте нет названия «Паспорт»/«СТС»/«ВУ» целиком.
"""

import re

# (регулярное выражение, вес). Вес 9+ — устойчивый признак типа.
TYPE_SIGNALS: dict[str, list[tuple[str, int]]] = {
    "ТТН": [
        (r"товарно[-\s]?транспортная\s+накладная", 12),
        (r"\bттн\b", 6),
        (r"накладная\s*№", 3),
        (r"отправитель|получатель|наименование\s+груза", 2),
    ],
    "CMR": [
        (r"\bcmr\b", 12),
        (r"международная\s+товарная\s+накладная", 8),
    ],
    "Счёт": [
        (r"сч[её]т[-\s]?фактура", 9),
        (r"(?<!расчетный )(?<!расчётный )сч[её]т\s*(?:№|на\s+оплату)", 8),
        (r"к\s+оплате", 3),
    ],
    "Акт": [
        (r"акт\s*(?:при[её]ма[-\s]?передачи|выполненных\s+работ|обследования)", 10),
        (r"акт\s*№", 4),
    ],
    "СТС": [
        (r"свидетельство\s+о\s+регистрации", 12),
        (r"immatriculation|certificat\s+d\S*immatriculation", 10),
        (r"собственник|владелец", 6),
        (r"особые\s+отметки", 5),
        (r"\bvin\b|вин\s*[:№]", 4),
        (r"гос(?:ударственный)?\.?\s*номер", 3),
        (r"паспорт\s+транспортного\s+средства", 12),
        # Электронный ПТС — тоже документ транспорта, а не выписка ЕГРН.
        (r"электронн\S*\s+паспорт\s+транспортного\s+средства", 14),
        (r"\bэптс\b", 10),
    ],
    "Паспорт": [
        (r"место\s+жительства|прописк[а-я]*", 9),
        (r"зарегистрирован", 5),
        (r"паспорт\s*(?:гражданина|рф|российской\s+федерации)", 6),
        (r"\bуфмс\b|\bмвд\b|уф\s*м[со]", 5),
        # Машинночитаемая зона паспорта устоявше читается даже при плохом скане.
        (r"\b[a-z]{3,}<{2}[a-z]+<", 8),
        (r"личн\S*\s*код|личн\S*\s*подпис", 4),
        (r"личная\s+подпись", 4),
        (r"гражданин(?:ка)?\s+р(?:оссийской|ф)", 4),
    ],
    "ДОПОГ": [
        (r"свидетельство\s+допог\s+о\s+подготовке\s+водителей", 22),
        (r"допог", 12),
        (r"adr\W{0,20}driver\s+training\s+certificate", 20),
        (r"driver\s+training\s+certificate", 16),
        (r"свидетельство\s+о\s+подготовке\s+водителей", 14),
        (r"действительно\s+для\s+класса|(?:класса|class)\s*\(ов\)|№\s*оон", 5),
    ],
    "ВУ": [
        (r"водительское\s+удостоверение", 12),
        # Tesseract часто даёт «удостовере», «удосговер» вместо полного слова.
        (r"удостовер\S*|удосговер\S*|удосговерен\S*", 7),
        (r"driving\s+licen[cs]e|driver'?s?\s+licen[cs]e", 10),
        (r"\bгибдд\b|\bgibdd\b", 4),
        (r"открыт[а-я]*\s+категори", 5),
        (r"категория\s*[a-dа-г]\b", 4),
        (r"стаж\s+водител", 4),
    ],
}

# Имя файла часто содержит тип даже там, где OCR пустой или испорчен.
# Вес 12+ считается устойчивой подсказкой; более специфичные формулировки
# (ПТС, трудовой договор) перебивают общие («паспорт», «договор»).
FILENAME_SIGNALS: dict[str, list[tuple[str, int]]] = {
    "Коммерческое предложение": [
        (r"коммерческ\S*\s+предложен", 18),
        (r"\bкп\b", 16),
    ],
    "ДОПОГ": [
        (r"adr\s+driver\s+training", 20),
        (r"свидетельство\s+допог", 20),
        (r"\bдопог\b", 19),
    ],
    "Договор": [
        (r"трудовой\s+договор", 18),
        (r"труд\s*дог", 16),
        (r"дополнительн\S*\s+соглашен", 15),
        (r"\bдопог\b", 14),
        (r"\bтд\b", 14),
        (r"\bда\b", 14),
        (r"\bдоговор\b", 13),
    ],
    "Выписка ЕГРН": [
        (r"\bегрн\b", 18),
        (r"\bогрип\b|\bогрнип\b", 18),
        (r"\bвыписк\S*\b", 12),
    ],
    "Уведомление": [
        (r"\bуведомлен\S*\b", 18),
    ],
    "Реквизиты": [
        (r"карт\S*\s+партнер", 16),
        (r"реквизит", 16),
        (r"\bр\s*счет\S*\b|\bр\s*счета\b", 14),
        (r"индивидуальн\S*\s+предпринимател", 14),
        (r"карточк\S*\s+предприяти", 14),
        (r"карточк\S*\s+ип\b", 14),
    ],
    "Анкета": [
        (r"данные\s+на\s+водител", 17),
        (r"водител\S*\s+карточк", 15),
        (r"\bанкет\S*\b", 14),
    ],
    "СТС": [
        (r"паспорт\s+транспортного\s+средства", 20),
        (r"электронн\S*\s+паспорт\s+транспортного", 20),
        (r"\bэптс\b", 20),
        (r"свидетельство\s+о\s+регистрации", 18),
        (r"\bптс\b", 18),
        (r"\bстс\b|\bsts\b", 16),
    ],
    "ВУ": [
        (r"водительское\s+удостоверение", 20),
        (r"вод\s*удостоверен", 19),
        (r"вод\s*уд", 16),
        (r"\bву\b|\bв\s*у\b|\bvu\b", 14),
        (r"\bправа\b", 14),
        (r"driving\s+licen[cs]e|driver'?s?\s+licen[cs]e", 14),
        (r"\bводител\S*\b", 9),
    ],
    "Паспорт": [
        (r"паспорт\s+гражданин\S*|\bпаспорт\s+рф\b", 16),
        (r"\bпрописк\S*\b", 14),
        (r"\bпаспорт\b|\bpassport\b", 12),
    ],
}


def _normalize(text: str) -> str:
    """Привести OCR-текст к одному регистру и убрать переносы внутри фраз."""
    return re.sub(r"\s+", " ", text.casefold().replace("\xa0", " ")).strip()


def type_scores(text: str, allowed: list[str] | None = None) -> dict[str, int]:
    """Вернуть веса признаков каждого типа, которые есть в тексте."""
    normalized = _normalize(text)
    scores: dict[str, int] = {}
    for doc_type, signals in TYPE_SIGNALS.items():
        if allowed and doc_type not in allowed:
            continue
        score = sum(
            weight for pattern, weight in signals
            if re.search(pattern, normalized)
        )
        if score:
            scores[doc_type] = score
    return scores


def detect_type(text: str, allowed: list[str] | None = None) -> tuple[str | None, int]:
    """Вернуть самый вероятный тип и суммарный вес его признаков."""
    scores = type_scores(text, allowed)
    if not scores:
        return None, 0
    best = max(scores, key=lambda key: scores[key])
    return best, scores[best]


def signal_score(text: str) -> int:
    """Общий вес признаков — используется при выборе лучшего прохода OCR."""
    return sum(type_scores(text).values())


# Признаки, которые допустимы в начале длинного документа. В теле договора
# слова «прописка», «зарегистрирован», «МВД» встречаются между делом и не
# должны менять тип документа.
TITLE_SIGNALS: dict[str, list[str]] = {
    # Сначала названия «деловых» документов: в их теле слова «паспорт» или
    # «зарегистрирован» встречаются между делом и не должны менять тип.
    "Коммерческое предложение": [
        r"коммерческ\S*\s+предложен",
        r"\bкп\b",
    ],
    "Договор": [
        r"трудовой\s+договор",
        r"труд\s*дог",
        r"дополнительн\S*\s+соглашен",
        r"\bдопог\b",
        r"\bдоговор\b",
        r"\bтд\b",
    ],
    "Выписка ЕГРН": [
        r"\bлист\s+егрн\b",
        r"\bегрн\b",
        r"\bогрип\b|\bогрнип\b",
        r"\bвыписк\S*\b",
    ],
    "Уведомление": [r"\bуведомлен\S*\b"],
    "Реквизиты": [
        r"реквизит",
        r"карточк\S*\s+предприяти",
        r"индивидуальн\S*\s+предпринимател",
        r"\bр\s*счет\S*\b",
    ],
    "Анкета": [
        r"данные\s+на\s+водител",
        r"\bанкет\S*\b",
    ],
    "ТТН": [r"товарно[-\s]?транспортная\s+накладная", r"\bттн\b"],
    "CMR": [r"\bcmr\b"],
    "Счёт": [
        r"сч[её]т[-\s]?фактура",
        r"(?<!расчетный )(?<!расчётный )сч[её]т\s*(?:№|на\s+оплату)",
    ],
    "Акт": [r"акт\s*(?:при[её]ма[-\s]?передачи|выполненных\s+работ|обследования)"],
    "СТС": [
        r"свидетельство\s+о\s+регистрации",
        r"паспорт\s+транспортного\s+средства",
        r"электронн\S*\s+паспорт\s+транспортного",
        r"\bэптс\b",
        r"^стс\b",
    ],
    "Паспорт": [
        r"^паспорт\b",
        r"паспорт\s+гражданина",
        r"паспорт\s+рф\b",
        r"паспорт\s+российской\s+федерации",
    ],
    "ДОПОГ": [
        r"свидетельство\s+допог",
        r"\bдопог\b",
        r"adr\W{0,20}driver\s+training\s+certificate",
        r"driver\s+training\s+certificate",
    ],
    "ВУ": [
        r"водительское\s+удостоверение",
        r"driving\s+licen[cs]e",
        r"^ву\b|^в\.у\.?\b",
    ],
}


def detect_title(text: str, allowed: list[str] | None = None) -> str | None:
    """Определить тип по началу документа (для длинных текстов)."""
    head = _normalize(text[:700])
    for doc_type, patterns in TITLE_SIGNALS.items():
        if allowed and doc_type not in allowed:
            continue
        if any(re.search(pattern, head) for pattern in patterns):
            return doc_type
    return None


def detect_from_filename(
    filename: str,
    allowed: list[str] | None = None,
) -> tuple[str | None, int, str]:
    """Найти тип по имени файла. Возвращает тип, вес и сработавший признак."""
    name = filename.rsplit(".", 1)[0] if "." in filename else filename
    normalized = re.sub(r"[^0-9a-zа-яё]+", " ", name.casefold()).strip()
    # «Паспорт1» и «тд2» — это те же типы, что «Паспорт 1» и «тд 2».
    normalized = re.sub(
        r"(?<=[a-zа-яё])(?=\d)|(?<=\d)(?=[a-zа-яё])", " ", normalized
    )
    matches: list[tuple[int, str, str]] = []
    for doc_type, signals in FILENAME_SIGNALS.items():
        if allowed and doc_type not in allowed:
            continue
        for pattern, weight in signals:
            if re.search(pattern, normalized):
                matches.append((weight, doc_type, pattern))
    if not matches:
        return None, 0, ""
    weight, doc_type, pattern = max(matches, key=lambda item: item[0])
    return doc_type, weight, pattern


def detect_from_context(
    tab_key: str | None,
    neighbor_types: list[str] | None = None,
    allowed: list[str] | None = None,
) -> tuple[str | None, int, str]:
    """Слабый вывод по разделу и соседним документам той же сделки.

    Используется только когда нет ни текста, ни подсказки в имени файла.
    Уверенность намеренно низкая: это догадка, а не распознанный признак.
    """
    neighbors = set(neighbor_types or [])
    detected: str | None = None
    weight = 0
    reason = ""

    if tab_key == "vehicles":
        if "СТС" in neighbors or "Паспорт" in neighbors:
            detected, weight, reason = "СТС", 6, "соседние документы транспорта"
        else:
            detected, weight, reason = "СТС", 4, "раздел «Транспорт»"
    elif tab_key == "drivers":
        if {"Паспорт", "СТС", "ВУ"} <= neighbors:
            detected, weight, reason = "ВУ", 5, "серия паспорт → СТС → ВУ"
        elif "ВУ" in neighbors:
            detected, weight, reason = "ВУ", 5, "продолжение ВУ в разделе водителей"
        elif "Паспорт" in neighbors and "СТС" in neighbors:
            detected, weight, reason = "Паспорт", 4, "серия документов водителя"

    if detected and allowed and detected not in allowed:
        return None, 0, ""
    return detected, weight, reason
