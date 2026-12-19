"""Idempotent seed data for EXIR Tasks (8 departments, 15 users, workflows, routing graphs, work items, chat messages)."""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from auth_store import hash_password
from config import DB_PATH
from db import db_session, init_db, utc_now_iso
from exir_client import FALLBACK_RECORDS
from jalali_util import jalali_to_iso


def _iso_offset(hours: int) -> str:
    return (datetime.now(timezone.utc) + timedelta(hours=hours)).strftime("%Y-%m-%dT%H:%M:%SZ")


def _node(
    step_key: str,
    role_type: str,
    label_fa: str,
    user_id: int | None = None,
    user_name: str | None = None,
    *,
    enabled: bool = True,
    optional: bool = False,
    can_set_priority: bool = False,
    can_set_deadline: bool = False,
    can_assign_executor: bool = False,
) -> dict[str, Any]:
    return {
        "step_key": step_key,
        "role_type": role_type,
        "label_fa": label_fa,
        "user_id": user_id,
        "user_name": user_name,
        "enabled": enabled,
        "optional": optional,
        "can_set_priority": can_set_priority,
        "can_set_deadline": can_set_deadline,
        "can_assign_executor": can_assign_executor,
    }


def seed_if_empty(db_path: Path | str | None = None) -> bool:
    """Seed EXIR departments, users, workflows, routing graphs, work items, recurring templates, and sample chats.

    Returns True if seeding was performed, False if data already existed.
    """
    target = init_db(db_path or DB_PATH)
    with db_session(target) as conn:
        count_row = conn.execute("SELECT COUNT(*) AS c FROM departments").fetchone()
        if count_row and count_row["c"] > 0:
            return False

        now = utc_now_iso()

        # 1. Exact 8 EXIR Departments (manager_user_id set right after users are inserted)
        departments_spec = [
            ("FIN", "مالی و خزانه", "خزانه‌داری، چک‌ها، مغایرت بانکی و بستن حساب‌ها", "#2563EB", "landmark", 24, "nowroozi"),
            ("HYB", "فروش هیبرید", "فروش آنلاین، اینستاگرام، کمپین‌ها و مغایرت فاکتور هیبرید", "#7C3AED", "shopping-bag", 36, "rahnama"),
            ("B2B", "فروش B2B و صادرات", "سفارشات عمده راهکاران، اعتبارسنجی مشتریان و صادرات", "#0891B2", "briefcase", 48, "rahnama"),
            ("MKT", "فروش آنلاین و مارکتینگ", "کمپین‌های دیجیتال، قیف فروش آنلاین و تحلیل بازاریابی", "#EC4899", "megaphone", 36, "rahnama"),
            ("COL", "مرکز عملیات وصول", "پیگیری مطالبات معوق، چک‌های برگشتی و تقسیط مشتریان", "#DC2626", "phone-call", 24, "maryam.col"),
            ("MRP", "تولید و MRP", "برنامه‌ریزی تولید، کسری مواد اولیه و بسته‌بندی", "#D97706", "factory", 36, "amir.mrp"),
            ("AI", "تیم هوش مصنوعی", "توسعه مدل‌های هوش مصنوعی، اتوماسیون و داشبوردهای تحلیلی", "#0D6E6E", "cpu", 48, "s.mazaheri"),
            ("HR", "تیم منابع انسانی", "امور پرسنلی، قراردادها، تاییدیه‌های اداری و ارزیابی عملکرد", "#DB2777", "users", 48, "saberi"),
        ]
        dept_ids: dict[str, int] = {}
        dept_names: dict[str, str] = {}
        for key, name_fa, desc, color, icon, sla_h, _mgr_u in departments_spec:
            cur = conn.execute(
                """
                INSERT INTO departments (key, name_fa, description, color, icon, sla_default_hours, manager_user_id, created_at)
                VALUES (?, ?, ?, ?, ?, ?, NULL, ?)
                """,
                (key, name_fa, desc, color, icon, sla_h, now),
            )
            dept_ids[key] = int(cur.lastrowid)
            dept_names[key] = name_fa

        # 2. Users (admin/admin123, all others exir1234)
        admin_hash = hash_password("admin123")
        staff_hash = hash_password("exir1234")
        users_spec = [
            ("admin", "مدیر سیستم اکسیر", "admin@exir.ir", "admin", "FIN", "#1E293B", admin_hash),
            ("ceo", "مهندس علیرضا مناف‌زاده", "ceo@exir.ir", "executive", None, "#0F172A", staff_hash),
            # Department managers
            ("saberi", "آقای صابری", "saberi@exir.ir", "dept_manager", "HR", "#DB2777", staff_hash),
            ("rahnama", "آقای رهنما", "rahnama@exir.ir", "dept_manager", "HYB", "#7C3AED", staff_hash),
            ("nowroozi", "آقای نوروزی", "nowroozi@exir.ir", "dept_manager", "FIN", "#2563EB", staff_hash),
            ("s.mazaheri", "خانم مظاهری", "s.mazaheri@exir.ir", "dept_manager", "AI", "#0D6E6E", staff_hash),
            ("maryam.col", "مریم کریمی", "maryam.karimi@exir.ir", "dept_manager", "COL", "#DC2626", staff_hash),
            ("amir.mrp", "امیرحسین مرادی", "amir.moradi@exir.ir", "dept_manager", "MRP", "#D97706", staff_hash),
            # Team members
            ("ali.ai", "علی محمدی", "ali.mohammadi@exir.ir", "member", "AI", "#0F766E", staff_hash),
            ("sara.ai", "سارا حسینی", "sara.hosseini@exir.ir", "member", "AI", "#14B8A6", staff_hash),
            ("niloofar.hyb", "نیلوفر رضایی", "niloofar.rezaei@exir.ir", "member", "HYB", "#8B5CF6", staff_hash),
            ("omid.b2b", "امید کاظمی", "omid.kazemi@exir.ir", "member", "B2B", "#0891B2", staff_hash),
            ("mina.mkt", "مینا فرهادی", "mina.farhadi@exir.ir", "member", "MKT", "#EC4899", staff_hash),
            ("reza.fin", "رضا بهرامی", "reza.bahrami@exir.ir", "member", "FIN", "#3B82F6", staff_hash),
            ("hamed.hr", "حامد کریمی", "hamed.karimi@exir.ir", "member", "HR", "#F43F5E", staff_hash),
        ]
        user_ids: dict[str, int] = {}
        user_names: dict[str, str] = {}
        for uname, fname, email, role, dkey, acolor, phash in users_spec:
            did = dept_ids[dkey] if dkey else None
            cur = conn.execute(
                """
                INSERT INTO users (username, full_name, email, role, department_id, avatar_color, password_hash, auth_source, is_active, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, 'local', 1, ?, ?)
                """,
                (uname, fname, email, role, did, acolor, phash, now, now),
            )
            user_ids[uname] = int(cur.lastrowid)
            user_names[uname] = fname

        # Link manager_user_id on all 8 departments
        for key, _name_fa, _desc, _color, _icon, _sla_h, mgr_u in departments_spec:
            conn.execute(
                "UPDATE departments SET manager_user_id = ? WHERE id = ?",
                (user_ids[mgr_u], dept_ids[key]),
            )

        # 3. Workflows for ALL 8 departments in exact column order:
        # 0: todo (ثبت شده), 1: approval (در انتظار تایید و ارجاع), 2: in_progress (در حال انجام), 3: done (تکمیل شده)
        workflow_ids: dict[str, int] = {}
        status_map: dict[str, dict[str, int]] = {}

        standard_statuses: list[tuple[str, str, str, str, int | None, int, int]] = [
            ("todo", "ثبت شده", "todo", "#64748B", None, 1, 0),
            ("approval", "در انتظار تایید و ارجاع", "approval", "#D97706", 6, 0, 0),
            ("in_progress", "در حال انجام", "in_progress", "#2563EB", 6, 0, 0),
            ("done", "تکمیل شده", "done", "#16A34A", None, 0, 1),
        ]

        for dkey, did in dept_ids.items():
            wf_cur = conn.execute(
                "INSERT INTO workflows (department_id, name_fa, is_default) VALUES (?, ?, 1)",
                (did, f"گردش کار {dept_names[dkey]}"),
            )
            wf_id = int(wf_cur.lastrowid)
            workflow_ids[dkey] = wf_id
            status_map[dkey] = {}

            for pos, (skey, sname, cat, color, wip, is_init, is_fin) in enumerate(standard_statuses):
                scur = conn.execute(
                    """
                    INSERT INTO workflow_statuses (workflow_id, key, name_fa, category, color, wip_limit, position, is_initial, is_final)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (wf_id, skey, sname, cat, color, wip, pos, is_init, is_fin),
                )
                status_map[dkey][skey] = int(scur.lastrowid)

            st = status_map[dkey]
            transitions = [
                (st["todo"], st["approval"], "ارسال برای تایید و ارجاع", None, 0, 0),
                (st["approval"], st["in_progress"], "تایید و ارجاع به انجام‌دهنده", "dept_manager", 1, 0),
                (st["approval"], st["todo"], "برگشت به ثبت شده", "dept_manager", 0, 1),
                (st["in_progress"], st["done"], "تکمیل و بستن کار", None, 0, 0),
                (st["in_progress"], st["approval"], "ارسال مجدد برای تایید", None, 0, 1),
                (st["done"], st["in_progress"], "بازگشایی مجدد", "dept_manager", 0, 1),
            ]
            for f_id, t_id, tname, req_role, req_app, req_cmt in transitions:
                conn.execute(
                    """
                    INSERT INTO workflow_transitions (workflow_id, from_status_id, to_status_id, name_fa, required_role, requires_approval, requires_comment)
                    VALUES (?, ?, ?, ?, ?, ?, ?)
                    """,
                    (wf_id, f_id, t_id, tname, req_role, req_app, req_cmt),
                )

        # 4. Seed Routing Graphs (Default per-dept + Cross-dept Sales -> AI)
        hr_nodes = [
            _node("request", "requester", "درخواست‌کننده"),
            _node("approve_target", "approve_target", "تایید آقای صابری", user_ids["saberi"], user_names["saberi"], can_set_deadline=True, can_assign_executor=True),
            _node("execute", "execute", "انجام‌دهنده تیم منابع انسانی"),
        ]
        fin_nodes = [
            _node("request", "requester", "درخواست‌کننده"),
            _node("approve_target", "approve_target", "تایید آقای نوروزی", user_ids["nowroozi"], user_names["nowroozi"], can_set_deadline=True, can_assign_executor=True),
            _node("execute", "execute", "انجام‌دهنده تیم مالی"),
        ]
        sales_nodes = [
            _node("request", "requester", "درخواست‌کننده"),
            _node("approve_target", "approve_target", "تایید آقای رهنما", user_ids["rahnama"], user_names["rahnama"], can_set_priority=True, can_set_deadline=True, can_assign_executor=True),
            _node("execute", "execute", "انجام‌دهنده تیم فروش"),
        ]
        col_nodes = [
            _node("request", "requester", "درخواست‌کننده"),
            _node("approve_target", "approve_target", "تایید مریم کریمی", user_ids["maryam.col"], user_names["maryam.col"], can_set_priority=True, can_set_deadline=True, can_assign_executor=True),
            _node("execute", "execute", "انجام‌دهنده وصول"),
        ]
        mrp_nodes = [
            _node("request", "requester", "درخواست‌کننده"),
            _node("approve_target", "approve_target", "تایید امیرحسین مرادی", user_ids["amir.mrp"], user_names["amir.mrp"], can_set_priority=True, can_set_deadline=True, can_assign_executor=True),
            _node("execute", "execute", "انجام‌دهنده تولید و MRP"),
        ]
        ai_default_nodes = [
            _node("request", "requester", "درخواست‌کننده"),
            _node("approve_intermediate", "approve_intermediate", "تایید آقای صابری", user_ids["saberi"], user_names["saberi"], enabled=True, optional=True),
            _node("approve_target", "approve_target", "تایید خانم مظاهری", user_ids["s.mazaheri"], user_names["s.mazaheri"], can_set_deadline=True, can_assign_executor=True),
            _node("execute", "execute", "انجام‌دهنده تیم AI"),
        ]

        default_graphs = [
            ("مسیر پیش‌فرض منابع انسانی", None, dept_ids["HR"], hr_nodes),
            ("مسیر پیش‌فرض مالی و خزانه", None, dept_ids["FIN"], fin_nodes),
            ("مسیر پیش‌فرض فروش هیبرید", None, dept_ids["HYB"], sales_nodes),
            ("مسیر پیش‌فرض فروش B2B و صادرات", None, dept_ids["B2B"], sales_nodes),
            ("مسیر پیش‌فرض فروش آنلاین و مارکتینگ", None, dept_ids["MKT"], sales_nodes),
            ("مسیر پیش‌فرض مرکز عملیات وصول", None, dept_ids["COL"], col_nodes),
            ("مسیر پیش‌فرض تولید و MRP", None, dept_ids["MRP"], mrp_nodes),
            ("مسیر پیش‌فرض تیم هوش مصنوعی (AI)", None, dept_ids["AI"], ai_default_nodes),
        ]
        for gname, src_id, tgt_id, nodes in default_graphs:
            conn.execute(
                """
                INSERT INTO routing_graphs (name_fa, source_department_id, target_department_id, nodes_json, is_active, updated_at)
                VALUES (?, ?, ?, ?, 1, ?)
                """,
                (gname, src_id, tgt_id, json.dumps(nodes, ensure_ascii=False), now),
            )

        # Cross-department Sales (HYB / B2B / MKT) -> AI routing graphs
        sales_to_ai_nodes = [
            _node("request", "requester", "کارشناس فروش"),
            _node("approve_source", "approve_source", "تایید آقای رهنما (مدیر فروش)", user_ids["rahnama"], user_names["rahnama"], can_set_priority=True),
            _node("approve_intermediate", "approve_intermediate", "تایید آقای صابری (اداری)", user_ids["saberi"], user_names["saberi"], enabled=True, optional=True),
            _node("approve_target", "approve_target", "تایید خانم مظاهری (مدیر AI)", user_ids["s.mazaheri"], user_names["s.mazaheri"], can_set_deadline=True, can_assign_executor=True),
            _node("execute", "execute", "عضو تیم AI"),
        ]
        for src_key in ("HYB", "B2B", "MKT"):
            conn.execute(
                """
                INSERT INTO routing_graphs (name_fa, source_department_id, target_department_id, nodes_json, is_active, updated_at)
                VALUES (?, ?, ?, ?, 1, ?)
                """,
                (
                    f"مسیر ارجاع {dept_names[src_key]} ← تیم هوش مصنوعی (AI)",
                    dept_ids[src_key],
                    dept_ids["AI"],
                    json.dumps(sales_to_ai_nodes, ensure_ascii=False),
                    now,
                ),
            )

        rec_by_id = {r["entity_id"]: r for r in FALLBACK_RECORDS}

        # 5. Seed Work Items across all 8 departments
        # Tuple format:
        # (key, dept, src_dept, status_key, item_type, parent_key, title, desc, priority,
        #  assignee_u, reporter_u, approver_u, route_nodes, route_idx,
        #  start_j, due_j, sla_h, sla_off_h, sla_status, approval_status, labels, ent_id, pos)
        items_spec: list[tuple[Any, ...]] = [
            # --- AI (including AI-101 from Sales HYB -> AI waiting for rahnama) ---
            (
                "AI-101", "AI", "HYB", "approval", "request", None,
                "ساخت داشبورد هوشمند پیش‌بینی ریزش مشتریان فروش هیبرید",
                "درخواست واحد فروش هیبرید برای تحلیل رفتار خرید مشتریان ۶ ماهه و هشدار خودکار ریزش قبل از از دست رفتن مشتری.",
                "high", None, "niloofar.hyb", "rahnama", sales_to_ai_nodes, 1,
                "1405/09/16", None, 48, 22, "ok", "pending", ["هوش مصنوعی", "فروش هیبرید"], "AI-MDL-405-12", 0,
            ),
            (
                "AI-102", "AI", "MKT", "approval", "task", None,
                "اتوماسیون تحلیل نرخ تبدیل کمپین یلدا در اینستاگرام",
                "تحلیل خودکار پیام‌های دایرکت و نرخ تبدیل سبد خرید برای گزارش روزانه تیم مارکتینگ.",
                "high", None, "mina.mkt", "s.mazaheri", sales_to_ai_nodes, 3,
                "1405/09/15", "1405/09/24", 36, 12, "ok", "pending", ["مارکتینگ", "AI"], "MKT-CMP-1405-09", 1,
            ),
            (
                "AI-103", "AI", "AI", "in_progress", "epic", None,
                "توسعه دستیار هوشمند پیگیری تسک‌ها و گزارش‌گیری مدیریتی",
                "اپیک اصلی طراحی موتور پردازش زبان فارسی و اتصال به دیتابیس اکسیر.",
                "critical", "ali.ai", "s.mazaheri", None, ai_default_nodes, 3,
                "1405/09/01", "1405/09/29", 72, 36, "ok", "approved", ["AI", "اپیک"], None, 2,
            ),
            (
                "AI-104", "AI", "AI", "in_progress", "task", "AI-103",
                "بهینه‌سازی استخراج تاریخ شمسی و موجودیت‌ها در دستیار AI",
                "پشتیبانی از عبارات فارسی مثل پنجشنبه، پایان ماه و نام مدیران دپارتمان‌ها.",
                "high", "sara.ai", "s.mazaheri", None, ai_default_nodes, 3,
                "1405/09/12", "1405/09/20", 36, 10, "ok", "approved", ["NLP", "شمسی"], None, 3,
            ),

            # --- FIN ---
            (
                "FIN-101", "FIN", "FIN", "in_progress", "epic", None,
                "بستن حساب‌های آذرماه ۱۴۰۵ و مغایرت‌گیری کامل بانک‌ها",
                "اپیک کلان بستن حساب‌های پایان آذر، کنترل چک‌های صیادی و رفع مغایرت شاپرک.",
                "critical", "reza.fin", "nowroozi", None, fin_nodes, 2,
                "1405/09/01", "1405/09/29", 72, 36, "ok", "approved", ["ماهانه", "مالی"], None, 0,
            ),
            (
                "FIN-102", "FIN", "FIN", "in_progress", "bug", "FIN-101",
                "پیگیری چک برگشتی صیادی ۴۰۵۸۹۱ — داروخانه دکتر راد",
                "چک ۳۸۵ میلیون ریالی بانک ملت به دلیل کسری موجودی برگشت خورده؛ هماهنگی فوری با واحد وصول.",
                "critical", "reza.fin", "admin", None, fin_nodes, 2,
                "1405/09/14", "1405/09/17", 24, -6, "breached", "approved", ["چک برگشتی", "فوری"], "CHQ-405891", 1,
            ),
            (
                "FIN-103", "FIN", "FIN", "approval", "approval", "FIN-101",
                "تایید سند اصلاحی مغایرت شاپرک بانک پاسارگاد (۱۴۵ م ریال)",
                "سند اصلاح کارمزد و تاخیر تسویه شاپرک آماده بررسی و تایید آقای نوروزی است.",
                "high", None, "reza.fin", "nowroozi", fin_nodes, 1,
                "1405/09/13", "1405/09/18", 24, 4, "warning", "pending", ["مغایرت بانکی"], "BNK-REC-140509-04", 2,
            ),
            (
                "FIN-104", "FIN", "FIN", "todo", "task", "FIN-101",
                "شناسایی واریزی نامشخص ۸۴ م ریال بانک صادرات",
                "استعلام از واحد وصول و تطبیق شماره کارت واریزکننده برای صدور سند دریافت.",
                "medium", None, "reza.fin", "nowroozi", fin_nodes, 1,
                "1405/09/15", "1405/09/20", 48, 28, "ok", "none", ["بانک صادرات"], "BNK-REC-140509-09", 3,
            ),
            (
                "FIN-105", "FIN", "FIN", "done", "task", "FIN-101",
                "تاییدیه مانده حساب تنخواه شعب و انبار مرکزی",
                "کلیه فاکتورهای تنخواه نیمه اول آذر دریافت و سند زده شد.",
                "low", "reza.fin", "nowroozi", None, fin_nodes, 2,
                "1405/09/05", "1405/09/14", 48, 12, "ok", "approved", ["تنخواه"], None, 4,
            ),

            # --- HYB ---
            (
                "HYB-101", "HYB", "HYB", "in_progress", "epic", None,
                "همگام‌سازی و کنترل فاکتورهای کمپین یلدا در تخته هیبرید",
                "بررسی مغایرت قیمت، تخفیف‌ها و مرجوعی‌های فروش آنلاین و اینستاگرام.",
                "high", "niloofar.hyb", "rahnama", None, sales_nodes, 2,
                "1405/09/10", "1405/09/28", 72, 40, "ok", "approved", ["کمپین یلدا", "هیبرید"], None, 0,
            ),
            (
                "HYB-102", "HYB", "HYB", "in_progress", "bug", "HYB-101",
                "اصلاح اختلاف تخفیف ۱۲.۵٪ فاکتور هیبرید HYB-90421",
                "در محاسبه تخفیف پلکانی دیجی‌استایل ۹۶ میلیون ریال اختلاف با سپیدار مشاهده شد.",
                "high", "niloofar.hyb", "rahnama", None, sales_nodes, 2,
                "1405/09/15", "1405/09/18", 24, 3, "warning", "approved", ["مغایرت فاکتور"], "HYB-INV-90421", 1,
            ),
            (
                "HYB-103", "HYB", "HYB", "approval", "request", "HYB-101",
                "تایید ثبت مرجوعی کلینیک زیبایی آوا (HYB-90455)",
                "۳ کارتن سرم ویتامین C عودت داده شده و نیاز به تایید مدیر جهت برگشت از فروش دارد.",
                "medium", None, "niloofar.hyb", "rahnama", sales_nodes, 1,
                "1405/09/16", "1405/09/19", 36, 18, "ok", "pending", ["مرجوعی"], "HYB-INV-90455", 2,
            ),

            # --- B2B ---
            (
                "B2B-101", "B2B", "B2B", "in_progress", "epic", None,
                "تحویل سفارشات عمده زمستانه و صادرات عراق",
                "مدیریت سفارشات راهکاران، تایید اعتبار و هماهنگی گمرکی.",
                "high", "omid.b2b", "rahnama", None, sales_nodes, 2,
                "1405/09/05", "1405/09/28", 72, 30, "ok", "approved", ["B2B", "صادرات"], None, 0,
            ),
            (
                "B2B-102", "B2B", "B2B", "approval", "approval", "B2B-101",
                "تایید سقف اعتبار سفارش راهکاران هایپراستار (۲.۸ میلیارد ریال)",
                "سفارش ۱۸ پالت ثبت شده و نیاز به تایید سقف اعتبار توسط آقای رهنما دارد.",
                "high", None, "omid.b2b", "rahnama", sales_nodes, 1,
                "1405/09/16", "1405/09/18", 24, 6, "warning", "pending", ["اعتبارسنجی", "راهکاران"], "B2B-ORD-7730", 1,
            ),
            (
                "B2B-103", "B2B", "B2B", "in_progress", "task", "B2B-101",
                "اخذ پلمپ گمرکی و گواهی استاندارد محموله اربیل (B2B-EXP-310)",
                "هماهنگی با ترخیص‌کار و ارسال پکینگ لیست نهایی.",
                "medium", "omid.b2b", "omid.b2b", None, sales_nodes, 2,
                "1405/09/14", "1405/09/22", 48, 32, "ok", "approved", ["صادرات", "گمرک"], "B2B-EXP-310", 2,
            ),

            # --- MKT ---
            (
                "MKT-101", "MKT", "MKT", "in_progress", "task", None,
                "اجرای کمپین ریتارگتینگ شب یلدا و بررسی نرخ تبدیل",
                "بازطراحی لندینگ پیج پکیج‌های هدیه و ارسال پیامک یادآوری سبد رهاشده.",
                "high", "mina.mkt", "rahnama", None, sales_nodes, 2,
                "1405/09/14", "1405/09/21", 36, 15, "ok", "approved", ["کمپین", "مارکتینگ"], "MKT-CMP-1405-09", 0,
            ),
            (
                "MKT-102", "MKT", "MKT", "todo", "task", None,
                "تولید محتوای ویدیویی معرفی سرم ویتامین C جدید",
                "هماهنگی با تیم طراحی و زمان‌بندی انتشار در اینستاگرام و وب‌سایت.",
                "medium", None, "mina.mkt", "rahnama", sales_nodes, 1,
                "1405/09/17", "1405/09/25", 48, 36, "ok", "none", ["محتوا", "اینستاگرام"], None, 1,
            ),

            # --- COL ---
            (
                "COL-101", "COL", "COL", "in_progress", "epic", None,
                "طرح تسویه مطالبات معوق بالای ۳۰ روز آذر ۱۴۰۵",
                "اولویت‌بندی پرونده‌های بحرانی وصول و اخذ چک تضمین یا برنامه تقسیط.",
                "critical", "maryam.col", "ceo", None, col_nodes, 2,
                "1405/09/01", "1405/09/30", 96, 48, "ok", "approved", ["وصول مطالبات"], None, 0,
            ),
            (
                "COL-102", "COL", "COL", "in_progress", "bug", "COL-101",
                "وصول فوری بدهی ۴۷ روزه پخش سلامت گستر تهران (۱.۴۲ م‌ت)",
                "قول پرداخت قبلی محقق نشده؛ ارسال اخطاریه حقوقی و تماس با مدیرعامل مشتری.",
                "critical", "maryam.col", "ceo", None, col_nodes, 2,
                "1405/09/10", "1405/09/16", 24, -10, "breached", "approved", ["بحرانی", "معوق"], "COL-CUST-1088", 1,
            ),
            (
                "COL-103", "COL", "COL", "approval", "approval", "COL-101",
                "تایید تقسیط دوماهه بدهی داروخانه مرکزی اصفهان (۴۹۰ م ریال)",
                "مشتری دو فقره چک صیادی برای دی و بهمن ارائه کرده؛ منتظر تایید مریم کریمی.",
                "high", None, "maryam.col", "maryam.col", col_nodes, 1,
                "1405/09/16", "1405/09/18", 24, 5, "warning", "pending", ["تقسیط"], "COL-CUST-1142", 2,
            ),
            (
                "COL-104", "COL", "COL", "done", "task", "COL-101",
                "پیگیری و وصول چک ۴۰۵۹۱۲ پخش آرایشی پارس",
                "تاییدیه صیادی دریافت و مشتری موجودی حساب را تامین کرد.",
                "medium", "maryam.col", "nowroozi", None, col_nodes, 2,
                "1405/09/12", "1405/09/15", 24, 15, "ok", "approved", ["صیادی"], "CHQ-405912", 3,
            ),

            # --- MRP ---
            (
                "MRP-101", "MRP", "MRP", "in_progress", "epic", None,
                "برنامه تولید بچ آذر و تامین مواد اولیه دی‌ماه ۱۴۰۵",
                "کنترل موجودی مواد موثره و ملزومات بسته‌بندی خطوط ۱ و ۲.",
                "critical", "amir.mrp", "ceo", None, mrp_nodes, 2,
                "1405/09/01", "1405/09/29", 72, 28, "ok", "approved", ["تولید", "MRP"], None, 0,
            ),
            (
                "MRP-102", "MRP", "MRP", "in_progress", "bug", "MRP-101",
                "رفع کسری فوری هیالورونیک اسید گرید آرایشی (خط ۲)",
                "موجودی به ۴.۵ کیلوگرم رسیده و تولید بچ آذر در معرض توقف است.",
                "critical", "amir.mrp", "amir.mrp", None, mrp_nodes, 2,
                "1405/09/15", "1405/09/17", 24, -4, "breached", "approved", ["کسری مواد", "بحرانی"], "MRP-MAT-204", 1,
            ),
            (
                "MRP-103", "MRP", "MRP", "approval", "request", "MRP-101",
                "درخواست خرید فوری پمپ و بطری ایرلس ۵۰ میل (۸,۵۰۰ عدد)",
                "پیش‌فاکتور پلاستیک‌سازی نوین دریافت شد؛ نیازمند تایید خرید.",
                "high", None, "amir.mrp", "amir.mrp", mrp_nodes, 1,
                "1405/09/16", "1405/09/20", 36, 14, "ok", "pending", ["بسته‌بندی"], "MRP-PKG-511", 2,
            ),
            (
                "MRP-104", "MRP", "MRP", "done", "task", "MRP-101",
                "تست پایداری بچ ۴۰۵-۰۹ کرم مرطوب‌کننده",
                "نتایج میکروبیولوژی و pH مورد تایید واحد کنترل کیفیت قرار گرفت.",
                "medium", "amir.mrp", "amir.mrp", None, mrp_nodes, 2,
                "1405/09/06", "1405/09/14", 48, 20, "ok", "approved", ["کنترل کیفیت"], None, 3,
            ),

            # --- HR ---
            (
                "HR-101", "HR", "HR", "approval", "approval", None,
                "تایید تمدید قرارداد فصلی ۶ نفر تیم عملیات و پشتیبانی",
                "فرم‌های ارزیابی عملکرد تکمیل شده و آماده تایید نهایی آقای صابری است.",
                "medium", None, "hamed.hr", "saberi", hr_nodes, 1,
                "1405/09/15", "1405/09/25", 72, 36, "ok", "pending", ["قراردادها"], "HR-CNT-1405-19", 0,
            ),
            (
                "HR-102", "HR", "HR", "in_progress", "task", None,
                "تهیه لیست پاداش عملکرد آذرماه تیم فروش هیبرید و وصول",
                "جمع‌آوری تارگت‌های محقق‌شده تا پایان ۲۸ آذر.",
                "medium", "hamed.hr", "saberi", None, hr_nodes, 2,
                "1405/09/16", "1405/09/29", 72, 50, "ok", "approved", ["پاداش", "حقوق"], None, 1,
            ),
            (
                "HR-103", "HR", "HR", "done", "task", None,
                "ثبت بیمه تکمیلی همکاران جدید واحد MRP و AI",
                "اسامی همکاران جدید در پرتال بیمه ثبت و کارت‌ها صادر شد.",
                "low", "hamed.hr", "amir.mrp", None, hr_nodes, 2,
                "1405/09/03", "1405/09/11", 72, 48, "ok", "approved", ["بیمه"], None, 2,
            ),
        ]

        item_ids: dict[str, int] = {}
        for row_spec in items_spec:
            (
                key, dkey, src_dkey, skey, itype, pkey, title, desc, prio,
                assignee_u, reporter_u, approver_u, route_nodes, route_idx,
                start_j, due_j, sla_h, sla_off_h, sla_st, app_st, labels, ent_id, pos,
            ) = row_spec

            did = dept_ids[dkey]
            src_did = dept_ids.get(src_dkey) if src_dkey else did
            wf_id = workflow_ids[dkey]
            st_id = status_map[dkey][skey]
            parent_id = item_ids[pkey] if pkey else None
            assignee_id = user_ids.get(assignee_u) if assignee_u else None
            reporter_id = user_ids.get(reporter_u) if reporter_u else None
            approver_id = user_ids.get(approver_u) if approver_u else None
            start_iso = jalali_to_iso(start_j) if start_j else None
            due_iso = jalali_to_iso(due_j) if due_j else None
            sla_due_at = _iso_offset(sla_off_h)
            completed_at = now if skey == "done" else None
            approved_by_id = user_ids["ceo"] if app_st == "approved" else None
            approved_at = now if app_st == "approved" else None
            escalated_to_id = user_ids["ceo"] if sla_st == "breached" else None
            escalated_at = now if sla_st == "breached" else None

            ent_type = None
            ent_title = None
            ent_meta = "{}"
            ent_url = None
            if ent_id and ent_id in rec_by_id:
                rec = rec_by_id[ent_id]
                ent_type = rec["entity_type"]
                ent_title = rec["title"]
                ent_meta = json.dumps(rec["meta"], ensure_ascii=False)
                ent_url = rec["entity_url"]

            cur = conn.execute(
                """
                INSERT INTO work_items (
                    key, department_id, source_department_id, workflow_id, status_id, item_type, parent_id,
                    title, description, priority, assignee_id, reporter_id,
                    current_approver_id, route_steps_json, current_route_index,
                    due_date_jalali, due_date_iso, start_date_jalali, start_date_iso,
                    sla_hours, sla_due_at, sla_status, escalated_to_id, escalated_at,
                    approval_status, approved_by_id, approved_at, labels_json,
                    entity_type, entity_id, entity_title, entity_meta_json, entity_url,
                    position, completed_at, created_at, updated_at
                ) VALUES (
                    ?, ?, ?, ?, ?, ?, ?,
                    ?, ?, ?, ?, ?,
                    ?, ?, ?,
                    ?, ?, ?, ?,
                    ?, ?, ?, ?, ?,
                    ?, ?, ?, ?,
                    ?, ?, ?, ?, ?,
                    ?, ?, ?, ?
                )
                """,
                (
                    key, did, src_did, wf_id, st_id, itype, parent_id,
                    title, desc, prio, assignee_id, reporter_id,
                    approver_id, json.dumps(route_nodes, ensure_ascii=False), route_idx,
                    due_j, due_iso, start_j, start_iso,
                    sla_h, sla_due_at, sla_st, escalated_to_id, escalated_at,
                    app_st, approved_by_id, approved_at, json.dumps(labels, ensure_ascii=False),
                    ent_type, ent_id, ent_title, ent_meta, ent_url,
                    pos, completed_at, now, now,
                ),
            )
            item_ids[key] = int(cur.lastrowid)

        # 6. Checklists, Comments, Watchers, History, Links, Notifications
        checklists_seed = [
            ("AI-101", "تعریف شاخص‌های ریزش مشتری با تیم فروش هیبرید", 1, "niloofar.hyb", "1405/09/17"),
            ("AI-101", "تایید دسترسی به جدول فاکتورهای هیبرید", 0, "s.mazaheri", "1405/09/20"),
            ("FIN-102", "استعلام وضعیت صیادی در سامانه بانک مرکزی", 1, "reza.fin", "1405/09/15"),
            ("FIN-102", "تماس با داروخانه دکتر راد و اخذ تعهد کتبی", 1, "maryam.col", "1405/09/16"),
            ("FIN-102", "دریافت واریزی جایگزین یا ثبت پرونده حقوقی", 0, "maryam.col", "1405/09/17"),
            ("FIN-103", "تطبیق فایل اکسل شاپرک با گزارش بانک پاسارگاد", 1, "reza.fin", "1405/09/15"),
            ("FIN-103", "تایید نهایی آقای نوروزی و قطعی‌سازی سند", 0, "nowroozi", "1405/09/18"),
            ("MRP-102", "بررسی موجودی قرنطینه و انبار نمونه", 1, "amir.mrp", "1405/09/15"),
            ("MRP-102", "صدور درخواست خرید اضطراری ۱۰ کیلوگرم", 0, "amir.mrp", "1405/09/17"),
        ]
        for idx, (ikey, ctitle, cdone, cu, cdue) in enumerate(checklists_seed):
            conn.execute(
                """
                INSERT INTO work_item_checklists (work_item_id, title, is_done, position, assignee_id, due_date_jalali)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (item_ids[ikey], ctitle, cdone, idx, user_ids.get(cu), cdue),
            )

        comments_seed = [
            ("AI-101", "niloofar.hyb", "سلام @rahnama این درخواست برای کاهش ریزش مشتریان کمپین پاییزه خیلی فوری است؛ لطفاً اولویت را تایید بفرمایید.", ["rahnama"]),
            ("FIN-102", "nowroozi", "سلام @maryam.col لطفاً امروز با داروخانه دکتر راد تماس بگیرید و نتیجه را ثبت کنید.", ["maryam.col"]),
            ("MRP-102", "amir.mrp", "@nowroozi پیش‌فاکتور تامین‌کننده فوری ارسال شد؛ برای جلوگیری از توقف خط ۲ نیاز به تایید پرداخت داریم.", ["nowroozi"]),
            ("B2B-102", "omid.b2b", "@rahnama سفارش هایپراستار آماده بارگیری است و منتظر تایید سقف اعتبار شماست.", ["rahnama"]),
        ]
        for ikey, cu, body, mentions in comments_seed:
            conn.execute(
                """
                INSERT INTO work_item_comments (work_item_id, user_id, body, mentions_json, created_at)
                VALUES (?, ?, ?, ?, ?)
                """,
                (item_ids[ikey], user_ids[cu], body, json.dumps(mentions), now),
            )

        for ikey, wu in [("AI-101", "s.mazaheri"), ("FIN-102", "ceo"), ("MRP-102", "ceo"), ("B2B-102", "nowroozi")]:
            conn.execute(
                "INSERT OR IGNORE INTO work_item_watchers (work_item_id, user_id) VALUES (?, ?)",
                (item_ids[ikey], user_ids[wu]),
            )

        for ikey, act, fld, old_v, new_v, actor_u in [
            ("AI-101", "created", None, None, "AI-101", "niloofar.hyb"),
            ("AI-101", "route_pending", "current_approver", None, "آقای رهنما", "niloofar.hyb"),
            ("FIN-102", "created", None, None, "FIN-102", "nowroozi"),
            ("FIN-102", "sla_breached", "sla_status", "warning", "breached", "admin"),
            ("MRP-102", "sla_breached", "sla_status", "warning", "breached", "admin"),
        ]:
            conn.execute(
                """
                INSERT INTO work_item_history (work_item_id, actor_id, action, field_name, old_value, new_value, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (item_ids[ikey], user_ids[actor_u], act, fld, old_v, new_v, now),
            )

        conn.execute(
            "INSERT OR IGNORE INTO work_item_links (source_id, target_id, link_type) VALUES (?, ?, 'relates_to')",
            (item_ids["FIN-102"], item_ids["COL-102"]),
        )
        conn.execute(
            "INSERT OR IGNORE INTO work_item_links (source_id, target_id, link_type) VALUES (?, ?, 'relates_to')",
            (item_ids["AI-102"], item_ids["MKT-101"]),
        )

        notifs_seed = [
            ("rahnama", "AI-101", "درخواست ارجاع جدید AI-101", "نیلوفر رضایی درخواست داشبورد AI ثبت کرده و منتظر تایید شماست.", "approval"),
            ("nowroozi", "FIN-103", "سند در انتظار تایید FIN-103", "مغایرت شاپرک بانک پاسارگاد آماده تایید نهایی است.", "approval"),
            ("admin", "FIN-102", "نقض SLA در تسک FIN-102", "مهلت پاسخگویی چک برگشتی ۴۰۵۸۹۱ به پایان رسیده است.", "sla_breach"),
            ("s.mazaheri", "AI-102", "تسک در انتظار تایید AI-102", "اتوماسیون تحلیل نرخ تبدیل کمپین یلدا منتظر تعیین ددلاین شماست.", "approval"),
        ]
        for nu, ikey, ntitle, nbody, nkind in notifs_seed:
            conn.execute(
                """
                INSERT INTO notifications (user_id, work_item_id, title, body, kind, is_read, created_at)
                VALUES (?, ?, ?, ?, ?, 0, ?)
                """,
                (user_ids[nu], item_ids[ikey], ntitle, nbody, nkind, now),
            )

        # 7. 5 Jalali Recurring Templates
        recurring_seed = [
            (
                "FIN",
                "بستن ماه مالی و مغایرت بانک",
                "چک‌لیست استاندارد پایان ماه شمسی برای بستن حساب‌های بانکی، تنخواه و کنترل چک‌های صیادی.",
                "task",
                "high",
                "reza.fin",
                "monthly_jalali",
                28,
                ["دریافت صورت‌حساب تمام بانک‌ها", "مغایرت‌گیری شاپرک و پوز", "بستن تنخواه شعب", "تهیه گزارش تراز آزمایشی"],
                48,
                "1405/09/28",
            ),
            (
                "HYB",
                "محاسبه پورسانت فروش هیبرید",
                "استخراج آمار فروش تخته هیبرید، کسر مرجوعی‌ها و محاسبه پورسانت ماهانه کارشناسان.",
                "task",
                "medium",
                "niloofar.hyb",
                "monthly_jalali",
                25,
                ["خروجی فروش ماهانه از تخته هیبرید", "تطبیق مرجوعی‌ها با سپیدار", "محاسبه پلکانی پورسانت", "ارسال لیست برای تایید مالی"],
                36,
                "1405/09/25",
            ),
            (
                "COL",
                "بررسی چک‌های برگشتی وصول",
                "پایش هفتگی چک‌های سررسید هفته جاری و پیگیری چک‌های برگشتی در مرکز عملیات وصول.",
                "task",
                "critical",
                "maryam.col",
                "weekly",
                None,
                ["بررسی لیست چک‌های سررسید ۷ روز آینده", "تماس یادآوری با مشتریان کلیدی", "به‌روزرسانی وضعیت چک‌های برگشتی"],
                24,
                "1405/09/21",
            ),
            (
                "MRP",
                "برنامه‌ریزی خرید مواد اولیه MRP",
                "کنترل نقطه سفارش مواد موثره و ملزومات بسته‌بندی برای برنامه تولید ماه آینده.",
                "task",
                "high",
                "amir.mrp",
                "monthly_jalali",
                15,
                ["بررسی موجودی انبار مواد اولیه", "مقایسه با برنامه فروش ماه بعد", "صدور درخواست‌های خرید به بازرگانی"],
                48,
                "1405/10/15",
            ),
            (
                "HR",
                "تمدید قراردادهای همکاران",
                "بررسی قراردادهای رو به اتمام ماه جاری، اخذ فرم ارزیابی مدیران و صدور الحاقیه تمدید.",
                "request",
                "medium",
                "hamed.hr",
                "monthly_jalali",
                20,
                ["استخراج لیست قراردادهای منقضی‌شونده", "ارسال فرم ارزیابی برای مدیران دپارتمان", "تنظیم قرارداد جدید و امضا"],
                72,
                "1405/09/20",
            ),
        ]
        for (
            dkey, rtitle, rdesc, itype, prio, assignee_u, cadence, dom, checklist_titles, sla_h, next_j
        ) in recurring_seed:
            conn.execute(
                """
                INSERT INTO recurring_templates (
                    department_id, title, description, item_type, priority, assignee_id,
                    cadence, day_of_month, checklist_json, sla_hours, is_active, last_run_at, next_run_jalali, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, NULL, ?, ?)
                """,
                (
                    dept_ids[dkey],
                    rtitle,
                    rdesc,
                    itype,
                    prio,
                    user_ids[assignee_u],
                    cadence,
                    dom,
                    json.dumps(checklist_titles, ensure_ascii=False),
                    sla_h,
                    next_j,
                    now,
                ),
            )

        # 8. 3 Sample Team Chat Messages
        chat_seed = [
            ("niloofar.hyb", "rahnama", "سلام آقای رهنما، درخواست داشبورد AI-101 رو ثبت کردم. لطفاً اولویتش رو تایید بفرمایید.", 0),
            ("rahnama", "s.mazaheri", "سلام خانم مظاهری، یک درخواست جدید از فروش هیبرید براتون در مسیر تاییده؛ بعد از تایید آقای صابری دست شما میاد.", 1),
            ("s.mazaheri", "ali.ai", "سلام علی جان، آماده باش که بعد از تاییدیه AI-101 رو بهت ارجاع بدم.", 0),
        ]
        for sender_u, recip_u, body, is_read in chat_seed:
            conn.execute(
                """
                INSERT INTO chat_messages (sender_id, recipient_id, msg_type, body, is_read, created_at)
                VALUES (?, ?, 'text', ?, ?, ?)
                """,
                (user_ids[sender_u], user_ids[recip_u], body, is_read, now),
            )

    return True
