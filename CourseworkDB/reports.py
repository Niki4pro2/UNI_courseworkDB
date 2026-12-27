from sqlalchemy import text

REPORTS = {
 "availability": ("Свободные номера", """
 SELECT b.name AS "Корпус", r.number AS "Номер", c.name AS "Категория",
 c.capacity AS "Вместимость", room_price(r.id,:start,:end) AS "Цена за период, ₽"
 FROM rooms r JOIN buildings b ON b.id=r.building_id
 JOIN room_categories c ON c.id=r.category_id
 WHERE r.active AND c.capacity>=:guests
 AND NOT EXISTS(SELECT 1 FROM bookings x WHERE x.room_id=r.id AND x.status<>'cancelled'
 AND x.arrival<:end AND x.departure>:start)
 AND NOT EXISTS(SELECT 1 FROM room_tasks t WHERE t.room_id=r.id AND t.kind='maintenance'
 AND t.status IN ('planned','in_progress') AND t.planned_on>=:start AND t.planned_on<:end)
 AND NOT EXISTS(SELECT 1 FROM generate_series(CAST(:start AS timestamp),
 CAST(:end AS date)-1,interval '1 day') d
 WHERE NOT EXISTS(SELECT 1 FROM seasons s JOIN tariffs t ON t.season_id=s.id
 WHERE d::date>=s.starts_on AND d::date<s.ends_on AND t.category_id=r.category_id))
 ORDER BY b.name,r.number"""),
 "occupancy": ("Загрузка и доходность номерного фонда", """
 WITH room_stats AS (
 SELECT r.id,c.name AS category,
 coalesce(sum(greatest(0,least(b.departure,:end)-greatest(b.arrival,:start)))
 FILTER (WHERE b.id IS NOT NULL),0) AS nights,
 coalesce(sum(b.accommodation_price*(least(b.departure,:end)-greatest(b.arrival,:start))
 / (b.departure-b.arrival)),0) AS revenue
 FROM rooms r JOIN room_categories c ON c.id=r.category_id
 LEFT JOIN bookings b ON b.room_id=r.id AND b.status IN ('checked_in','completed')
 AND b.arrival<:end AND b.departure>:start
 GROUP BY r.id,c.name)
 SELECT category AS "Категория", count(*) AS "Номеров",sum(nights) AS "Занятых ночей",
 round(100.0*sum(nights)/nullif(count(*)*(CAST(:end AS date)-CAST(:start AS date)),0),2) AS "Загрузка, %",
 round(sum(revenue)/nullif(sum(nights),0),2) AS "ADR, ₽",
 round(sum(revenue)/nullif(count(*)*(CAST(:end AS date)-CAST(:start AS date)),0),2) AS "RevPAR, ₽"
 FROM room_stats GROUP BY category ORDER BY category"""),
 "services": ("Выручка по видам услуг (начисленная)", """
 SELECT sv.name AS "Услуга",sum(ps.quantity) AS "Количество",
 round(sum(ps.quantity*ps.unit_price),2) AS "Выручка, ₽"
 FROM provided_services ps JOIN services sv ON sv.id=ps.service_id
 JOIN stays s ON s.id=ps.stay_id
 WHERE ps.provided_on>=:start AND ps.provided_on<:end
 GROUP BY sv.id,sv.name HAVING sum(ps.quantity)>0 ORDER BY 3 DESC"""),
 "returning": ("Повторно обращающиеся гости", """
 SELECT g.id AS "ID",concat_ws(' ',g.last_name,g.first_name,g.patronymic) AS "Гость",
 count(*) AS "Проживаний",max(s.check_in) AS "Последний визит"
 FROM guests g JOIN bookings b ON b.guest_id=g.id JOIN stays s ON s.booking_id=b.id
 WHERE s.check_in>=:start AND s.check_in<:end
 GROUP BY g.id HAVING count(*)>=:min_visits ORDER BY 3 DESC,2"""),
 "payments": ("Поступления по способам оплаты", """
 SELECT CASE p.method WHEN 'cash' THEN 'Наличные' WHEN 'card' THEN 'Карта'
 ELSE 'Перевод' END AS "Способ",count(*) AS "Платежей",sum(p.amount) AS "Сумма, ₽"
 FROM payments p JOIN invoices i ON i.id=p.invoice_id JOIN stays s ON s.id=i.stay_id
 WHERE p.paid_at>=:start AND p.paid_at<:end GROUP BY p.method ORDER BY 3 DESC"""),
 "debts": ("Задолженность по счетам", """
 SELECT i.id AS "Счёт",concat_ws(' ',g.last_name,g.first_name) AS "Гость",
 v.total AS "Начислено, ₽",v.paid AS "Оплачено, ₽",v.balance AS "Остаток, ₽"
 FROM invoice_balances v JOIN invoices i ON i.id=v.id
 JOIN stays s ON s.id=i.stay_id JOIN bookings b ON b.id=s.booking_id
 JOIN guests g ON g.id=b.guest_id
 WHERE i.issued_at>=:start AND i.issued_at<:end AND v.balance>0 ORDER BY v.balance DESC"""),
}

def run_report(session, key, params):
    title, query = REPORTS[key]
    result = session.execute(text(query), params)
    return title, list(result.keys()), [tuple(row) for row in result]
