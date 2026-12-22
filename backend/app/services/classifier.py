"""Классификация типа документа: признаки текста, имя файла, контекст и LLM."""

import json
import logging
import os
import re
from typing import Any

from openai import OpenAI

from ..document_types import TYPE_ALIASES
from .doc_signals import (
    detect_from_context,
    detect_from_filename,
    detect_title,
    detect_type,
)

logger = logging.getLogger(__name__)

DEEPSEEK_BASE_URL = "https://api.deepseek.com"
DEEPSEEK_MODEL = "deepseek-chat"

OTHER_TYPE = "Другое"
IDENTITY_TYPES = {"Паспорт", "СТС", "ВУ"}


def _get_client() -> OpenAI:
    """Создать клиент OpenAI, настроенный на DeepSeek."""
    api_key = os.getenv("DEEPSEEK_API_KEY")
    if not api_key:
        raise RuntimeError("Не задан DEEPSEEK_API_KEY")
    return OpenAI(api_key=api_key, base_url=DEEPSEEK_BASE_URL)


def _build_prompt(
    text: str,
    document_types: list[str],
    filename: str | None = None,
    tab_key: str | None = None,
) -> str:
    """Сформировать промпт для классификатора."""
    types_str = ", ".join(document_types)
    context_lines: list[str] = []
    if filename:
        context_lines.append(f"Имя файла: {filename}")
    if tab_key:
        context_lines.append(f"Раздел сделки: {tab_key}")
    context = "\n".join(context_lines)
    if context:
        context += "\n\n"
    truncated = text[:1500]
    return (
        "Ты — классификатор логистических документов.\n"
        f"Допустимые типы: {types_str}.\n"
        "Определи тип документа по тексту, имени файла и разделу.\n"
        "Если имя файла явно называет тип, доверяй ему.\n"
        "Верни СТРОГО JSON без пояснений и без markdown в формате:\n"
        '{"type": "<тип>", "confidence": <число от 0 до 1>}\n\n'
        f"{context}Текст документа:\n{truncated}"
    )


def _parse_response(raw: str, allowed: list[str]) -> dict[str, Any]:
    """Распарсить ответ LLM и нормализовать поля."""
    data: Any = None
    try:
        data = json.loads(raw)
    except json.JSONDecodeError:
        match = re.search(r"\{.*\}", raw, re.DOTALL)
        if match:
            try:
                data = json.loads(match.group(0))
            except json.JSONDecodeError:
                data = None

    if not isinstance(data, dict):
        raise ValueError("Не удалось распарсить JSON от LLM")

    doc_type = data.get("type")
    if isinstance(doc_type, str):
        cleaned = doc_type.strip()
        doc_type = TYPE_ALIASES.get(cleaned.casefold(), cleaned)
    if doc_type not in allowed:
        doc_type = OTHER_TYPE

    try:
        confidence = float(data.get("confidence", 0.0))
    except (TypeError, ValueError):
        confidence = 0.0
    confidence = max(0.0, min(1.0, confidence))

    return {"type": doc_type, "confidence": confidence}


def _result(doc_type: str, confidence: float, source: str) -> dict[str, Any]:
    """Единый формат ответа классификатора с указанием источника решения."""
    return {
        "type": doc_type,
        "confidence": round(max(0.0, min(1.0, confidence)), 2),
        "source": source,
    }


def classify_document(
    text: str,
    document_types: list[str],
    *,
    filename: str | None = None,
    tab_key: str | None = None,
    neighbor_types: list[str] | None = None,
    use_llm: bool = True,
    own_tab_types: list[str] | None = None,
) -> dict[str, Any]:
    """Определить тип документа по слоям: OCR, имя, заголовок, контекст, LLM.

    Сильные признаки текста имеют наивысший приоритет. Для длинных договоров
    и выписок текстовые слова вроде «паспорт» или «зарегистрирован» не
    учитываются — там работает заголовок или имя файла. LLM вызывается только
    если все детерминированные слои не дали ответа.
    """
    normalized = (text or "").strip()
    allowed = list(document_types)
    if OTHER_TYPE not in allowed:
        allowed.append(OTHER_TYPE)

    if not normalized and not filename:
        return _result(OTHER_TYPE, 0.0, "empty")

    long_text = len(normalized) > 1200

    # 1. Устойчивые признаки прямо в тексте (вторые страницы удостоверений).
    detected: str | None = None
    weight = 0
    if not long_text:
        detected, weight = detect_type(normalized, allowed)
        if detected and weight >= 9:
            return _result(detected, 0.72 + weight / 100, "ocr")

    # 2. Имя файла — сильная подсказка, особенно при пустом OCR.
    file_type: str | None = None
    file_weight = 0
    if filename:
        file_type, file_weight, _ = detect_from_filename(filename, allowed)
        if file_type and file_weight >= 12:
            return _result(file_type, 0.6 + file_weight / 100, "filename")

    # 3. Заголовок обзора/договора — в первых 700 символах.
    title_type = detect_title(normalized, allowed)
    if title_type:
        return _result(title_type, 0.9, "header")

    if long_text:
        # Длинный текст без названия: слабая подсказка имени или контекст.
        if file_type and file_weight >= 8:
            return _result(file_type, 0.55 + file_weight / 100, "filename")
        context_type, context_weight, _ = detect_from_context(
            tab_key, neighbor_types, allowed
        )
        if context_type:
            return _result(context_type, 0.5 + context_weight / 100, "context")
        return _result(OTHER_TYPE, 0.0, "none")

    # 4. Контекст раздела и соседних документов, если текста почти нет.
    # own_tab_types — типы уже загруженных документов этого раздела:
    # при загрузке в раздел «Водители» это даёт соседа-ВУ без соседей из БД.
    context_type, context_weight, _ = detect_from_context(
        tab_key,
        neighbor_types,
        allowed,
        ocr_text=normalized,
        own_tab_types=own_tab_types,
    )
    if (
        context_type
        and context_weight >= 5
        and not (detected and weight >= 4 and detected != context_type)
    ):
        return _result(context_type, 0.5 + context_weight / 100, "context")

    # 5. LLM — последний фолбэк, только для коротких неопределённых текстов.
    if not use_llm:
        confidence = 0.5 + min(weight, 9) / 100 if detected else 0.0
        return _result(detected or OTHER_TYPE, confidence, "ocr")
    try:
        client = _get_client()
        prompt = _build_prompt(normalized, allowed, filename, tab_key)
        response = client.chat.completions.create(
            model=DEEPSEEK_MODEL,
            messages=[{"role": "user", "content": prompt}],
            temperature=0,
        )
        raw = response.choices[0].message.content or ""
        result = _parse_response(raw, allowed)
    except Exception:
        logger.exception("Ошибка классификации документа")
        result = {"type": OTHER_TYPE, "confidence": 0.0}

    # Слабый, но явный признак удостоверения надёжнее ошибки LLM в той же группе.
    if (
        detected in IDENTITY_TYPES
        and weight >= 6
        and result["type"] in IDENTITY_TYPES | {OTHER_TYPE}
        and result["type"] != detected
    ):
        return _result(detected, 0.6 + weight / 100, "ocr")

    return _result(result["type"], result["confidence"], "llm")
