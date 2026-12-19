import argparse
import getpass
import random
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal

from faker import Faker
from sqlalchemy import select, func
from werkzeug.security import generate_password_hash
from db import Session, init_models, actor

def create_user(role, username):
    password=getpass.getpass("Пароль (не менее 10 символов): ")
    repeat=getpass.getpass("Повторите пароль: ")
    if len(password)<10 or password!=repeat:
        raise SystemExit("Пароли не совпадают или слишком короткие.")
    m=init_models()["app_users"]
    with Session.begin() as s:
        if s.scalar(select(m).where(m.username==username)):
            raise SystemExit("Пользователь уже существует.")
        s.add(m(username=username,password_hash=generate_password_hash(password,method="scrypt"),role=role))
    print("Учётная запись создана.")

def seed():
    """Воспроизводимые синтетические данные для пустой предметной БД."""
    random.seed(14)
    Faker.seed(14)
    fake=Faker("ru_RU")
    m=init_models()
    with Session.begin() as s:
        if s.scalar(select(func.count()).select_from(m["bookings"])) or s.scalar(select(func.count()).select_from(m["rooms"])):
            raise SystemExit("Генератор предназначен для пустой базы; существующие записи не удаляются.")
        actor(s,"seed")
        def add(table,**kwargs):
            obj=m[table](**kwargs)
            s.add(obj); s.flush()
            return obj
        buildings=[add("buildings",name=f"Корпус {letter}",address=f"г. Белгород, ул. Гостиничная, {i+1}") for i,letter in enumerate("АБВ")]
        categories=[add("room_categories",name=name,capacity=cap,description=description) for name,cap,description in [
            ("Стандарт",2,"Однокомнатный номер"),("Комфорт",3,"Улучшенный номер"),("Семейный",4,"Две комнаты"),("Люкс",2,"Номер повышенной комфортности")]]
        rooms=[add("rooms",building_id=building.id,category_id=categories[j%4].id,
                   number=str(100+j),floor=1+j//10,active=True) for building in buildings for j in range(40)]
        today=date.today()
        seasons=[]
        for year in range(today.year-2,today.year+3):
            for name,start,end,mult in [
                ("Низкий сезон",date(year,1,1),date(year,6,1),1),
                ("Летний сезон",date(year,6,1),date(year,9,1),Decimal("1.3")),
                ("Осенне-зимний сезон",date(year,9,1),date(year+1,1,1),Decimal("1.1"))]:
                season=add("seasons",name=f"{name} {year}",starts_on=start,ends_on=end)
                for c,base in zip(categories,(2800,3800,4900,7400)):
                    add("tariffs",category_id=c.id,season_id=season.id,price=Decimal(base)*mult)
                seasons.append(season)
        services=[add("services",name=name,price=price,description=description) for name,price,description in [
            ("Завтрак",650,"Порция"),("Парковка",400,"За сутки"),("Прачечная",500,"Одна загрузка"),
            ("Трансфер",1800,"Одна поездка"),("СПА",2200,"Одно посещение"),("Дополнительная кровать",800,"За сутки")]]
        employees=[add("employees",full_name=fake.name(),position=random.choice(["Горничная","Техник","Администратор стойки"]),
                       phone=fake.phone_number()[:40]) for _ in range(24)]
        guests=[]
        for i in range(1200):
            guest=add("guests",last_name=fake.last_name(),first_name=fake.first_name(),
                      patronymic=None,phone=f"+7 900 {i//10000:03d} {i//100%100:02d}-{i%100:02d}",
                      email=f"guest{i+1}@example.test")
            guests.append(guest)
            add("guest_documents",guest_id=guest.id,kind="Тестовый паспорт",series="DEMO",
                number=f"{i+1:06d}",issued_on=today-timedelta(days=365*5+i%1000))
        def historic_stamp(day):
            return datetime.combine(day,datetime.min.time(),tzinfo=timezone.utc)+timedelta(hours=12)
        for i in range(1200):
            room=rooms[i%120]
            arrival=today-timedelta(days=300)+(timedelta(days=(i//120)*28+i%5))
            departure=arrival+timedelta(days=random.randint(2,7))
            booking=add("bookings",guest_id=guests[i%1000].id,room_id=room.id,
                        arrival=arrival,departure=departure,guest_count=random.randint(1,2),status="checked_in",
                        created_at=historic_stamp(arrival-timedelta(days=7)))
            stay=add("stays",booking_id=booking.id,check_in=arrival)
            service=random.choice(services)
            add("provided_services",stay_id=stay.id,service_id=service.id,provided_on=arrival,quantity=random.randint(1,3))
            invoice=add("invoices",stay_id=stay.id,issued_at=historic_stamp(arrival))
            total=s.scalar(select(func.invoice_total(invoice.id)))
            add("payments",invoice_id=invoice.id,amount=total,method=random.choice(["card","cash","transfer"]),
                paid_at=historic_stamp(departure))
            stay.check_out=departure
            booking.status="completed"
            s.flush()
            add("room_tasks",room_id=room.id,employee_id=random.choice(employees).id,kind="cleaning",
                planned_on=departure,status="done",notes="Уборка после выезда")
        # Несколько актуальных записей для демонстрации интерфейса.
        for i in range(12):
            arrival=today if i<6 else today+timedelta(days=2)
            add("bookings",guest_id=guests[1000+i].id,room_id=rooms[i].id,arrival=arrival,
                departure=arrival+timedelta(days=3),guest_count=2,status="reserved")
        for i in range(12,18):
            bk=add("bookings",guest_id=guests[1000+i].id,room_id=rooms[i].id,arrival=today-timedelta(days=1),
                departure=today+timedelta(days=1),guest_count=1,status="reserved")
            s.execute(select(func.check_in_guest(bk.id)))
        for i in range(18,24):
            add("room_tasks",room_id=rooms[i].id,employee_id=random.choice(employees).id,
                kind="maintenance",planned_on=today,notes="Плановое обслуживание",status="planned")
    print("Готово: 1200 исторических бронирований, проживаний, счетов, оплат, оказанных услуг и заданий; 120 номеров и 1200 гостей.")

if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    sub=parser.add_subparsers(dest="command",required=True)
    sub.add_parser("seed")
    user=sub.add_parser("create-user")
    user.add_argument("username")
    user.add_argument("role",choices=["admin","reception","analyst"])
    args=parser.parse_args()
    if args.command=="seed":
        seed()
    else:
        create_user(args.role,args.username)
