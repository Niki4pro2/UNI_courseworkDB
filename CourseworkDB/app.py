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

