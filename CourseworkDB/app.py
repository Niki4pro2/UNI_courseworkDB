import csv
import io
import os
import secrets
from datetime import date, datetime, timedelta
from decimal import Decimal, InvalidOperation
from functools import wraps
from math import ceil

from flask import (Flask, abort, flash, g, redirect, render_template, request,
                   send_file, session as web_session, url_for)
from werkzeug.security import generate_password_hash, check_password_hash
from sqlalchemy import String, cast, func, or_, select, text
from sqlalchemy.exc import SQLAlchemyError
from openpyxl import Workbook

from db import Session, init_models, actor
from catalog import CATALOG, STATUSES, allowed
from reports import REPORTS, run_report
from backup import run_backup, backup_dir

app = Flask(__name__)
app.config.update(
    SECRET_KEY=os.getenv("SECRET_KEY") or secrets.token_hex(32),
    SESSION_COOKIE_HTTPONLY=True, SESSION_COOKIE_SAMESITE="Strict",
    MAX_CONTENT_LENGTH=4*1024*1024, PERMANENT_SESSION_LIFETIME=timedelta(hours=8),
)
MODELS = init_models()

def error_message(exc):
    if isinstance(exc, SQLAlchemyError):
        diag = getattr(getattr(exc,"orig",None),"diag",None)
        state = getattr(exc.orig,"sqlstate",None) if hasattr(exc,"orig") else None
        messages = {
            "23505":"Запись с такими уникальными значениями уже существует.",
            "23503":"Запись связана с другими данными. Удаление невозможно или выбранный объект отсутствует.",
            "23514":"Нарушено проверочное ограничение (проверьте значения полей).",
            "23P01":"Интервалы пересекаются: номер или сезон уже занят.",
            "23502":"Не заполнено обязательное поле.",
        }
        return messages.get(state, getattr(diag,"message_primary",None) or "Ошибка обращения к базе данных.")
    return str(exc)

@app.before_request
def before_request():
    g.db = Session()
    g.user = None
    if "csrf" not in web_session:
        web_session["csrf"] = secrets.token_hex(24)
    if request.method == "POST":
        if not secrets.compare_digest(request.form.get("csrf",""), web_session["csrf"]):
            abort(400, "Недействительный CSRF-токен.")
    uid = web_session.get("user_id")
    if uid:
        user = g.db.get(MODELS["app_users"], uid)
        if user and not user.blocked:
            g.user = user
            actor(g.db, user.username)
        else:
            web_session.pop("user_id",None)

@app.teardown_request
def close_request(exc):
    if getattr(g,"db",None):
        g.db.close()

@app.context_processor
def common():
    nav = {}
    if g.get("user"):
        for key,(title,_,__,group) in CATALOG.items():
            if allowed(g.user.role,key,"read"):
                nav.setdefault(group,[]).append((key,title))
    return dict(navigation=nav, csrf=web_session.get("csrf"), status_names=STATUSES,
                allowed=allowed, today=date.today().isoformat())

def login_required(view):
    @wraps(view)
    def wrapped(*args, **kwargs):
        if not g.user:
            return redirect(url_for("login"))
        return view(*args, **kwargs)
    return wrapped

def require_admin():
    if g.user.role != "admin":
        abort(403)

def check_access(table, action):
    if table not in CATALOG:
        abort(404)
    if not allowed(g.user.role,table,action):
        abort(403)

@app.route("/login", methods=["GET","POST"])
def login():
    if g.user:
        return redirect(url_for("dashboard"))
    if request.method == "POST":
        user = g.db.scalar(select(MODELS["app_users"]).where(
            MODELS["app_users"].username==request.form.get("username","").strip()))
        if user and not user.blocked and check_password_hash(user.password_hash,request.form.get("password","")):
            web_session.clear()
            web_session["user_id"] = user.id
            web_session.permanent = True
            return redirect(url_for("dashboard"))
        flash("Неверный логин или пароль либо учётная запись заблокирована.","error")
    return render_template("login.html")

@app.post("/logout")
@login_required
def logout():
    web_session.clear()
    return redirect(url_for("login"))

@app.route("/password",methods=["GET","POST"])
@login_required
def change_password():
    if request.method=="POST":
        old,new,repeat = [request.form.get(k,"") for k in ("old","new","repeat")]
        if not check_password_hash(g.user.password_hash,old):
            flash("Текущий пароль неверен.","error")
        elif len(new)<10 or new!=repeat:
            flash("Минимум 10 символов, пароли должны совпадать.","error")
        else:
            g.user.password_hash=generate_password_hash(new,method="scrypt")
            g.db.commit()
            flash("Пароль изменён.","success")
            return redirect(url_for("dashboard"))
    return render_template("password.html")

@app.route("/")
@login_required
def dashboard():
    result = g.db.execute(text("""
 SELECT (SELECT count(*) FROM rooms WHERE active) AS rooms,
 (SELECT count(*) FROM bookings WHERE status IN ('reserved','checked_in')
 AND arrival<=CURRENT_DATE AND departure>CURRENT_DATE) AS occupied,
 (SELECT count(*) FROM bookings WHERE status='reserved' AND arrival=CURRENT_DATE) AS arrivals,
 (SELECT count(*) FROM bookings WHERE status='checked_in' AND departure<=CURRENT_DATE) AS departures,
 (SELECT count(*) FROM room_tasks WHERE status IN ('planned','in_progress') AND planned_on<=CURRENT_DATE) AS tasks,
 (SELECT coalesce(sum(amount),0) FROM payments WHERE paid_at::date=CURRENT_DATE) AS revenue
 """)).mappings().one()
    return render_template("dashboard.html", stats=result)

# Строковые обозначения внешних ключей вместо неинформативных номеров ID.
def label(obj, table):
    if table == "guests":
        return f"{obj.last_name} {obj.first_name} {obj.patronymic or ''}".strip()
    if table == "rooms":
        return f"№ {obj.number} · корпус {obj.building_id} · ID {obj.id}"
    if hasattr(obj,"name"):
        return obj.name
    if hasattr(obj,"full_name"):
        return obj.full_name
    if table=="bookings":
        return f"Бронь №{obj.id} · {obj.arrival:%d.%m.%Y} — {obj.departure:%d.%m.%Y}"
    return f"№ {obj.id}"

def label_expression(model, table):
    if table=="guests":
        return func.concat_ws(" ",model.last_name,model.first_name,model.patronymic)
    if table=="rooms":
        return func.concat("№ ",model.number," · корпус ",model.building_id)
    if hasattr(model,"name"):
        return model.name
    if hasattr(model,"full_name"):
        return model.full_name
    return cast(model.id,String)

def ref_options(field, creation=False):
    m = MODELS[field.ref]
    stmt = select(m)
    if creation and field.ref=="stays":
        stmt=stmt.where(m.check_out.is_(None))
    if creation and field.ref=="rooms":
        stmt=stmt.where(m.active.is_(True))
    return [(x.id,label(x,field.ref)) for x in g.db.scalars(stmt.order_by(m.id)).all()]

def show_value(value, field, refs):
    if value is None:
        return "—"
    if field.kind=="ref":
        return refs.get(field.ref,{}).get(value,f"№ {value}")
    if field.kind=="choice":
        return STATUSES.get(value,value)
    if isinstance(value,bool):
        return "Да" if value else "Нет"
    if isinstance(value,datetime):
        return value.strftime("%d.%m.%Y %H:%M")
    if isinstance(value,date):
        return value.strftime("%d.%m.%Y")
    if isinstance(value,Decimal):
        return f"{value:,.2f}".replace(","," ").replace(".",",")
    return str(value)

@app.route("/data/<table>")
@login_required
def records(table):
    check_access(table,"read")
    m=MODELS[table]
    title,editable,other,_group=CATALOG[table]
    fields=editable+other
    q=request.args.get("q","").strip()[:150]
    conditions=[]
    if q:
        pattern="%"+q.replace("\\","\\\\").replace("%","\\%").replace("_","\\_")+"%"
        expressions=[cast(m.id,String).ilike(pattern,escape="\\")]
        for field in fields:
            column=getattr(m,field.name)
            if field.kind=="ref":
                target=MODELS[field.ref]
                expressions.append(column.in_(select(target.id).where(label_expression(target,field.ref).ilike(pattern,escape="\\"))))
            else:
                expressions.append(cast(column,String).ilike(pattern,escape="\\"))
                if field.kind=="choice":
                    matches=[key for key in field.choices if q.casefold() in STATUSES.get(key,key).casefold()]
                    if matches:
                        expressions.append(column.in_(matches))
        conditions.append(or_(*expressions))
    filterable={f.name:f for f in fields if f.kind in ("choice","ref","bool")}
    filter_by=request.args.get("filter_by","")
    filter_value=request.args.get("filter_value","")
    if filter_by in filterable and filter_value!="":
        try:
            fld=filterable[filter_by]
            value=int(filter_value) if fld.kind=="ref" else (filter_value=="true" if fld.kind=="bool" else filter_value)
            conditions.append(getattr(m,filter_by)==value)
        except ValueError:
            abort(400)
    sort=request.args.get("sort","id")
    if sort not in {"id",*[f.name for f in fields]}:
        sort="id"
    direction="asc" if request.args.get("direction")=="asc" else "desc"
    column=getattr(m,sort)
    total=g.db.scalar(select(func.count()).select_from(m).where(*conditions))
    pages=max(1,ceil(total/20))
    page=max(1,min(pages,request.args.get("page",1,type=int)))
    rows=g.db.scalars(select(m).where(*conditions).order_by(
        column.asc() if direction=="asc" else column.desc(),m.id.desc()).offset((page-1)*20).limit(20)).all()
    refs={}
    for field in fields:
        if field.kind=="ref":
            ids={getattr(obj,field.name) for obj in rows if getattr(obj,field.name) is not None}
            target=MODELS[field.ref]
            refs.setdefault(field.ref,{}).update({x.id:label(x,field.ref) for x in
                 g.db.scalars(select(target).where(target.id.in_(ids))).all()})
    filter_options={}
    for key,fld in filterable.items():
        filter_options[key]=ref_options(fld) if fld.kind=="ref" else (
            [("true","Да"),("false","Нет")] if fld.kind=="bool" else [(x,STATUSES.get(x,x)) for x in fld.choices])
    balances={}
    if table=="invoices" and rows:
        result=g.db.execute(text("SELECT * FROM invoice_balances WHERE id=ANY(:ids)"),{"ids":[x.id for x in rows]})
        balances={x.id:x for x in result}
    return render_template("records.html",table=table,title=title,fields=fields,rows=rows,
        refs=refs,show_value=show_value,q=q,sort=sort,direction=direction,page=page,pages=pages,
        total=total,filterable=filterable,filter_options=filter_options,filter_by=filter_by,
        filter_value=filter_value,balances=balances)

def parse_field(field,value,model):
    value=value.strip()
    if field.kind=="bool":
        return value=="true"
    if not value:
        if field.required:
            raise ValueError(f'Заполните поле «{field.label}».')
        col=model.__table__.c[field.name]
        return None if col.nullable else ""
    if field.kind in ("ref","int"):
        return int(value)
    if field.kind=="money":
        v=Decimal(value.replace(",","."))
        if not v.is_finite() or v<=0:
            raise ValueError(f'«{field.label}»: введите положительную сумму.')
        return v.quantize(Decimal("0.01"))
    if field.kind=="date":
        return date.fromisoformat(value)
    if field.kind=="choice" and value not in field.choices:
        raise ValueError(f'Недопустимое значение «{field.label}».')
    if field.kind=="email" and ("@" not in value or "." not in value.split("@")[-1]):
        raise ValueError("Проверьте адрес электронной почты.")
    length=getattr(model.__table__.c[field.name].type,"length",None)
    if length and len(value)>length:
        raise ValueError(f'«{field.label}»: не более {length} символов.')
    return value

@app.route("/data/<table>/new", methods=["GET","POST"])
@app.route("/data/<table>/<int:record_id>/edit", methods=["GET","POST"])
@login_required
def edit_record(table, record_id=None):
    action="edit" if record_id else "create"
    check_access(table,action)
    m=MODELS[table]
    title,fields,_,_group=CATALOG[table]
    obj=g.db.get(m,record_id) if record_id else None
    if record_id and not obj:
        abort(404)
    if table=="bookings" and obj and obj.status!="reserved":
        abort(400,"Изменять можно только ожидающую заселения бронь.")
    values={f.name:getattr(obj,f.name,"") if obj else "" for f in fields}
    if not obj:
        for fld in fields:
            if fld.kind=="bool":
                values[fld.name]="true"
            elif fld.name in ("arrival","provided_on","planned_on"):
                values[fld.name]=date.today()
            elif fld.name=="departure":
                values[fld.name]=date.today()+timedelta(days=1)
            elif fld.name in ("quantity","guest_count"):
                values[fld.name]=1
            if fld.kind=="ref" and request.args.get(fld.name,type=int):
                values[fld.name]=request.args.get(fld.name,type=int)
    if request.method=="POST":
        values={fld.name:request.form.get(fld.name,"") for fld in fields}
        try:
            data={fld.name:parse_field(fld,values[fld.name],m) for fld in fields}
            if table=="bookings" and data["arrival"]<date.today():
                raise ValueError("Дата заезда не может быть в прошлом.")
            if table=="guest_documents" and data["issued_on"]>date.today():
                raise ValueError("Дата выдачи документа не может быть в будущем.")
            if obj:
                for key,value in data.items():
                    setattr(obj,key,value)
            else:
                g.db.add(m(**data))
            g.db.commit()
            flash("Запись сохранена.","success")
            return redirect(url_for("records",table=table))
        except (ValueError,InvalidOperation,SQLAlchemyError) as exc:
            g.db.rollback()
            flash(error_message(exc),"error")
    options={f.name:ref_options(f,creation=(not obj and table=="provided_services")) for f in fields if f.kind=="ref"}
    return render_template("form.html",title=title,table=table,fields=fields,values=values,
                           options=options,record_id=record_id)

@app.post("/data/<table>/<int:record_id>/delete")
@login_required
def delete_record(table,record_id):
    check_access(table,"delete")
    obj=g.db.get(MODELS[table],record_id)
    if obj is None:
        abort(404)
    try:
        if table=="bookings" and obj.status not in {"reserved","cancelled"}:
            raise ValueError("Нельзя удалять бронь, по которой началось проживание.")
        g.db.delete(obj)
        g.db.commit()
        flash("Запись удалена.","success")
    except (ValueError,SQLAlchemyError) as exc:
        g.db.rollback()
        flash(error_message(exc),"error")
    return redirect(url_for("records",table=table))

@app.post("/bookings/<int:record_id>/<action>")
@login_required
def booking_action(record_id,action):
    check_access("bookings","edit")
    try:
        if action in ("checkin","checkout"):
            fn=func.check_in_guest if action=="checkin" else func.check_out_guest
            result=g.db.scalar(select(fn(record_id)))
            g.db.commit()
            flash(f"Операция выполнена. {'Проживание' if action=='checkin' else 'Счёт'} №{result}.","success")
        elif action=="cancel":
            obj=g.db.get(MODELS["bookings"],record_id,with_for_update=True)
            if not obj or obj.status!="reserved":
                raise ValueError("Отменить можно только ожидающее заселения бронирование.")
            obj.status="cancelled"
            g.db.commit()
            flash("Бронирование отменено.","success")
        else:
            abort(404)
    except (ValueError,SQLAlchemyError) as exc:
        g.db.rollback()
        flash(error_message(exc),"error")
    return redirect(url_for("records",table="bookings"))

