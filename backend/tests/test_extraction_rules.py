"""Правила чистки и расчёта полей: грузоподъёмность из СТС, даты, телефоны."""

from app.services import doc_templates
from app.services.field_extractor import _sts_capacity
from app.services.field_quality import is_valid_date, sanitize_rows
from app.services.ocr import _has_new_document_number


def test_sts_capacity_subtracts_curb_mass_from_full_mass():
    """СТС: грузоподъёмность = полная масса − снаряжённая, в тоннах."""
    text = (
        "Технически допустимая макс. масса, к8500\n"
        "Macca в снаряженном состоянии, кг 2740"
    )
    assert _sts_capacity(text) == "5.76"

    text = (
        "Технически допустимая максимальная масса, кг 3500\n"
        "Масса в снаряженном состоянии, кг 1800"
    )
    assert _sts_capacity(text) == "1.7"

    text = "Полная масса, кг 20 000\nМасса без нагрузки, кг 8500"
    assert _sts_capacity(text) == "11.5"


def test_sts_capacity_ignores_invalid_masses():
    """Если OCR перепутал числа и полная меньше снаряжённой — не выдумываем."""
    text = (
        "Технически допустимая макс. масса, 500\n"
        "Масса в снаряженном состоянии, кг 2580"
    )
    assert _sts_capacity(text) == ""
    assert _sts_capacity("просто текст без масс") == ""


def test_dates_are_validated_and_invalid_dropped():
    """Невалидная дата («14.14.2018») удаляется из распознанной строки."""
    assert is_valid_date("04.12.2014") is True
    assert is_valid_date("14.14.2018") is False
    assert is_valid_date("31.02.2020") is False

    rows = sanitize_rows(
        "drivers",
        [
            {
                "Водитель_фио": {
                    "value": "Федоров Сергей Юрьевич",
                    "source": "ocr",
                },
                "дата_выдачи_ву": {"value": "14.14.2018", "source": "ocr"},
                "Водитель_телефон": {
                    "value": "8 918 968 93 39",
                    "source": "ocr",
                },
            }
        ],
    )
    assert len(rows) == 1
    values = rows[0]
    assert "дата_выдачи_ву" not in values
    assert values["Водитель_телефон"]["value"] == "89189689339"


def test_embedded_pdf_image_new_document_number_detection():
    """OCR вложенной картинки добавляется, только если даёт новый номер."""
    page = "Договор аренды № 12, ИНН 7701234567, сумма 1000 руб."
    assert _has_new_document_number(
        "ПАСПОРТ 5403 815482 выдан", page
    ) is True
    assert _has_new_document_number(
        "Договор аренды № 12, ИНН 7701234567", page
    ) is False

def test_passport_template_number_and_personal_code():
    """Паспорт: серия/номер (в т.ч. разбитый строками), личный код — не паспорт."""
    assert (
        doc_templates.extract_passport_fields("18\n08\n223875")[
            "паспорт_серия_номер"
        ]
        == "1808 223875"
    )
    assert (
        doc_templates.extract_passport_fields("Паспорт 2026 140787")[
            "паспорт_серия_номер"
        ]
        == "2026 140787"
    )
    assert (
        doc_templates.extract_passport_fields("24 | 483735 | 49")[
            "паспорт_серия_номер"
        ]
        == "4924 483735"
    )
    # Личный код 6-2-2 не должен становиться паспортом.
    personal = doc_templates.extract_passport_fields(
        "828058 90 05 818058 90 05"
    )
    assert "паспорт_серия_номер" not in personal
    assert personal["Водитель_инн"] == "8280589005"
    # Слитные 10/15 цифр — не паспорт.
    assert "паспорт_серия_номер" not in doc_templates.extract_passport_fields(
        "8280589005"
    )
    assert "паспорт_серия_номер" not in doc_templates.extract_passport_fields(
        "127070070017385"
    )


def test_dl_template_number_and_date():
    """ВУ: номер (в т.ч. слитный) и дата выдачи; «СТАЖ/ЗАМЕНА» не номер."""
    fields = doc_templates.extract_dl_fields(
        "ВОДИТЕЛЬСКОЕ УДОСТОВЕРЕНИЕ\n5, 9919 994142\n4a) 26:04:2021"
    )
    assert fields["ву_серия_номер"] == "99 19 994142"
    assert fields["дата_выдачи_ву"] == "26.04.2021"
    old = doc_templates.extract_dl_fields(
        "45К H085700-30.12.2005T, СТАЖ С 2005Г, ЗАМЕНА\n45 22 110980"
    )
    assert "ву_серия_номер" not in old
    assert "дата_выдачи_ву" not in doc_templates.extract_dl_fields(
        "4a) 14.41.2018"
    )


def test_sts_template_vin_brand_type():
    """СТС: VIN из «Шасси», марка из модели, тип без мусора OCR."""
    fields = doc_templates.extract_sts_fields(
        "Идентификационный номер (VIN)\n"
        "Шасси (рама) № yy2AG20A6DB647998\n"
        "Mapka | gonibgo_FH_TRUCK 4х2 | Модель VOLVO FH TRUCK 4X2 | "
        "Tun TC Грузовой тягач седепьный\n"
        "99 64 088902"
    )
    assert fields["вин"] == "YY2AG20A6DB647998"
    assert fields["марка"] == "VOLVO FH TRUCK 4X2"
    assert fields["тип_тс"] == "Грузовой тягач седельный"
    assert fields["стс_машина"] == "99 64 088902"
    assert doc_templates.extract_sts_fields("ПОЛУПРИЦЕП ФУРГОН")["тип_тс"] == "Фургон"
    # 15-значный номер — не VIN.
    assert "вин" not in doc_templates.extract_sts_fields(
        "Идентификационный номер (VIN)\n127070070017385"
    )

def test_vision_normalization_for_passport_dl_sts():
    """Универсальный vision-ответ раскладывается в водителя и транспорт."""
    from app.services.vision_extractor import normalize_vision_fields

    result = normalize_vision_fields(
        {
            "фио": "маслов александр игоревич",
            "паспорт_серия_номер": "18 04 542625",
            "ву_серия_номер": "9919 994142",
            "дата_выдачи_ву": "26:04:2021",
            "марка": "ВОЛЬВО FH TRUCK 4X2",
            "тип_тс": "Грузовой тягач седельный",
            "вин": "YV2AG20A6DB647958",
            "госномер": "Y109OA05",
            "стс_машина": "9964088902",
            "личный_код": "260-032",
        }
    )
    drivers = result["drivers"]
    vehicles = result["vehicles"]
    assert drivers["паспорт_серия_номер"] == "1804 542625"
    assert drivers["ву_серия_номер"] == "99 19 994142"
    assert drivers["дата_выдачи_ву"] == "26.04.2021"
    assert drivers["Водитель_фио"] == "Маслов Александр Игоревич"
    # Код подразделения (6 цифр) не должен стать личным кодом.
    assert "Водитель_инн" not in drivers
    assert vehicles["марка"] == "ВОЛЬВО FH TRUCK 4X2"
    assert vehicles["тип_тс"] == "Грузовой тягач седельный"
    assert vehicles["вин"] == "YV2AG20A6DB647958"
    assert vehicles["госномер"] == "У109ОА05"
    assert vehicles["стс_машина"] == "99 64 088902"


def test_vehicle_sanitize_allows_digit_brand():
    """Цифровая марка/модель с бланка не отбрасывается, если это не номер."""
    rows = sanitize_rows(
        "vehicles",
        [
            {
                "вин": {"value": "Z8J2818ENJ0000054", "source": "ocr"},
                "марка": {"value": "28188-0000010", "source": "ocr"},
                "тип_тс": {"value": "Грузовой фургон", "source": "ocr"},
            }
        ],
    )
    assert rows and rows[0]["марка"]["value"] == "28188-0000010"
