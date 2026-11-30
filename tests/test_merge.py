"""Быстрые unit-тесты логистики merge на фикстурах (без сети, без event loop)."""

import pytest

from app.merge import _aggregate, normalize_email, normalize_phone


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
        crm_item("A", "Good", "+79991112233", "a@x.ru", amount=1),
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
        crm_item("G", "Good", "+79991112233", amount=1),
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
        crm_item("A", "A", "+79011110001", "", amount=10, updated="2026-01-01T00:00:00Z"),
        crm_item("B", "B", "+79011110001", "shared@x.ru", amount=20, updated="2026-01-02T00:00:00Z"),
        crm_item("C", "C", "", "shared@x.ru", amount=30, updated="2026-01-03T00:00:00Z"),
    ]
    res = _aggregate(crm, [])
    assert res["stats"]["unique_clients"] == 1
    assert res["stats"]["duplicates_merged"] == 2  # 3 записи -> 1 клиент
    c = res["clients"][0]
    assert c["phones"] == ["+79011110001"]
    assert c["emails"] == ["shared@x.ru"]
    assert c["amount"] == 60
    assert c["name"] == "C"  # самая свежая запись
    assert c["sources"] == ["crm"]


# ---------- Служебный контакт (>=3 записей): не объединяет и не выводится ----------
def test_service_contact_neither_merges_nor_outputs() -> None:
    crm = [
        crm_item("W1", "W1", "+74951234567", "w1@x.ru", amount=1, updated="2026-01-01T00:00:00Z"),
        crm_item("W2", "W2", "+74951234567", "w2@x.ru", amount=2, updated="2026-01-02T00:00:00Z"),
        crm_item("W3", "W3", "+74951234567", "w3@x.ru", amount=3, updated="2026-01-03T00:00:00Z"),
        # Запись с только служебным телефоном: после вычистания пустая,
        # остаётся клиентом с пустыми списками, НЕ дропается
        crm_item("W4", "W4", "+74951234567", "", amount=4, updated="2026-01-04T00:00:00Z"),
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
        crm_item("Old", "Old Name", "+79010000002", "", amount=100, updated="2026-01-01T00:00:00Z"),
        crm_item("New", "New Name", "+79010000002", "x@y.ru", amount=2, updated="2026-01-05T00:00:00Z"),
    ]
    # ERP: телефон в другом формате, общий email, дробный balance, самая свежая дата
    erp = [erp_item("E", "ERP Name", ["8 901 000 00 03"], ["X@y.ru"], balance=50.5, changed="2026-01-06T00:00:00Z")]
    res = _aggregate(crm, erp)
    assert res["stats"]["unique_clients"] == 1
    assert res["stats"]["duplicates_merged"] == 2  # 3 записи -> 1 клиент
    c = res["clients"][0]
    assert c["name"] == "ERP Name"  # самая свежая (ERP, 01-06)
    assert c["amount"] == 152.5  # 100 + 2 + 50.5, дробный -> float
    assert c["sources"] == ["crm", "erp"]
    assert c["phones"] == ["+79010000002", "+79010000003"]
    assert c["emails"] == ["x@y.ru"]


def test_amount_int_when_whole() -> None:
    crm = [
        crm_item("A", "A", "+79010000009", "", amount=100, updated="2026-01-01T00:00:00Z"),
        crm_item("B", "B", "+79010000009", "", amount=50, updated="2026-01-02T00:00:00Z"),
    ]
    res = _aggregate(crm, [])
    assert res["clients"][0]["amount"] == 150
    assert isinstance(res["clients"][0]["amount"], int)


# ---------- duplicates_merged считается верно ----------
def test_duplicates_merged_count() -> None:
    # 4 записи: 2 пары по двум разным телефонам -> 2 клиента, 2 слияния
    crm = [
        crm_item("A1", "A1", "+79021110001", "", amount=1),
        crm_item("A2", "A2", "+79021110001", "", amount=2),
        crm_item("B1", "B1", "+79021110002", "", amount=3),
        crm_item("B2", "B2", "+79021110002", "", amount=4),
    ]
    res = _aggregate(crm, [])
    assert res["stats"]["unique_clients"] == 2
    assert res["stats"]["duplicates_merged"] == 2
    assert res["stats"]["records_dropped"] == 0
    assert res["stats"]["crm_fetched"] == 4
    assert res["stats"]["erp_fetched"] == 0


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-q"]))
