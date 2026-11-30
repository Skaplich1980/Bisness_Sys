"""Быстрые unit-тесты логистики merge на фикстурах (без сети, без event loop).

Важно: после объединения применяется фильтр мелких клиентов — итоговые клиенты
с amount < MIN_CLIENT_AMOUNT (200) не попадают в clients[] и не считаются в
unique_clients, но учитываются в duplicates_merged (считается ДО фильтра).
Поэтому суммы в фикстурах, где клиент ожидается в clients, задаём >= 200.
"""

import pytest

from app.merge import (
    MIN_CLIENT_AMOUNT,
    _aggregate,
    normalize_email,
    normalize_phone,
)


# ---------- Нормализация телефона ----------
@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("8 999 123 45 67", "+79991234567"),
        ("+7 (999) 123-45-67", "+79991234567"),
        ("8(916)445-56-67", "+79164455667"),
        ("+79160000001", "+79160000001"),
        ("9005551212", "+79005551212"),
        ("74951234567", "+74951234567"),
        ("89991234567", "+79991234567"),
        # мусор / короткие → None
        ("123", None),
        ("не указан", None),
        ("abc", None),
        ("", None),
    ],
)
def test_normalize_phone(raw: str, expected: str | None) -> None:
    assert normalize_phone(raw) == expected


# ---------- Нормализация email ----------
def test_normalize_email_case_space() -> None:
    assert normalize_email("BOB@site.ru") == "bob@site.ru"
    assert normalize_email("  Ivan@X.ru  ") == "ivan@x.ru"


def test_normalize_email_invalid() -> None:
    assert normalize_email("bad@example") is None  # без точки в домене
    assert normalize_email("a b@c.ru") is None  # пробел в local
    assert normalize_email("noat") is None  # без @
    assert normalize_email("") is None


def crm_item(
    id: str,
    name: str,
    phone: str = "",
    email: str = "",
    amount: float = 0,
    updated: str = "2026-01-01T00:00:00Z",
    status: str = "active",
) -> dict:
    return {
        "id": id,
        "name": name,
        "phone": phone,
        "email": email,
        "amount": amount,
        "updated_at": updated,
        "status": status,
    }


def erp_item(
    code: str,
    name: str,
    phones: list[str] | None = None,
    emails: list[str] | None = None,
    balance: float = 0,
    changed: str = "2026-01-01T00:00:00Z",
) -> dict:
    return {
        "code": code,
        "full_name": name,
        "contacts": {"phones": phones or [], "emails": emails or []},
        "balance": balance,
        "changed": changed,
    }


# ---------- Дропы ----------
def test_spam_dropped_even_with_contacts() -> None:
    crm = [
        crm_item("A", "Good", "+79991112233", "a@x.ru", amount=300),
        crm_item("S", "Spam", "+79992223344", "s@x.ru", amount=2, status="spam"),
    ]
    res = _aggregate(crm, [])
    assert res["stats"]["records_dropped"] == 1
    assert res["stats"]["unique_clients"] == 1
    assert res["clients"][0]["name"] == "Good"
    all_phones = {p for c in res["clients"] for p in c["phones"]}
    assert "+79992223344" not in all_phones


def test_record_without_contacts_dropped() -> None:
    crm = [
        crm_item("N", "NoContacts", amount=9),  # нет ни телефона, ни почты
        crm_item("G", "Good", "+79991112233", amount=300),
    ]
    res = _aggregate(crm, [])
    assert res["stats"]["records_dropped"] == 1
    assert res["stats"]["unique_clients"] == 1

    # ERP-запись с мусорным телефоном и без почты тоже дропается
    erp = [erp_item("C", "ERPNoContacts", phones=["abc"], balance=100)]
    res2 = _aggregate([], erp)
    assert res2["stats"]["records_dropped"] == 1
    assert res2["stats"]["unique_clients"] == 0


# ---------- Транзитивное объединение (A-B по телефону, B-C по email) ----------
def test_transitive_chain_a_b_c() -> None:
    crm = [
        crm_item("A", "A", "+79011110001", "", amount=100, updated="2026-01-01T00:00:00Z"),
        crm_item("B", "B", "+79011110001", "shared@x.ru", amount=50, updated="2026-01-02T00:00:00Z"),
        crm_item("C", "C", "", "shared@x.ru", amount=60, updated="2026-01-03T00:00:00Z"),
    ]
    res = _aggregate(crm, [])
    assert res["stats"]["unique_clients"] == 1
    assert res["stats"]["duplicates_merged"] == 2  # 3 записи -> 1 клиент
    c = res["clients"][0]
    assert c["phones"] == ["+79011110001"]
    assert c["emails"] == ["shared@x.ru"]
    assert c["amount"] == 210  # 100+50+60, >= 200 → проходит фильтр
    assert c["name"] == "C"  # самая свежая запись
    assert c["sources"] == ["crm"]


# ---------- Служебный контакт (>=3 записей): не объединяет и не выводится ----------
def test_service_contact_neither_merges_nor_outputs() -> None:
    crm = [
        crm_item("W1", "W1", "+74951234567", "w1@x.ru", amount=210, updated="2026-01-01T00:00:00Z"),
        crm_item("W2", "W2", "+74951234567", "w2@x.ru", amount=220, updated="2026-01-02T00:00:00Z"),
        crm_item("W3", "W3", "+74951234567", "w3@x.ru", amount=230, updated="2026-01-03T00:00:00Z"),
        # Запись с только служебным телефоном: после вычистания пустая,
        # остаётся клиентом с пустыми списками, НЕ дропается (amount >= 200)
        crm_item("W4", "W4", "+74951234567", "", amount=240, updated="2026-01-04T00:00:00Z"),
    ]
    res = _aggregate(crm, [])
    # +74951234567 в 4 записях -> служебный; w?@x.ru по одному разу -> не служебные
    assert res["stats"]["unique_clients"] == 4
    assert res["stats"]["duplicates_merged"] == 0
    all_phones = {p for c in res["clients"] for p in c["phones"]}
    assert "+74951234567" not in all_phones  # не выводится
    # W4 остался с пустыми списками
    w4 = next(c for c in res["clients"] if c["name"] == "W4")
    assert w4["phones"] == []
    assert w4["emails"] == []


# ---------- Имя из самой свежей записи + сумма amount ----------
def test_name_from_newest_and_amount_sum() -> None:
    # Транзитивная цепочка: Old--(телефон)-->New--(email)-->E(ERP)
    # Ни один контакт не встречается в 3 записях, чтобы не задеть служебный порог
    crm = [
        crm_item("Old", "Old Name", "+79010000002", "", amount=150, updated="2026-01-01T00:00:00Z"),
        crm_item("New", "New Name", "+79010000002", "x@y.ru", amount=2, updated="2026-01-05T00:00:00Z"),
    ]
    # ERP: телефон в другом формате, общий email, дробный balance, самая свежая дата
    erp = [erp_item("E", "ERP Name", ["8 901 000 00 03"], ["X@y.ru"], balance=50.5, changed="2026-01-06T00:00:00Z")]
    res = _aggregate(crm, erp)
    assert res["stats"]["unique_clients"] == 1
    assert res["stats"]["duplicates_merged"] == 2  # 3 записи -> 1 клиент
    c = res["clients"][0]
    assert c["name"] == "ERP Name"  # самая свежая (ERP, 01-06)
    assert c["amount"] == 202.5  # 150 + 2 + 50.5, дробный -> float, >= 200
    assert c["sources"] == ["crm", "erp"]
    assert c["phones"] == ["+79010000002", "+79010000003"]
    assert c["emails"] == ["x@y.ru"]


def test_amount_int_when_whole() -> None:
    crm = [
        crm_item("A", "A", "+79010000009", "", amount=200, updated="2026-01-01T00:00:00Z"),
        crm_item("B", "B", "+79010000009", "", amount=50, updated="2026-01-02T00:00:00Z"),
    ]
    res = _aggregate(crm, [])
    assert res["clients"][0]["amount"] == 250
    assert isinstance(res["clients"][0]["amount"], int)


# ---------- duplicates_merged считается верно ----------
def test_duplicates_merged_count() -> None:
    # 4 записи: 2 пары по двум разным телефонам -> 2 клиента, 2 слияния.
    # Суммы поданы ровно 200 (граница фильтра: amount >= 200 проходит)
    crm = [
        crm_item("A1", "A1", "+79021110001", "", amount=100),
        crm_item("A2", "A2", "+79021110001", "", amount=100),
        crm_item("B1", "B1", "+79021110002", "", amount=150),
        crm_item("B2", "B2", "+79021110002", "", amount=50),
    ]
    res = _aggregate(crm, [])
    assert res["stats"]["unique_clients"] == 2
    assert res["stats"]["duplicates_merged"] == 2
    assert res["stats"]["records_dropped"] == 0
    assert res["stats"]["crm_fetched"] == 4
    assert res["stats"]["erp_fetched"] == 0


# ---------- Контакт в 3 записях одного человека НЕ служебный ----------
def test_contact_in_three_records_of_one_person_is_personal() -> None:
    # X встречается в 3 записях, но две (R1, R2) связаны другим телефоном P1
    # (частота 2, «безопасный»), значит все 3 записи одного человека.
    # После DSU-прохода 1 X попадает в 2 группы (< 3) → персональный контакт,
    # и он сливает все 3 записи в один клиент (в старом алгоритме X был
    # служебным из-за частоты 3 по записям — регрессионный тест).
    crm = [
        crm_item("R1", "Person", "+79050000001", "x@y.ru", amount=100, updated="2026-01-01T00:00:00Z"),
        crm_item("R2", "Person", "+79050000001", "x@y.ru", amount=100, updated="2026-01-02T00:00:00Z"),
        crm_item("R3", "Person", "+79050000002", "x@y.ru", amount=100, updated="2026-01-03T00:00:00Z"),
    ]
    res = _aggregate(crm, [])
    assert res["stats"]["unique_clients"] == 1
    assert res["stats"]["duplicates_merged"] == 2  # 3 записи -> 1 клиент
    c = res["clients"][0]
    # x@y.ru НЕ вычищен как служебный — остался в итоговых контактах
    assert c["emails"] == ["x@y.ru"]
    assert c["phones"] == ["+79050000001", "+79050000002"]
    assert c["amount"] == 300
    assert c["name"] == "Person"


# ---------- Компонент с суммой 150 не попадает в clients[], но учтён в merged ----------
def test_small_component_excluded_but_counted_in_merged() -> None:
    # Компонент «мелкий» суммарно 150 (< 200) → НЕ в clients[], но учтён в
    # duplicates_merged (считается ДО фильтра). Компонент «крупный» 400 → в clients[].
    crm = [
        crm_item("S1", "Small1", "+79030000001", "", amount=100),
        crm_item("S2", "Small2", "+79030000001", "", amount=50),  # 100+50=150
        crm_item("L1", "Large1", "+79030000002", "", amount=300),
        crm_item("L2", "Large2", "+79030000002", "", amount=100),  # 300+100=400
    ]
    res = _aggregate(crm, [])
    kept: int = 4
    components_before_filter: int = 2  # {S1,S2} и {L1,L2}
    # duplicates_merged считается ДО фильтра: kept - компоненты
    assert res["stats"]["duplicates_merged"] == kept - components_before_filter == 2
    assert res["stats"]["records_dropped"] == 0
    # После фильтра «мелкий» (150) вылетает, остаётся только «крупный»
    assert res["stats"]["unique_clients"] == 1
    assert len(res["clients"]) == 1
    big = res["clients"][0]
    # Даты у L1/L2 равны → имя из первой записи компонента (стабильный max)
    assert big["name"] == "Large1"
    assert big["phones"] == ["+79030000002"]
    assert big["amount"] == 400
    # Телефон «мелкого» компонента не выводится ни у кого
    all_phones = {p for c in res["clients"] for p in c["phones"]}
    assert "+79030000001" not in all_phones
    assert MIN_CLIENT_AMOUNT == 200


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-q"]))
