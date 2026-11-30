"""Объединение клиентов CRM и 1С (ERP) без дублей.

Подход:
1. Запись нормализуется (телефоны/почта, сумма, дата).
2. Дроп: CRM-спам и любые записи без ни одного валидного контакта.
3. Служебные контакты определяются в ДВА прохода: служебный = контакт,
   связывающий >= 3 РАЗНЫХ клиентов (групп DSU), а не 3+ записей.
   Контакт в 3 записях одного человека — его дубли, не служебный.
   - проход 1: DSU по «безопасным» контактам (частота <= 2, заведомо дубли);
   - шаг 3:   контакт, попадающий в >= 3 разных групп DSU-1, → служебный;
   - шаг 4:   служебные удаляются, DSU пересобирается с нуля по остатку.
4. DSU (union-find) по неслужебным контактам, в т.ч. CRM <-> ERP.
5. Агрегация: имя из самой свежей записи, суммы, отсортированные контакты.
6. Фильтр мелких клиентов: amount < MIN_CLIENT_AMOUNT не попадают в clients[].
"""

import asyncio
import re
from datetime import UTC, datetime

import httpx

# URL источников — константы, токен передаётся явно из env
CRM_BASE_URL: str = "https://test.ooobs.ru/api/v3/crm"
ERP_BASE_URL: str = "https://test.ooobs.ru/api/v3/erp"

# Служебный контакт — тот, который связывает >= 3 РАЗНЫХ клиентов (групп DSU),
# а не просто встречается в 3+ записях (дубли одного человека — не служебные)
SERVICE_CONTACT_THRESHOLD: int = 3

# Клиенты с итоговой суммой меньше этого порога не попадают в clients[]
# (фильтр применяется ПОСЛЕ объединения; duplicates_merged считается до него)
MIN_CLIENT_AMOUNT: float = 200

# Backoff для retry: 3 повторные попытки, задержки 1s/2s/4s
_RETRY_DELAYS: tuple[int, ...] = (1, 2, 4)

_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def normalize_phone(raw: str) -> str | None:
    """Нормализация телефона в формат +7XXXXXXXXXX.

    - оставить только цифры;
    - 11 цифр и начинается с 7 или 8 → "+7" + последние 10;
    - 10 цифр и начинается с 9 → "+7" + все 10;
    - иначе None.
    """
    digits: str = re.sub(r"\D", "", raw or "")
    if len(digits) == 11 and digits[0] in "78":
        return "+7" + digits[-10:]
    if len(digits) == 10 and digits[0] == "9":
        return "+7" + digits
    return None


def normalize_email(raw: str) -> str | None:
    """Нормализация email: trim + нижний регистр, валидация по regex."""
    email: str = (raw or "").strip().lower()
    if _EMAIL_RE.fullmatch(email):
        return email
    return None


def _to_utc(value: str) -> datetime:
    """Разбор ISO-даты; naive интерпретируется как UTC. Битый формат → min."""
    text: str = (value or "").strip().replace("Z", "+00:00")
    try:
        parsed: datetime = datetime.fromisoformat(text)
    except ValueError:
        return datetime.min.replace(tzinfo=UTC)
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC)
    return parsed.astimezone(UTC)


def normalize_record(source: str, raw: dict) -> dict:
    """Сырая запись → нормализованная структура с множествами контактов."""
    if source == "crm":
        phone_list: list[str] = [raw.get("phone") or ""]
        email_list: list[str] = [raw.get("email") or ""]
        name: str = raw.get("name") or ""
        amount = raw.get("amount") or 0
        updated: str = raw.get("updated_at") or ""
    else:
        contacts: dict = raw.get("contacts") or {}
        phone_list = [str(p) for p in (contacts.get("phones") or [])]
        email_list = [str(e) for e in (contacts.get("emails") or [])]
        name = raw.get("full_name") or ""
        amount = raw.get("balance") or 0
        updated = raw.get("changed") or ""

    valid_phones: set[str] = {p for p in (normalize_phone(x) for x in phone_list) if p}
    valid_emails: set[str] = {e for e in (normalize_email(x) for x in email_list) if e}
    return {
        "source": source,
        "name": name,
        "phones": valid_phones,
        "emails": valid_emails,
        "amount": amount,
        "updated": _to_utc(updated),
    }


def _is_dropped(source: str, record: dict, raw: dict) -> bool:
    """Правило дропа (до объединения).

    - CRM-спам (status == "spam") дропается даже при валидных контактах;
    - любая запись (CRM или ERP) без ни одного валидного контакта дропается.
    """
    if source == "crm" and (raw.get("status") or "").strip().lower() == "spam":
        return True
    return not record["phones"] and not record["emails"]


async def _get_page(client: httpx.AsyncClient, url: str, page: int) -> dict:
    """Одна страница: 3 retry с backoff 1s/2s/4s на сетевые ошибки и 5xx."""
    last_exc: Exception | None = None
    for attempt in range(len(_RETRY_DELAYS) + 1):
        try:
            response: httpx.Response = await client.get(
                url, params={"page": page}, timeout=15
            )
            if response.status_code >= 500:
                raise httpx.HTTPStatusError(
                    f"HTTP {response.status_code}",
                    request=response.request,
                    response=response,
                )
            return response.json()
        except (httpx.HTTPError, ValueError) as exc:
            last_exc = exc
            if attempt == len(_RETRY_DELAYS):
                raise
            await asyncio.sleep(_RETRY_DELAYS[attempt])
    raise last_exc  # pragma: no cover (недостижимо)


async def fetch_all(base_url: str, token: str) -> list[dict]:
    """Все страницы одного источника (1..total_pages), параллельно, семафор 5."""
    headers: dict[str, str] = {"X-Auth-Token": token}
    semaphore: asyncio.Semaphore = asyncio.Semaphore(5)
    async with httpx.AsyncClient(headers=headers) as client:
        first: dict = await _get_page(client, base_url, 1)
        total_pages: int = int(first.get("total_pages") or 1)
        items: list[dict] = list(first.get("items") or [])
        if total_pages > 1:

            async def one_page(page: int) -> dict:
                async with semaphore:
                    return await _get_page(client, base_url, page)

            pages: list[dict] = await asyncio.gather(
                *(one_page(p) for p in range(2, total_pages + 1))
            )
            for page_data in pages:
                items.extend(page_data.get("items") or [])
    return items


class _UnionFind:
    """Union-find (DSU) для транзитивного объединения записей."""

    def __init__(self, size: int) -> None:
        self.parent: list[int] = list(range(size))

    def find(self, x: int) -> int:
        # сжатие путей
        while self.parent[x] != x:
            self.parent[x] = self.parent[self.parent[x]]
            x = self.parent[x]
        return x

    def union(self, a: int, b: int) -> None:
        root_a: int = self.find(a)
        root_b: int = self.find(b)
        if root_a != root_b:
            self.parent[root_b] = root_a


def _aggregate(crm_items: list[dict], erp_items: list[dict]) -> dict:
    """Чистое (sync) ядро объединения: записи → итоговый результат.

    Отдельно вынесено от сетевой обёртки build_result, чтобы юнит-тесты
    работали на фикстурах без сети и без event loop.
    """
    records: list[dict] = (
        [{**normalize_record("crm", raw), "_raw": raw} for raw in crm_items]
        + [{**normalize_record("erp", raw), "_raw": raw} for raw in erp_items]
    )

    # Шаг дропа: CRM-спам или запись без ни одного валидного контакта
    kept: list[dict] = [
        rec
        for rec in records
        if not _is_dropped(rec["source"], rec, rec["_raw"])
    ]
    dropped_count: int = len(records) - len(kept)

    # Служебные контакты определяются в ДВА ПРОХОДА по DSU, чтобы порог >= 3
    # считать по РАЗНЫМ клиентам (группам), а не по записям: контакт в 3
    # записях одного человека — это его дубли, а не служебный контакт.

    # Шаг 1: частота каждого контакта по записям (после дропа)
    contact_records: dict[str, set[int]] = {}
    for idx, rec in enumerate(kept):
        for contact in rec["phones"] | rec["emails"]:
            contact_records.setdefault(contact, set()).add(idx)

    # Шаг 2: DSU-проход 1 — объединяем только «безопасными» контактами
    # (частота <= 2, заведомо дубли одного человека)
    dsu1: _UnionFind = _UnionFind(len(kept))
    for contact, idxs in contact_records.items():
        if len(idxs) <= SERVICE_CONTACT_THRESHOLD - 1:
            members: list[int] = sorted(idxs)
            for member in members[1:]:
                dsu1.union(members[0], member)

    # Шаг 3: контактом в >= 3 РАЗНЫХ группах (корнях DSU-1) → служебный
    service_contacts: set[str] = {
        contact
        for contact, idxs in contact_records.items()
        if len({dsu1.find(i) for i in idxs}) >= SERVICE_CONTACT_THRESHOLD
    }
    # Удаляем служебные из всех записей; запись, оставшаяся без контактов,
    # не дропается — остаётся клиентом с пустыми списками
    for rec in kept:
        rec["phones"] -= service_contacts
        rec["emails"] -= service_contacts

    # Шаг 4: пересобираем DSU с нуля по всем оставшимся контактам
    dsu: _UnionFind = _UnionFind(len(kept))
    by_contact: dict[str, list[int]] = {}
    for idx, rec in enumerate(kept):
        for contact in rec["phones"] | rec["emails"]:
            by_contact.setdefault(contact, []).append(idx)
    for members in by_contact.values():
        for member in members[1:]:
            dsu.union(members[0], member)

    # Группировка по корням (индексы в каждом списке в возрастающем порядке — стабильно)
    components: dict[int, list[int]] = {}
    for idx in range(len(kept)):
        components.setdefault(dsu.find(idx), []).append(idx)

    clients: list[dict] = []
    for member_idxs in components.values():
        member_recs: list[dict] = [kept[i] for i in sorted(member_idxs)]
        # Имя — из записи с максимальным updated; при равенстве — первая стабильно
        # (max() возвращает первый элемент с максимальным ключом в порядке обхода)
        latest: dict = max(member_recs, key=lambda r: r["updated"])
        total: float = sum(float(r["amount"]) for r in member_recs)
        amount: int | float = int(total) if total.is_integer() else total
        sources: list[str] = [
            src for src in ("crm", "erp") if any(r["source"] == src for r in member_recs)
        ]
        phones: set[str] = set()
        emails: set[str] = set()
        for r in member_recs:
            phones |= r["phones"]
            emails |= r["emails"]
        clients.append(
            {
                "name": latest["name"],
                "phones": sorted(phones),
                "emails": sorted(emails),
                "amount": amount,
                "sources": sources,
            }
        )

    # Детерминизм: сортировка по (name, phones, emails)
    clients.sort(key=lambda c: (c["name"], c["phones"], c["emails"]))

    # Число компонентов ДО фильтра мелочёвки — для duplicates_merged
    components_before_filter: int = len(clients)

    # Фильтр мелочёвки: клиенты с итоговой суммой < MIN_CLIENT_AMOUNT не
    # включаются в clients[]; это НЕ дроп, а post-merge фильтр (records_dropped
    # не меняется, duplicates_merged считается до фильтра)
    clients = [c for c in clients if c["amount"] >= MIN_CLIENT_AMOUNT]

    return {
        "clients": clients,
        "stats": {
            "crm_fetched": len(crm_items),
            "erp_fetched": len(erp_items),
            "records_dropped": dropped_count,
            "duplicates_merged": len(kept) - components_before_filter,
            "unique_clients": len(clients),
        },
    }


async def build_result(
    crm_items: list[dict] | None = None,
    erp_items: list[dict] | None = None,
    token: str | None = None,
) -> dict:
    """Итоговая функция: при отсутствии фикстур делает живой fetch обоих
    источников, затем возвращает чистый результат. Идемпотентна и детерминирована."""
    if crm_items is None or erp_items is None:
        from app.config import settings

        tok: str = token or settings.source_token
        crm_items, erp_items = await asyncio.gather(
            fetch_all(CRM_BASE_URL, tok),
            fetch_all(ERP_BASE_URL, tok),
        )
    return _aggregate(crm_items, erp_items)
