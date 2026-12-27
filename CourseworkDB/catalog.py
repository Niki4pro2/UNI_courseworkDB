"""Поля экранных форм, подписи и настройки прав."""
from dataclasses import dataclass

@dataclass(frozen=True)
class Field:
    name: str
    label: str
    kind: str = "text"
    ref: str = ""
    choices: tuple = ()
    required: bool = True

def f(name, label, kind="text", ref="", choices=(), required=True):
    return Field(name, label, kind, ref, choices, required)

STATUSES = {
 "reserved": "Забронирован", "checked_in": "Заселён", "completed": "Завершён",
 "cancelled": "Отменён", "planned": "Запланировано", "in_progress": "В работе",
 "done": "Выполнено", "cleaning": "Уборка", "maintenance": "Техобслуживание",
 "cash": "Наличные", "card": "Карта", "transfer": "Перевод",
 "admin": "Администратор", "reception": "Администратор стойки", "analyst": "Аналитик"
}
TASK_STATUS = ("planned", "in_progress", "done", "cancelled")
TASK_KIND = ("cleaning", "maintenance")
METHODS = ("cash","card","transfer")
# title, поля редактирования, дополнительные выводимые поля, группа
CATALOG = {
 "rooms": ("Номерной фонд", [
     f("building_id","Корпус","ref","buildings"), f("category_id","Категория","ref","room_categories"),
     f("number","Номер"), f("floor","Этаж","int"), f("active","Доступен","bool")], [], "Справочники"),
 "bookings": ("Бронирования", [
     f("guest_id","Гость","ref","guests"), f("room_id","Номер","ref","rooms"),
     f("arrival","Заезд","date"), f("departure","Выезд","date"), f("guest_count","Число гостей","int")],
     [f("status","Статус","choice",choices=("reserved","checked_in","completed","cancelled")),
      f("accommodation_price","Стоимость, ₽","money")], "Работа с гостями"),
 "stays": ("Проживания", [], [
     f("booking_id","Бронирование","ref","bookings"), f("check_in","Заселение","date"),
     f("check_out","Выселение","date",required=False)], "Работа с гостями"),
 "guests": ("Гости", [
     f("last_name","Фамилия"), f("first_name","Имя"), f("patronymic","Отчество",required=False),
     f("phone","Телефон"), f("email","Эл. почта","email",required=False)], [], "Работа с гостями"),
 "guest_documents": ("Документы гостей", [
     f("guest_id","Гость","ref","guests"), f("kind","Тип документа"), f("series","Серия",required=False),
     f("number","Номер"), f("issued_on","Дата выдачи","date")], [], "Работа с гостями"),
 "provided_services": ("Оказанные услуги", [
     f("stay_id","Проживание","ref","stays"), f("service_id","Услуга","ref","services"),
     f("provided_on","Дата","date"), f("quantity","Количество","int")],
     [f("unit_price","Цена, ₽","money")], "Расчёты и услуги"),
 "invoices": ("Счета", [], [
     f("stay_id","Проживание","ref","stays"), f("issued_at","Выставлен","datetime")], "Расчёты и услуги"),
 "payments": ("Оплаты", [
     f("invoice_id","Счёт","ref","invoices"), f("amount","Сумма, ₽","money"),
     f("method","Способ","choice",choices=METHODS)], [f("paid_at","Дата оплаты","datetime")], "Расчёты и услуги"),
 "room_tasks": ("Уборка и обслуживание", [
     f("room_id","Номер","ref","rooms"), f("employee_id","Сотрудник","ref","employees",required=False),
     f("kind","Тип","choice",choices=TASK_KIND), f("planned_on","Дата","date"),
     f("status","Статус","choice",choices=TASK_STATUS), f("notes","Примечание",required=False)], [], "Номерной фонд"),
 "buildings": ("Корпуса", [f("name","Название"),f("address","Адрес")], [], "Справочники"),
 "room_categories": ("Категории номеров", [
     f("name","Название"), f("capacity","Вместимость","int"), f("description","Описание",required=False)], [], "Справочники"),
 "seasons": ("Сезоны", [
     f("name","Название"), f("starts_on","Начало","date"), f("ends_on","Конец (не включительно)","date")], [], "Справочники"),
 "tariffs": ("Тарифы", [
     f("category_id","Категория","ref","room_categories"),f("season_id","Сезон","ref","seasons"),
     f("price","Цена за ночь, ₽","money")], [], "Справочники"),
 "services": ("Дополнительные услуги", [
     f("name","Название"),f("price","Цена, ₽","money"),f("description","Описание",required=False)], [], "Расчёты и услуги"),
 "employees": ("Сотрудники", [
     f("full_name","ФИО"),f("position","Должность"),f("phone","Телефон")], [], "Справочники"),
}
OPERATIONAL = {"bookings","guests","guest_documents","room_tasks","provided_services","payments"}
IMMUTABLE = {"stays","invoices","provided_services","payments"}
READ_ANALYST = {"rooms","buildings","room_categories","seasons","tariffs","services"}

def allowed(role, table, action):
    if table not in CATALOG:
        return False
    if role == "analyst":
        return action == "read" and table in READ_ANALYST
    if role not in {"admin","reception"}:
        return False
    if action == "read":
        return True
    if table in {"stays","invoices"}:
        return False
    if action in {"edit","delete"} and table in IMMUTABLE:
        return False
    if role == "admin":
        return True
    return table in OPERATIONAL and action != "delete"
