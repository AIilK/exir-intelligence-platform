"""Dedicated read-only projections for Finance P02. No workers start on import."""

from collections import defaultdict
from datetime import date, datetime, timezone
from decimal import Decimal
import hmac
import logging
import os
import re
from time import monotonic
from typing import Literal

from fastapi import APIRouter, FastAPI, HTTPException, Query, Request

import sql_source
import p02_field
import p02_watch
from p02_controlled import ControlledRead, EvaluationStop, technical_error

router = APIRouter(prefix="/api/internal/p02", tags=["p02-source"])
SCOPE = r"^[kr]:[1-9]\d{0,14}$"
KARAMAD_OBJECTS = {
    "order": ("dbo.tblFactorD", "dbo.tblFactorF", "dbo.tblFactorDLines", "dbo.tblFactorFLines"),
    "approval": ("dbo.tblFactorD", "dbo.tblFactorDConfirm", "dbo.tblFactorFlow"),
}
SUPPLY_OBJECTS = (
    "SLS3.Order", "SLS3.OrderItemProductDetail", "LGS3.IssuePermitItem",
    "LGS3.IssuePermit", "LGS3.InventoryVoucherItem", "LGS3.InventoryVoucher",
    "LGS3.InventoryVoucherSpecification", "LGS3.Part",
)
KEY_COLUMNS = {
    "order": (("dbo.tblFactorD", "ID"), ("dbo.tblFactorD", "BranchRef"), ("dbo.tblFactorD", "DateE"),
              ("dbo.tblFactorF", "ID"), ("dbo.tblFactorF", "FactorDRef")),
    "approval": (("dbo.tblFactorD", "ID"), ("dbo.tblFactorDConfirm", "FactorRef"),
                 ("dbo.tblFactorDConfirm", "FlowRef"), ("dbo.tblFactorFlow", "ID"),
                 ("dbo.tblFactorFlow", "BranchRef")),
    "supply": (("SLS3.Order", "OrderID"), ("SLS3.Order", "CustomerRef"),
               ("SLS3.OrderItemProductDetail", "OrderItemProductDetailID"), ("SLS3.OrderItemProductDetail", "PartRef"),
               ("LGS3.IssuePermitItem", "ReferenceRef"), ("LGS3.IssuePermitItem", "ReferenceType"),
               ("LGS3.IssuePermitItem", "PartRef"), ("LGS3.InventoryVoucherItem", "ReferenceRef"),
               ("LGS3.InventoryVoucherItem", "ReferenceType"), ("LGS3.InventoryVoucherItem", "PartRef")),
}
CHILD_CAP = 200
OP_CASE_LIMIT = 2000
SIZE = 20


def _marks(values):
    return ",".join("?" for _ in values)


def _rows(connection, query, *params):
    cur = connection.cursor()
    try:
        # Fixed query shapes, with every external value bound.
        cur.execute(query, *params)
        return cur.fetchall()
    finally:
        cur.close()


def _select(connection, control, shape, query, *params, related=False):
    read = lambda: _rows(connection, query, *params)
    return control.call(connection, shape, read, related=related) if control else read()


def _authorize(request, kind, scope):
    key = os.environ.get("P02_SOURCE_TOKEN", "")
    supplied = request.headers.get("x-exir-p02-source", "")
    if (
        not request.client or request.client.host not in ("127.0.0.1", "::1")
        or len(key) < 32 or not hmac.compare_digest(supplied.encode(), key.encode())
    ):
        raise HTTPException(404, detail="P02_SOURCE_NOT_FOUND")
    flag = {"order": "KARAMAD", "approval": "APPROVAL_EVIDENCE", "supply": "RAHKARAN"}[kind]
    if (
        os.environ.get("P02_SOURCE_ENABLED") != "1" or os.environ.get(f"P02_{flag}_ENABLED") != "1"
        or scope not in os.environ.get("P02_SOURCE_SCOPES", "").split(",")
    ):
        raise HTTPException(404, detail="P02_SOURCE_NOT_FOUND")


def _connection(kind, control=None):
    prefix = "RAHKARAN_SQLSERVER_" if kind == "supply" else sql_source.ENV_PREFIX
    cfg = sql_source.settings(sql_source.read_env(sql_source.ROOT / ".env"), prefix)
    host, _, configured_instance = cfg["server"].partition("\\")
    named_instance = configured_instance.partition(",")[0]
    if control:
        if (kind != "supply" and (host.partition(",")[0] != control.address or named_instance)
            or kind == "supply" and not named_instance):
            raise EvaluationStop("configured_destination_mismatch")
        control.verify_route(host if kind == "supply" else None)
    started = monotonic()
    if control:
        control.metrics["connection"]["attempted"] = True
    operational = not control and os.environ.get("P02_OPERATIONAL_SYNC_ENABLED") == "1"
    if control or operational:
        connection = sql_source.connect(cfg, timeout=control.seconds(15) if control else 10)
    else:
        connection = sql_source.connect(cfg)
    try:
        if control:
            control.metrics["connection"]["open_milliseconds"] = round((monotonic() - started) * 1000)
        connection.timeout = 15 if operational else 10
        def isolation():
            cur = connection.cursor()
            try:
                cur.execute("SET TRANSACTION ISOLATION LEVEL READ COMMITTED")
            finally:
                cur.close()
        if control:
            control.call(connection, "read_committed", isolation)
        else:
            isolation()
        identity = _select(connection, control, "identity", """
            SELECT DB_NAME(), ORIGINAL_LOGIN(), IS_SRVROLEMEMBER('sysadmin'),
            IS_SRVROLEMEMBER('securityadmin'), IS_SRVROLEMEMBER('serveradmin'), IS_SRVROLEMEMBER('setupadmin'),
            IS_SRVROLEMEMBER('processadmin'), IS_SRVROLEMEMBER('diskadmin'), IS_SRVROLEMEMBER('bulkadmin'),
            IS_MEMBER('db_owner'), IS_MEMBER('db_datawriter'), IS_MEMBER('db_ddladmin'),
            IS_MEMBER('db_securityadmin'), IS_MEMBER('db_accessadmin'), HAS_PERMS_BY_NAME(DB_NAME(),'DATABASE','CONTROL'),
            HAS_PERMS_BY_NAME(DB_NAME(),'DATABASE','INSERT'), HAS_PERMS_BY_NAME(DB_NAME(),'DATABASE','UPDATE'),
            HAS_PERMS_BY_NAME(DB_NAME(),'DATABASE','DELETE'), HAS_PERMS_BY_NAME(DB_NAME(),'DATABASE','ALTER'),
            CONVERT(nvarchar(128),SERVERPROPERTY('InstanceName')),
            CONVERT(nvarchar(48),CONNECTIONPROPERTY('local_net_address')),
            CONVERT(int,CONNECTIONPROPERTY('local_tcp_port'))
        """)[0]
        database, principal, *elevated, instance, address, port = identity
        expected_address = os.environ.get("P02_RAHKARAN_ADDRESS" if kind == "supply" else "P02_KARAMAD_ADDRESS")
        if (
            str(database).casefold() != cfg["database"].casefold()
            or str(principal).casefold() != cfg["username"].casefold()
            or any(bit != 0 for bit in elevated)
            or (named_instance and str(instance).casefold() != named_instance.casefold())
            or (control and (str(address) != control.address or not port))
            or (operational and (str(address) != expected_address or not port or (kind == "supply" and not named_instance)))
        ):
            raise EvaluationStop("identity_or_read_only_mismatch")
        objects = SUPPLY_OBJECTS if kind == "supply" else KARAMAD_OBJECTS[kind]
        if control:
            if "quantities" not in control.fields:
                objects = tuple(name for name in objects if name not in
                                {"dbo.tblFactorDLines", "dbo.tblFactorFLines", "LGS3.Part"})
            control.metrics["connection"].update(database_matches=True, principal_matches=True,
                                                 destination_matches=True, read_only_checks_passed=True,
                                                 named_instance_matches=bool(named_instance))
            _verify_objects(connection, control, kind, objects)
        elif operational:
            if kind == "approval":
                objects += (
                    "dbo.vwFactorDConfirmed",
                    "dbo.tblFactorFlowLine",
                    "dbo.tblFactorFlowPaymentType",
                    "dbo.tblFactorFlowPriceType",
                    "dbo.tblUserFactorFlow",
                    "dbo.tblBranch",
                    "dbo.tblUser",
                    "dbo.tblFiscalYear",
                )
            if kind != "supply" and os.environ.get("P02_CUSTOMER_ENABLED") == "1":
                objects += ("dbo.tblCustomer",)
                if kind == "approval":
                    objects += ("dbo.vwFactorDRemain",)
            _verify_objects(connection, None, kind, objects)
        else:
            for table in objects:
                _verify_object(connection, table)
        return connection
    except BaseException:
        connection.close()
        raise


def _verify_object(connection, table):
    grants = _rows(connection, """
        SELECT HAS_PERMS_BY_NAME(?,'OBJECT','SELECT'), HAS_PERMS_BY_NAME(?,'OBJECT','INSERT'),
        HAS_PERMS_BY_NAME(?,'OBJECT','UPDATE'), HAS_PERMS_BY_NAME(?,'OBJECT','DELETE'),
        HAS_PERMS_BY_NAME(?,'OBJECT','ALTER'), HAS_PERMS_BY_NAME(?,'OBJECT','CONTROL')
    """, *((table,) * 6))[0]
    if grants[0] != 1 or any(bit != 0 for bit in grants[1:]):
        raise RuntimeError("required source grant unavailable")


def _verify_objects(connection, control, kind, data):
    values = ",".join("(CAST(? AS nvarchar(128)))" for _ in data)
    grants = _select(connection, control, "object_grants", f"""
        SELECT HAS_PERMS_BY_NAME(a.name,'OBJECT','SELECT'), HAS_PERMS_BY_NAME(a.name,'OBJECT','INSERT'),
               HAS_PERMS_BY_NAME(a.name,'OBJECT','UPDATE'), HAS_PERMS_BY_NAME(a.name,'OBJECT','DELETE'),
               HAS_PERMS_BY_NAME(a.name,'OBJECT','ALTER'), HAS_PERMS_BY_NAME(a.name,'OBJECT','CONTROL')
        FROM (VALUES {values}) a(name)
    """, *data)
    if len(grants) != len(data) or any(grant[0] != 1 or any(bit != 0 for bit in grant[1:]) for grant in grants):
        raise EvaluationStop("object_permissions_denied")
    catalog = data + control.metadata if control else data
    values = ",".join("(CAST(? AS nvarchar(128)))" for _ in catalog)
    rows = _select(connection, control, "scoped_catalog", f"""
        SELECT a.name, OBJECT_ID(a.name),
          (SELECT COUNT(*) FROM sys.indexes i WHERE i.object_id=OBJECT_ID(a.name)
             AND i.is_disabled=0 AND i.is_hypothetical=0 AND i.index_id>0),
          (SELECT COUNT(*) FROM sys.foreign_key_columns fc WHERE fc.parent_object_id=OBJECT_ID(a.name)
             AND fc.referenced_object_id=OBJECT_ID('dbo.tblFactorD')
             AND COL_NAME(fc.parent_object_id,fc.parent_column_id)='FactorDRef'
             AND COL_NAME(fc.referenced_object_id,fc.referenced_column_id)='ID'
             AND EXISTS (SELECT 1 FROM sys.foreign_keys f WHERE f.object_id=fc.constraint_object_id
                         AND f.is_disabled=0 AND f.is_not_trusted=0)),
          (SELECT COUNT(*) FROM sys.index_columns ic JOIN sys.indexes i
             ON i.object_id=ic.object_id AND i.index_id=ic.index_id
             WHERE ic.object_id=OBJECT_ID(a.name) AND i.is_disabled=0 AND i.is_hypothetical=0
             AND ic.key_ordinal=1 AND COL_NAME(ic.object_id,ic.column_id)='FactorDRef')
        FROM (VALUES {values}) a(name)
    """, *catalog)
    seen = {row[0]: row[1:] for row in rows if row[1] is not None}
    if any(name not in seen for name in data):
        raise EvaluationStop("approved_catalog_unavailable")
    if kind == "order" and not all(seen["dbo.tblFactorF"][2:]):
        raise EvaluationStop("invoice_relationship_unverified")
    columns = KEY_COLUMNS[kind]
    values = ",".join("(CAST(? AS nvarchar(128)), CAST(? AS nvarchar(128)))" for _ in columns)
    keys = _select(connection, control, "relationship_columns", f"""
        SELECT c.column_id, COUNT(i.index_id)
        FROM (VALUES {values}) a(object_name,column_name)
        JOIN sys.columns c ON c.object_id=OBJECT_ID(a.object_name) AND c.name=a.column_name
        LEFT JOIN sys.index_columns ic ON ic.object_id=c.object_id AND ic.column_id=c.column_id AND ic.key_ordinal>0
        LEFT JOIN sys.indexes i ON i.object_id=ic.object_id AND i.index_id=ic.index_id
             AND i.is_disabled=0 AND i.is_hypothetical=0
        GROUP BY a.object_name,a.column_name,c.column_id
    """, *(parameter for pair in columns for parameter in pair))
    if len(keys) != len(columns):
        raise EvaluationStop("relationship_columns_unverified")
    if control:
        control.metrics["catalog"].update(approved_objects=len(data), visible_objects=len(seen),
                                          objects_with_indexes=sum(bool(x[1]) for x in seen.values()),
                                          relationship_columns=len(keys), indexed_columns=sum(bool(row[1]) for row in keys))


def _case(kind, scope, row, at, coverage, state, evidence, request_lines=(), invoice_lines=()):
    return {
        "key": f"{kind}:{row[0]}", "kind": kind, "scope": scope, "number": str(row[1]),
        "fiscal_period": row[2], "business_date": row[3].isoformat()[:10],
        "created_at": row[6].isoformat() if row[6] is not None else None,
        "raw_status": row[4], "observed_at": at, "coverage": coverage, "state": state,
        "evidence": evidence, "request_lines": list(request_lines), "invoice_lines": list(invoice_lines),
    }


def _verified_invoice_projection(headers, invoices, include_lines, coverage, at, scope, request_lines=(), invoice_lines=()):
    """Verified FK with native scope. Unrelated or out-of-scope rows never become evidence."""
    links = defaultdict(list)
    own = {row[0]: row for row in headers}
    bad = False
    for row in invoices:
        if row[1] not in own or row[6] != own[row[1]][5]:
            bad = True
            continue
        links[row[1]].append(row)
    coverage = "partial" if bad else coverage
    source_rows = defaultdict(list)
    target_rows = defaultdict(list)
    if include_lines:
        for line in request_lines:
            source_rows[line[0]].append(_line(line))
        for line in invoice_lines:
            target_rows[line[0]].append(_line(line))
    items = []
    for row in headers:
        linked = links[row[0]]
        state = "linked_invoices_observed" if linked else ("no_link_observed" if coverage == "complete" else "unknown")
        items.append(_case(
            "order", scope, row, at, coverage, state,
            [{"kind": "invoice", "ref": f"f:{x[0]}", "number": str(x[2]), "date": x[4].isoformat()[:10]} for x in linked],
            source_rows[row[0]], [line for invoice in linked for line in target_rows[invoice[0]]],
        ))
    return items, coverage


def _line(row):
    return {
        "document_id": row[0], "row": row[1], "product": row[2],
        "quantity": str(Decimal(str(row[3]))) if row[3] is not None else None,
        "unit": None,  # Raw ERP TotalT. A common effective unit has not been validated.
    }


def _paged_rows(connection, sql, params, columns, deadline):
    """Read ordered child batches without skipping or duplicating keys."""
    result = []
    last = None

    while True:
        if monotonic() >= deadline:
            raise TimeoutError("P02 child pagination deadline")

        clause = ""
        values = tuple(params)

        if last is not None:
            if len(columns) == 1:
                clause = f" AND {columns[0]}>?"
                values += (last[0],)
            else:
                a, b = columns
                clause = f" AND ({a}>? OR ({a}=? AND {b}>?))"
                values += (last[0], last[0], last[1])

        query = (
            sql + clause
            + " ORDER BY " + ",".join(columns)
            + " OPTION(MAXDOP 1)"
        )

        batch = _rows(connection, query, *values)

        if monotonic() >= deadline:
            raise TimeoutError("P02 child pagination deadline")

        if len(batch) > CHILD_CAP:
            raise ValueError("Unexpected child batch size")

        for row in batch:
            key = tuple(row[:len(columns)])

            if last is not None and key <= last:
                raise ValueError("Unstable child pagination key")

            result.append(row)
            last = key

            if len(result) > OP_CASE_LIMIT:
                raise ValueError("P02 single-case payload limit")

        if len(batch) < CHILD_CAP:
            return result


def _read_large_order(connection, branch, request_id):
    """Recover a large order with bounded, scoped child queries."""
    deadline = monotonic() + 20

    invoices = _paged_rows(
        connection,
        f"""SELECT TOP ({CHILD_CAP})
            ID,FactorDRef,Code,FiscalYear,DateE,ExitRef,BranchRef
            FROM dbo.tblFactorF
            WHERE BranchRef=? AND FactorDRef=?""",
        (branch, request_id),
        ("ID",),
        deadline,
    )

    demand = _paged_rows(
        connection,
        f"""SELECT TOP ({CHILD_CAP})
            FactorRef,[Row],GoodsRef,TotalT
            FROM dbo.tblFactorDLines
            WHERE FactorRef=?""",
        (request_id,),
        ("FactorRef", "[Row]"),
        deadline,
    )

    billed = _paged_rows(
        connection,
        f"""SELECT TOP ({CHILD_CAP})
            l.FactorRef,l.[Row],l.GoodsRef,l.TotalT
            FROM dbo.tblFactorFLines l
            JOIN dbo.tblFactorF f ON f.ID=l.FactorRef
            WHERE f.BranchRef=? AND f.FactorDRef=?""",
        (branch, request_id),
        ("l.FactorRef", "l.[Row]"),
        deadline,
    ) if invoices else []

    invoice_ids = {row[0] for row in invoices}

    if any(row[0] != request_id for row in demand):
        raise ValueError("Request line scope conflict")

    if any(row[0] not in invoice_ids for row in billed):
        raise ValueError("Invoice line scope conflict")

    return invoices, demand, billed


def _complete_order_prefix(page, invoices, demand, billed):
    """Return only the leading roots with complete related rows."""
    cutoffs = []

    if len(invoices) > CHILD_CAP:
        cutoffs.append(invoices[CHILD_CAP][1])

    if len(demand) > CHILD_CAP:
        cutoffs.append(demand[CHILD_CAP][0])

    if len(billed) > CHILD_CAP:
        marker = billed[CHILD_CAP][0]

        parents = {
            row[0]: row[1]
            for row in invoices[:CHILD_CAP]
        }

        if marker not in parents:
            return []

        # Invoice-line ordering follows invoice IDs,
        # not necessarily request IDs.
        cutoffs.extend(
            parent
            for invoice, parent in parents.items()
            if invoice >= marker
        )

    if not cutoffs:
        return page

    boundary = min(cutoffs)

    return [
        row for row in page
        if row[0] < boundary
    ]


def _clean_text(value, limit=250):
    text = str(value or "").strip()
    return text[:limit] if text else None


def _dec_str(value):
    if value is None:
        return None
    dec = Decimal(str(value))
    return str(dec) if dec.is_finite() else None


def _verify_all(connection, tables):
    for table in tables:
        _verify_object(connection, table)


def _lookup_user_names(connection, refs):
    refs = sorted({ref for ref in refs if isinstance(ref, int) and ref > 0})
    if not refs or len(refs) > 2000:
        return {}
    _verify_object(connection, "dbo.tblUser")
    rows = _rows(
        connection,
        f"""SELECT ID,Name FROM dbo.tblUser
            WHERE ID IN ({_marks(refs)})
            OPTION(MAXDOP 1)""",
        *refs,
    )
    names = {}
    seen = set()
    for ref, value in rows:
        if ref not in refs or ref in seen:
            raise ValueError("user name scope conflict")
        seen.add(ref)
        name = _clean_text(value, 250)
        if name:
            names[ref] = name
    return names


def _attach_confirmation_actor_names(connection, items):
    refs = {
        event.get("actor_ref")
        for item in items
        for event in item.get("evidence", ())
        if event.get("kind") == "confirmation" and isinstance(event.get("actor_ref"), int)
    }
    names = _lookup_user_names(connection, refs)
    if not names:
        return
    for item in items:
        for event in item.get("evidence", ()):
            if event.get("kind") == "confirmation" and event.get("actor_ref") in names:
                event["actor_name"] = names[event["actor_ref"]]


def _attach_approval_header_meta(connection, branch, ids, items):
    if not ids:
        return
    _verify_all(connection, ("dbo.tblLine", "dbo.tblPaymentType", "dbo.tblVisitor"))
    rows = _rows(
        connection,
        f"""SELECT d.ID, l.Name, pt.Name, v.Code, v.Name, d.Description
            FROM dbo.tblFactorD d
            LEFT JOIN dbo.tblLine l ON l.ID = d.LineRef
            LEFT JOIN dbo.tblPaymentType pt ON pt.ID = d.PaymentRef
            LEFT JOIN dbo.tblVisitor v ON v.ID = d.VisitorRef
            WHERE d.BranchRef=? AND d.ID IN ({_marks(ids)})
            OPTION(MAXDOP 1)""",
        branch,
        *ids,
    )
    meta = {}
    for row in rows:
        req_id = row[0]
        if req_id not in ids or req_id in meta:
            raise ValueError("approval header metadata scope conflict")
        meta[req_id] = {
            "line_name": _clean_text(row[1], 250),
            "payment_type": _clean_text(row[2], 250),
            "visitor_code": _clean_text(row[3], 70),
            "visitor_name": _clean_text(row[4], 250),
            "description": _clean_text(row[5], 1000),
        }
    for item, native_id in zip(items, ids):
        extra = meta.get(native_id)
        if extra and item.get("approval_snapshot") is not None:
            item["approval_snapshot"].update(extra)


def _attach_approval_lines(connection, branch, ids, items):
    if not ids:
        return
    _verify_all(connection, ("dbo.tblFactorDLines", "dbo.tblGoods"))
    rows = _rows(
        connection,
        f"""SELECT TOP (2000)
                dl.FactorRef, dl.[Row], dl.GoodsRef, g.Code, g.Name,
                dl.TotalT, dl.Price, dl.Discount, dl.Vat, dl.PriceP, dl.isLineBonus
            FROM dbo.tblFactorDLines dl
            JOIN dbo.tblFactorD d ON d.ID = dl.FactorRef
            LEFT JOIN dbo.tblGoods g ON g.ID = dl.GoodsRef
            WHERE d.BranchRef=? AND dl.FactorRef IN ({_marks(ids)})
            ORDER BY dl.FactorRef, dl.[Row]
            OPTION(MAXDOP 1)""",
        branch,
        *ids,
    )
    by_req = defaultdict(list)
    allowed = set(ids)
    for row in rows:
        if row[0] not in allowed:
            raise ValueError("approval line scope conflict")
        by_req[row[0]].append({
            "document_id": row[0],
            "row": row[1],
            "product": row[2],
            "product_code": _clean_text(row[3], 70),
            "product_name": _clean_text(row[4], 250),
            "quantity": _dec_str(row[5]),
            "unit": None,
            "unit_price": _dec_str(row[6]),
            "discount": _dec_str(row[7]),
            "vat": _dec_str(row[8]),
            "line_total": _dec_str(row[9]),
            "is_bonus": bool(row[10]) if row[10] is not None else None,
        })
    for item, native_id in zip(items, ids):
        if by_req.get(native_id):
            item["request_lines"] = by_req[native_id]


def _attach_order_product_names(connection, items):
    goods_ids = sorted({
        line["product"]
        for item in items
        for line in (*item.get("request_lines", ()), *item.get("invoice_lines", ()))
        if isinstance(line.get("product"), int) and line["product"] > 0
    })
    if not goods_ids or len(goods_ids) > 2000:
        return
    _verify_object(connection, "dbo.tblGoods")
    rows = _rows(
        connection,
        f"""SELECT ID, Code, Name FROM dbo.tblGoods
            WHERE ID IN ({_marks(goods_ids)})
            OPTION(MAXDOP 1)""",
        *goods_ids,
    )
    goods = {
        row[0]: (_clean_text(row[1], 70), _clean_text(row[2], 250))
        for row in rows
        if row[0] in goods_ids
    }
    for item in items:
        for line in (*item.get("request_lines", ()), *item.get("invoice_lines", ())):
            info = goods.get(line.get("product"))
            if info:
                line["product_code"], line["product_name"] = info


def _attach_order_metadata_and_amounts(connection, branch, ids, items):
    """Attach Karamad order header metadata, confirmation flag, totals, and linked invoice totals."""
    if not ids:
        return
    _verify_all(
        connection,
        (
            "dbo.tblBranch", "dbo.vwFactorDConfirmed",
            "dbo.tblLine", "dbo.tblPaymentType", "dbo.tblVisitor",
        ),
    )
    rows = _rows(
        connection,
        f"""SELECT d.ID, b.Name, l.Name, pt.Name, v.Code, v.Name, d.Description,
                   d.FactorPrice, d.FactorDiscount, d.FactorVat, d.FactorPriceP,
                   CASE WHEN EXISTS (
                       SELECT 1 FROM dbo.vwFactorDConfirmed cf WHERE cf.FactorRef=d.ID
                   ) THEN 1 ELSE 0 END
            FROM dbo.tblFactorD d WITH (NOLOCK)
            LEFT JOIN dbo.tblBranch b ON b.ID = d.BranchRef
            LEFT JOIN dbo.tblLine l ON l.ID = d.LineRef
            LEFT JOIN dbo.tblPaymentType pt ON pt.ID = d.PaymentRef
            LEFT JOIN dbo.tblVisitor v ON v.ID = d.VisitorRef
            WHERE d.BranchRef=? AND d.ID IN ({_marks(ids)})
            OPTION(MAXDOP 1)""",
        branch,
        *ids,
    )
    meta = {}
    for row in rows:
        req_id = row[0]
        if req_id not in ids or req_id in meta:
            raise ValueError("order header metadata scope conflict")
        meta[req_id] = {
            "branch_name": _clean_text(row[1], 250),
            "line_name": _clean_text(row[2], 250),
            "payment_type": _clean_text(row[3], 250),
            "visitor_code": _clean_text(row[4], 70),
            "visitor_name": _clean_text(row[5], 250),
            "description": _clean_text(row[6], 1000),
            "request_gross": _dec_str(row[7]),
            "request_discount": _dec_str(row[8]),
            "request_vat": _dec_str(row[9]),
            "request_total": _dec_str(row[10]),
            "confirmed_in_view": bool(row[11]),
            "branch_stock": {},
        }

    inv_rows = _rows(
        connection,
        f"""SELECT f.ID, f.FactorDRef, f.FactorPriceP
            FROM dbo.tblFactorF f WITH (NOLOCK)
            WHERE f.BranchRef=? AND f.FactorDRef IN ({_marks(ids)})
            OPTION(MAXDOP 1)""",
        branch,
        *ids,
    )
    inv_totals = {}
    inv_sum_by_req = defaultdict(Decimal)
    allowed = set(ids)
    for inv_id, req_id, inv_total in inv_rows:
        if req_id not in allowed:
            raise ValueError("order invoice total scope conflict")
        if inv_total is not None:
            dec = Decimal(str(inv_total))
            if dec.is_finite():
                inv_totals[f"f:{inv_id}"] = str(dec)
                inv_sum_by_req[req_id] += dec

    for item, native_id in zip(items, ids):
        info = meta.get(native_id)
        if not info:
            continue
        inv_sum = inv_sum_by_req.get(native_id, Decimal("0"))
        info["invoiced_total"] = str(inv_sum)
        if info["request_total"] is not None:
            req_total = Decimal(info["request_total"])
            remain = req_total - inv_sum
            info["remaining_amount"] = str(remain if remain > 0 else Decimal("0"))
        item["order_snapshot"] = info
        for ev in item.get("evidence", ()):
            if ev.get("kind") == "invoice" and ev.get("ref") in inv_totals:
                ev["total"] = inv_totals[ev["ref"]]


def _apply_line_prices(rows, target_map):
    for doc_id, row_num, price, discount, vat, price_p, is_bonus in rows:
        target_map[(doc_id, row_num)] = {
            "unit_price": _dec_str(price),
            "discount": _dec_str(discount),
            "vat": _dec_str(vat),
            "line_total": _dec_str(price_p),
            "is_bonus": bool(is_bonus) if is_bonus is not None else None,
        }


def _attach_order_line_details(connection, branch, ids, items):
    """Attach product names/codes and per-line financial fields to order request and invoice lines."""
    _attach_order_product_names(connection, items)
    if not ids:
        return
    req_map = {}
    for item in items:
        for line in item.get("request_lines", ()):
            req_map[(line["document_id"], line["row"])] = line
    if req_map:
        req_rows = _rows(
            connection,
            f"""SELECT TOP ({OP_CASE_LIMIT})
                    dl.FactorRef, dl.[Row], dl.Price, dl.Discount, dl.Vat, dl.PriceP, dl.isLineBonus
                FROM dbo.tblFactorDLines dl WITH (NOLOCK)
                JOIN dbo.tblFactorD d WITH (NOLOCK) ON d.ID = dl.FactorRef
                WHERE d.BranchRef=? AND dl.FactorRef IN ({_marks(ids)})
                OPTION(MAXDOP 1)""",
            branch,
            *ids,
        )
        prices = {}
        _apply_line_prices(req_rows, prices)
        for key, line in req_map.items():
            if key in prices:
                line.update(prices[key])

    inv_ids = sorted({
        line["document_id"]
        for item in items
        for line in item.get("invoice_lines", ())
        if isinstance(line.get("document_id"), int) and line["document_id"] > 0
    })
    inv_map = {}
    for item in items:
        for line in item.get("invoice_lines", ()):
            inv_map[(line["document_id"], line["row"])] = line
    if inv_map and inv_ids and len(inv_ids) <= 500:
        inv_rows = _rows(
            connection,
            f"""SELECT TOP ({OP_CASE_LIMIT})
                    fl.FactorRef, fl.[Row], fl.Price, fl.Discount, fl.Vat, fl.PriceP, fl.isLineBonus
                FROM dbo.tblFactorFLines fl WITH (NOLOCK)
                JOIN dbo.tblFactorF f WITH (NOLOCK) ON f.ID = fl.FactorRef
                WHERE f.BranchRef=? AND fl.FactorRef IN ({_marks(inv_ids)})
                OPTION(MAXDOP 1)""",
            branch,
            *inv_ids,
        )
        prices = {}
        _apply_line_prices(inv_rows, prices)
        for key, line in inv_map.items():
            if key in prices:
                line.update(prices[key])


def _attach_order_branch_stock(connection, branch, items):
    """Attach bounded current branch sellable stock (excluding waste/discrepancy stores) for ordered SKUs."""
    goods_ids = sorted({
        line["product"]
        for item in items
        for line in item.get("request_lines", ())
        if isinstance(line.get("product"), int) and line["product"] > 0
    })
    if not goods_ids or len(goods_ids) > 500:
        return
    _verify_all(connection, ("dbo.vwStockFull", "dbo.tblStore", "dbo.tblFiscalYear"))
    rows = _rows(
        connection,
        f"""SELECT s.GoodsRef, SUM(s.TotalT) AS qty
            FROM dbo.vwStockFull s WITH (NOLOCK)
            JOIN dbo.tblStore st WITH (NOLOCK) ON st.ID = s.StoreRef
            WHERE s.BranchRef=?
              AND s.FiscalYear = (
                  SELECT TOP (1) ID FROM dbo.tblFiscalYear
                  WHERE CAST(GETDATE() AS date) BETWEEN DateStart AND DateEnd
                  ORDER BY DateStart DESC
              )
              AND s.GoodsRef IN ({_marks(goods_ids)})
              AND st.Name NOT LIKE N'%ضایعات%' AND st.Name NOT LIKE N'%مغایرت%'
            GROUP BY s.GoodsRef
            OPTION(MAXDOP 1)""",
        branch,
        *goods_ids,
    )
    stock_by_goods = {gid: "0" for gid in goods_ids}
    for gid, qty in rows:
        if gid in stock_by_goods and qty is not None:
            dec = Decimal(str(qty))
            if dec.is_finite():
                stock_by_goods[gid] = str(dec)
    for item in items:
        snap = item.get("order_snapshot")
        req_lines = item.get("request_lines")
        if snap is None or not req_lines:
            continue
        item_goods = {
            line["product"]
            for line in req_lines
            if isinstance(line.get("product"), int) and line["product"] > 0
        }
        snap["branch_stock"] = {
            gid: stock_by_goods[gid]
            for gid in sorted(item_goods)
            if gid in stock_by_goods
        }


RAHKARAN_ORDER_STATES = {
    1: "ثبت‌شده",
    2: "تأییدشده",
    3: "در حال استفاده",
    4: "بسته",
    5: "معلق",
    6: "باطل",
}


def _attach_supply_details(connection, customer, ids, items):
    """Attach Rahkaran customer name, part names/units, and per-part permitted/issued totals."""
    if not ids:
        return
    _verify_all(connection, ("SLS3.Customer", "GNR3.Party", "GNR3.Unit"))
    cust_rows = _rows(
        connection,
        """SELECT TOP (1) p.FullName
           FROM SLS3.Customer c WITH (NOLOCK)
           JOIN GNR3.Party p WITH (NOLOCK) ON p.PartyID = c.PartyRef
           WHERE c.CustomerID=?
           OPTION(MAXDOP 1)""",
        customer,
    )
    customer_name = _clean_text(cust_rows[0][0], 250) if cust_rows else None

    part_ids = sorted({
        line["product"]
        for item in items
        for line in item.get("request_lines", ())
        if isinstance(line.get("product"), int) and line["product"] > 0
    })
    parts = {}
    if part_ids and len(part_ids) <= 500:
        part_rows = _rows(
            connection,
            f"""SELECT pt.PartID, pt.Code, pt.Name, u.Name
                FROM LGS3.Part pt WITH (NOLOCK)
                LEFT JOIN GNR3.Unit u WITH (NOLOCK) ON u.UnitID = pt.MajorUnitRef
                WHERE pt.PartID IN ({_marks(part_ids)})
                OPTION(MAXDOP 1)""",
            *part_ids,
        )
        parts = {
            row[0]: (_clean_text(row[1], 70), _clean_text(row[2], 250), _clean_text(row[3], 30))
            for row in part_rows
            if row[0] in part_ids
        }

    perm_rows = _rows(
        connection,
        f"""SELECT d.OrderRef, d.PartRef, COALESCE(SUM(pi.MajorUnitQuantity), 0)
            FROM SLS3.OrderItemProductDetail d WITH (NOLOCK)
            JOIN LGS3.IssuePermitItem pi WITH (NOLOCK)
              ON pi.ReferenceRef = d.OrderItemProductDetailID AND pi.ReferenceType = 1 AND pi.PartRef = d.PartRef
            WHERE d.OrderRef IN ({_marks(ids)})
            GROUP BY d.OrderRef, d.PartRef
            OPTION(MAXDOP 1)""",
        *ids,
    )
    issued_rows = _rows(
        connection,
        f"""SELECT d.OrderRef, d.PartRef, COALESCE(SUM(vi.MajorUnitQuantity), 0)
            FROM SLS3.OrderItemProductDetail d WITH (NOLOCK)
            JOIN LGS3.IssuePermitItem pi WITH (NOLOCK)
              ON pi.ReferenceRef = d.OrderItemProductDetailID AND pi.ReferenceType = 1 AND pi.PartRef = d.PartRef
            JOIN LGS3.InventoryVoucherItem vi WITH (NOLOCK)
              ON vi.ReferenceRef = pi.IssuePermitItemID AND vi.ReferenceType = 4 AND vi.PartRef = pi.PartRef
            JOIN LGS3.InventoryVoucher h WITH (NOLOCK)
              ON h.InventoryVoucherID = vi.InventoryVoucherRef AND h.State = 2
            JOIN LGS3.InventoryVoucherSpecification spec WITH (NOLOCK)
              ON spec.InventoryVoucherSpecificationID = h.InventoryVoucherSpecificationRef
              AND spec.Direction = 2 AND spec.TypeOfEffectOnStock = 1 AND spec.IsReturn = 0
            WHERE d.OrderRef IN ({_marks(ids)})
            GROUP BY d.OrderRef, d.PartRef
            OPTION(MAXDOP 1)""",
        *ids,
    )

    permitted_by_order = defaultdict(dict)
    issued_by_order = defaultdict(dict)
    allowed = set(ids)
    for order_id, part_id, qty in perm_rows:
        if order_id in allowed and isinstance(part_id, int) and part_id > 0:
            dec = _dec_str(qty)
            if dec is not None:
                permitted_by_order[order_id][part_id] = dec
    for order_id, part_id, qty in issued_rows:
        if order_id in allowed and isinstance(part_id, int) and part_id > 0:
            dec = _dec_str(qty)
            if dec is not None:
                issued_by_order[order_id][part_id] = dec

    for item, order_id in zip(items, ids):
        for line in item.get("request_lines", ()):
            info = parts.get(line.get("product"))
            if info:
                line["product_code"], line["product_name"], unit_name = info
                if unit_name:
                    line["unit"] = unit_name
        raw_status = item.get("raw_status")
        item["supply_snapshot"] = {
            "customer_name": customer_name,
            "state_label": RAHKARAN_ORDER_STATES.get(raw_status),
            "permitted_by_part": permitted_by_order.get(order_id, {}),
            "issued_by_part": issued_by_order.get(order_id, {}),
        }


def _enrich_customer_ledger_and_exposure(connection, branch, ids, items):
    if not ids:
        return
    _verify_all(
        connection,
        (
            "dbo.tblVoucherLines", "dbo.tblVoucherLinesTemp", "dbo.tblVoucher",
            "dbo.tblFiscalYear", "dbo.tblSL", "dbo.tblChequeD", "dbo.vwFactorDConfirmed",
        ),
    )
    cust_rows = _rows(
        connection,
        f"""SELECT d.ID, c.ID, c.DLRef
            FROM dbo.tblFactorD d
            JOIN dbo.tblCustomer c ON c.ID = d.CustomerRef AND c.BranchRef = d.BranchRef
            WHERE d.BranchRef=? AND d.ID IN ({_marks(ids)})
            OPTION(MAXDOP 1)""",
        branch,
        *ids,
    )
    req_cust = {}
    for req_id, cust_id, dl_ref in cust_rows:
        if req_id not in ids:
            raise ValueError("customer mapping scope conflict")
        req_cust[req_id] = (cust_id, dl_ref)

    dls = sorted({dl for _, dl in req_cust.values() if isinstance(dl, int) and dl > 0})
    cust_ids = sorted({cid for cid, _ in req_cust.values() if isinstance(cid, int) and cid > 0})

    ledger_by_dl = {}
    cheques_by_dl = {}
    if dls:
        dl_marks = _marks(dls)
        dl_values = ",".join("(?)" for _ in dls)
        ledger_rows = _rows(
            connection,
            f"""WITH active_fy AS (
                    SELECT TOP (1) ID AS FiscalYearRef FROM dbo.tblFiscalYear
                    WHERE CAST(GETDATE() AS date) BETWEEN DateStart AND DateEnd ORDER BY DateStart DESC
                ),
                target_sl AS (
                    SELECT ID FROM dbo.tblSL WHERE Code IN (N'1313', N'1319', N'1320')
                ),
                lines AS (
                    SELECT vl.DLRef, vl.DL2Ref, vl.DL3Ref, vl.Debtor, vl.Creditor
                    FROM dbo.tblVoucherLines vl WITH (NOLOCK)
                    JOIN dbo.tblVoucher v WITH (NOLOCK) ON v.ID = vl.VoucherRef
                    JOIN active_fy fy ON v.FiscalYear = fy.FiscalYearRef
                    JOIN target_sl sl ON sl.ID = vl.SLRef
                    WHERE (vl.isDeleted = 0 OR vl.isDeleted IS NULL)
                      AND (vl.DLRef IN ({dl_marks}) OR vl.DL2Ref IN ({dl_marks}) OR vl.DL3Ref IN ({dl_marks}))
                    UNION ALL
                    SELECT t.DLRef, t.DL2Ref, t.DL3Ref, t.Debtor, t.Creditor
                    FROM dbo.tblVoucherLinesTemp t WITH (NOLOCK)
                    JOIN active_fy fy ON t.FiscalYear = fy.FiscalYearRef
                    JOIN target_sl sl ON sl.ID = t.SLRef
                    WHERE (t.isDeleted = 0 OR t.isDeleted IS NULL)
                      AND (t.DLRef IN ({dl_marks}) OR t.DL2Ref IN ({dl_marks}) OR t.DL3Ref IN ({dl_marks}))
                )
                SELECT d.dl, SUM(ISNULL(l.Debtor, 0) - ISNULL(l.Creditor, 0)) AS bal
                FROM (SELECT DISTINCT v AS dl FROM (VALUES {dl_values}) x(v)) d
                LEFT JOIN lines l ON l.DLRef = d.dl OR l.DL2Ref = d.dl OR l.DL3Ref = d.dl
                GROUP BY d.dl
                OPTION(MAXDOP 1)""",
            *(dls * 7),
        )
        for dl, bal in ledger_rows:
            if dl in dls and bal is not None:
                val = Decimal(str(bal))
                if val.is_finite():
                    ledger_by_dl[dl] = str(val)

        chq_rows = _rows(
            connection,
            f"""SELECT q.DLRef,
                    COUNT_BIG(CASE WHEN q.StatusRef IN (1,2,3) AND sl.Name IS NOT NULL AND sl.Name NOT LIKE N'%تضمین%' THEN 1 END),
                    COALESCE(SUM(CASE WHEN q.StatusRef IN (1,2,3) AND sl.Name IS NOT NULL AND sl.Name NOT LIKE N'%تضمین%' THEN q.Price END), 0),
                    COUNT_BIG(CASE WHEN q.StatusRef IN (6,7,10) AND sl.Name IS NOT NULL AND sl.Name NOT LIKE N'%تضمین%' THEN 1 END),
                    COALESCE(SUM(CASE WHEN q.StatusRef IN (6,7,10) AND sl.Name IS NOT NULL AND sl.Name NOT LIKE N'%تضمین%' THEN q.Price END), 0),
                    COUNT_BIG(CASE WHEN sl.Name IS NULL OR (sl.Name NOT LIKE N'%تضمین%' AND (q.Price IS NULL OR q.Price<=0)) THEN 1 END)
                FROM dbo.tblChequeD q WITH (NOLOCK)
                LEFT JOIN dbo.tblSL sl WITH (NOLOCK) ON sl.ID = q.SLRef
                WHERE q.DLRef IN ({dl_marks}) AND q.StatusRef IN (1,2,3,6,7,10)
                GROUP BY q.DLRef
                OPTION(MAXDOP 1)""",
            *dls,
        )
        seen_dl = set()
        for dl, ic_cnt, ic_amt, rt_cnt, rt_amt, unk in chq_rows:
            if dl not in dls or unk != 0:
                continue
            seen_dl.add(dl)
            ic_val = Decimal(str(ic_amt or 0))
            rt_val = Decimal(str(rt_amt or 0))
            if (
                ic_cnt >= 0 and rt_cnt >= 0
                and ic_val.is_finite() and ic_val >= 0
                and rt_val.is_finite() and rt_val >= 0
                and ((ic_cnt == 0) == (ic_val == 0))
                and ((rt_cnt == 0) == (rt_val == 0))
            ):
                cheques_by_dl[dl] = {
                    "in_collection_count": int(ic_cnt),
                    "in_collection_amount": str(ic_val),
                    "total_returned_count": int(rt_cnt),
                    "total_returned_amount": str(rt_val),
                }
        for dl in dls:
            if dl not in seen_dl:
                cheques_by_dl[dl] = {
                    "in_collection_count": 0,
                    "in_collection_amount": "0",
                    "total_returned_count": 0,
                    "total_returned_amount": "0",
                }

    open_app_by_cust = {}
    if cust_ids:
        app_rows = _rows(
            connection,
            f"""SELECT d.CustomerRef, COUNT_BIG(*), COALESCE(SUM(d.FactorPriceP), 0)
                FROM dbo.tblFactorD d WITH (NOLOCK)
                WHERE d.BranchRef=? AND d.CustomerRef IN ({_marks(cust_ids)})
                  AND d.FactorStatus=0
                  AND EXISTS (SELECT 1 FROM dbo.vwFactorDConfirmed v WHERE v.FactorRef=d.ID)
                GROUP BY d.CustomerRef
                OPTION(MAXDOP 1)""",
            branch,
            *cust_ids,
        )
        for cid, cnt, amt in app_rows:
            val = Decimal(str(amt or 0))
            if cid in cust_ids and cnt >= 0 and val.is_finite() and val >= 0 and ((cnt == 0) == (val == 0)):
                open_app_by_cust[cid] = {
                    "open_approved_count": int(cnt),
                    "open_approved_amount": str(val),
                }

    for item, native_id in zip(items, ids):
        if item.get("customer") is None or native_id not in req_cust:
            continue
        cust_id, dl_ref = req_cust[native_id]
        if isinstance(dl_ref, int) and dl_ref > 0:
            item["customer"]["dl_ref"] = dl_ref
        extra = {}
        if dl_ref in ledger_by_dl:
            extra["ledger_balance_rial"] = ledger_by_dl[dl_ref]
        if dl_ref in cheques_by_dl:
            extra.update(cheques_by_dl[dl_ref])
        if cust_id in open_app_by_cust:
            extra.update(open_app_by_cust[cust_id])
        elif cust_id in cust_ids:
            extra.update({"open_approved_count": 0, "open_approved_amount": "0"})
        if extra:
            existing = dict(item.get("customer_finance") or {})
            existing.update(extra)
            item["customer_finance"] = existing


def _attach_prior_orders(connection, branch, ids, items):
    if not ids:
        return
    _verify_object(connection, "dbo.tblFactorF")
    cust_map = {
        native_id: item["customer"]["ref"]
        for item, native_id in zip(items, ids)
        if item.get("customer") and isinstance(item["customer"].get("ref"), int)
    }
    cust_ids = sorted(set(cust_map.values()))
    if not cust_ids:
        return
    rows = _rows(
        connection,
        f"""WITH ranked AS (
                SELECT f.CustomerRef, f.ID, f.Code, f.DateE, f.FactorPriceP,
                       ROW_NUMBER() OVER (PARTITION BY f.CustomerRef ORDER BY f.DateE DESC, f.ID DESC) AS rn
                FROM dbo.tblFactorF f WITH (NOLOCK)
                WHERE f.BranchRef=? AND f.CustomerRef IN ({_marks(cust_ids)})
            )
            SELECT CustomerRef, ID, Code, DateE, FactorPriceP
            FROM ranked WHERE rn <= 10
            ORDER BY CustomerRef, rn
            OPTION(MAXDOP 1)""",
        branch,
        *cust_ids,
    )
    by_cust = defaultdict(list)
    for cid, inv_id, code, dt, total in rows:
        if cid not in cust_ids or dt is None:
            continue
        by_cust[cid].append({
            "ref": f"f:{inv_id}",
            "number": str(code),
            "business_date": dt.isoformat()[:10],
            "total": _dec_str(total),
        })
    for item, native_id in zip(items, ids):
        cid = cust_map.get(native_id)
        if cid and by_cust.get(cid):
            item["prior_orders"] = by_cust[cid][:10]


def _attach_display_names(connection, branch, items):
    rows = _rows(
        connection,
        """SELECT TOP (2) ID,Name
           FROM dbo.tblBranch
           WHERE ID=? OPTION(MAXDOP 1)""",
        branch,
    )

    branch_name = None

    if len(rows) == 1 and rows[0][0] == branch:
        value = str(rows[0][1] or "").strip()
        if value and len(value) <= 250:
            branch_name = value

    candidates = []

    for item in items:
        snapshot = item["approval_snapshot"]
        snapshot["branch_name"] = branch_name

        candidate = snapshot.get("routing_candidate")
        if candidate:
            candidates.append(candidate)

    refs = sorted({
        ref
        for candidate in candidates
        for ref in candidate.get("user_refs", [])
    })

    if not refs or len(refs) > 2000:
        return

    rows = _rows(
        connection,
        f"""SELECT ID,Name FROM dbo.tblUser
            WHERE ID IN ({_marks(refs)})
            OPTION(MAXDOP 1)""",
        *refs,
    )

    names = {}
    seen = set()

    for ref, value in rows:
        if ref not in refs or ref in seen:
            raise ValueError("user name scope conflict")

        seen.add(ref)
        name = str(value or "").strip()

        if name and len(name) <= 250:
            names[ref] = name

    for candidate in candidates:
        candidate["user_names"] = {
            ref: names[ref]
            for ref in candidate.get("user_refs", [])
            if ref in names
        }


def _attach_candidate_users(connection, branch, items):
    candidates = [
        item["approval_snapshot"]["routing_candidate"]
        for item in items
        if item["approval_snapshot"].get("routing_candidate")
    ]

    flow_ids = sorted({
        candidate["flow_id"] for candidate in candidates
    })

    if not flow_ids:
        return

    rows = _rows(
        connection,
        f"""SELECT DISTINCT TOP (2001)
            f.ID,u.UserRef
            FROM dbo.tblFactorFlow f
            JOIN dbo.tblUserFactorFlow u ON u.FlowRef=f.ID
            WHERE f.BranchRef=?
              AND f.Status=1
              AND u.UserRef IS NOT NULL
              AND f.ID IN ({_marks(flow_ids)})
            ORDER BY f.ID,u.UserRef OPTION(MAXDOP 1)""",
        branch,
        *flow_ids,
    )

    if len(rows) > 2000:
        return

    users = defaultdict(set)

    for flow_id, user_ref in rows:
        if flow_id not in flow_ids or user_ref <= 0:
            raise ValueError("candidate user scope conflict")

        users[flow_id].add(user_ref)

    for candidate in candidates:
        refs = sorted(users[candidate["flow_id"]])

        if len(refs) == candidate["configured_users"] and len(refs) <= 100:
            candidate["user_refs"] = refs


def _candidate_from_rules(item, rows):
    snapshot = item["approval_snapshot"]

    if (
        item.get("raw_status") != 0
        or item.get("coverage") != "complete"
        or snapshot["confirmed_in_view"]
    ):
        return None

    active = {
        f["id"]: f for f in snapshot["flows"] if f["active"]
    }

    if len(rows) != len(active) or {r[0] for r in rows} != set(active):
        return None

    confirmed = {
        str(e["number"])
        for e in item["evidence"]
        if e["kind"] == "confirmation"
        and e.get("timestamp")
        and e.get("flow_active")
    }

    groups = defaultdict(list)

    for flow_id, eligibility, user_count, category_count in rows:
        if eligibility != "excluded":
            groups[active[flow_id]["priority"]].append(
                (flow_id, eligibility, user_count, category_count)
            )

    for priority in sorted(groups):
        group = groups[priority]

        # Parallel or alternative stages require authoritative semantics.
        if len(group) != 1:
            return None

        flow_id, eligibility, user_count, category_count = group[0]

        if str(flow_id) in confirmed:
            continue

        if (
            eligibility != "candidate"
            or user_count < 1
            or category_count
        ):
            return None

        return {
            "flow_id": flow_id,
            "name": active[flow_id]["name"],
            "priority": priority,
            "configured_users": user_count,
        }

    return None


def _attach_routing_candidates(connection, branch, ids, items):
    # All external values remain parameter-bound.
    rows = _rows(
        connection,
        f"""SELECT TOP (2001)
            d.ID,
            f.ID,
            CASE
                WHEN f.AllLine=0 AND NOT EXISTS (
                    SELECT 1 FROM dbo.tblFactorFlowLine x
                    WHERE x.FlowRef=f.ID AND x.LineRef=d.LineRef
                ) THEN 'excluded'

                WHEN f.AllPaymentType=0 AND NOT EXISTS (
                    SELECT 1 FROM dbo.tblFactorFlowPaymentType x
                    WHERE x.FlowRef=f.ID AND x.PaymentTypeRef=d.PaymentRef
                ) THEN 'excluded'

                WHEN f.AllPriceType=0 AND NOT EXISTS (
                    SELECT 1 FROM dbo.tblFactorFlowPriceType x
                    WHERE x.FlowRef=f.ID AND x.PriceTypeRef=d.PriceRef
                ) THEN 'excluded'

                WHEN f.LimitPrice>=0
                    AND d.FactorPriceP<f.LimitPrice
                    THEN 'excluded'

                WHEN f.LimitPrice < -1
                    OR f.LimitMasterT NOT IN (-1,0)
                    OR f.CheckStock=1
                    OR f.CheckCustomerSDPMS=1
                    OR f.AutoConfirm=1
                    OR f.WorkTime=1
                    OR f.ReturnRequest=1
                    THEN 'unknown'

                ELSE 'candidate'
            END AS Eligibility,
            (SELECT COUNT(DISTINCT u.UserRef)
             FROM dbo.tblUserFactorFlow u
             WHERE u.FlowRef=f.ID) AS Users,
            (SELECT COUNT(*)
             FROM dbo.tblUserFactorFlow u
             WHERE u.FlowRef=f.ID
               AND u.CategoryRef IS NOT NULL) AS Categories
            FROM dbo.tblFactorD d
            JOIN dbo.tblFactorFlow f
                ON f.BranchRef=d.BranchRef
               AND f.Status=1
            WHERE d.BranchRef=?
              AND d.ID IN ({_marks(ids)})
            ORDER BY d.ID,f.Priority,f.ID
            OPTION(MAXDOP 1)""",
        branch,
        *ids,
    )

    if len(rows) > 2000:
        raise ValueError("approval routing projection exceeds bound")

    grouped = defaultdict(list)

    for row in rows:
        if row[0] not in ids:
            raise ValueError("routing scope conflict")
        grouped[row[0]].append(tuple(row[1:]))

    for item, native_id in zip(items, ids):
        item["approval_snapshot"]["routing_candidate"] = (
            _candidate_from_rules(
                item,
                grouped[native_id],
            )
        )


def _project_customer_finance(rows, ids):
    if len(rows) > len(ids) * 2:
        return {}

    result = {}
    seen = set()
    invalid = set()

    for native_id, dl, credit, count, amount, unknown in rows:

        if native_id not in ids:
            raise ValueError("customer finance scope conflict")

        if native_id in seen:
            invalid.add(native_id)

        seen.add(native_id)

        credit_value = None
        returned_count = None
        returned_amount = None

        if credit is not None:
            value = Decimal(str(credit))

            if value.is_finite() and value >= 0:
                credit_value = str(value)

        if (
            dl is not None
            and unknown == 0
            and count is not None
            and amount is not None
        ):
            value = Decimal(str(amount))

            if (
                count >= 0
                and value.is_finite()
                and value >= 0
                and ((count == 0) == (value == 0))
            ):
                returned_count = int(count)
                returned_amount = str(value)

        if credit_value is not None or returned_count is not None:
            result[native_id] = {
                "credit": credit_value,
                "branch_returned_count": returned_count,
                "branch_returned_amount": returned_amount,
            }

    return {
        key: value
        for key, value in result.items()
        if key not in invalid
    }


def _customer_financial(connection, branch, ids):
    if not ids:
        return {}

    for obj in (
        "dbo.vwCustomer",
        "dbo.tblChequeD",
        "dbo.tblSL",
    ):
        _verify_object(connection, obj)

    rows = _rows(
        connection,
        f"""SELECT TOP ({len(ids) * 2 + 1})
            d.ID,c.DLRef,v.Credit,
            r.ReturnedCount,r.ReturnedAmount,r.UnknownCount
            FROM dbo.tblFactorD d
            JOIN dbo.tblCustomer c
                ON c.ID=d.CustomerRef
               AND c.BranchRef=d.BranchRef
            LEFT JOIN dbo.vwCustomer v
                ON v.ID=c.ID
               AND v.BranchRef=c.BranchRef
            OUTER APPLY (
                SELECT
                    COUNT_BIG(CASE
                        WHEN sl.Name IS NOT NULL
                         AND sl.Name NOT LIKE N'%تضمین%'
                        THEN 1 END) AS ReturnedCount,

                    COALESCE(SUM(CASE
                        WHEN sl.Name IS NOT NULL
                         AND sl.Name NOT LIKE N'%تضمین%'
                        THEN q.Price END),0) AS ReturnedAmount,

                    COUNT_BIG(CASE
                        WHEN sl.Name IS NULL
                         OR (
                            sl.Name NOT LIKE N'%تضمین%'
                            AND (q.Price IS NULL OR q.Price<=0)
                         )
                        THEN 1 END) AS UnknownCount

                FROM dbo.tblChequeD q
                LEFT JOIN dbo.tblSL sl ON sl.ID=q.SLRef
                WHERE q.DLRef=c.DLRef
                  AND q.BranchRef=d.BranchRef
                  AND q.StatusRef IN (6,7,10)
            ) r
            WHERE d.BranchRef=?
              AND d.ID IN ({_marks(ids)})
            ORDER BY d.ID OPTION(MAXDOP 1)""",
        branch,
        *ids,
    )

    return _project_customer_finance(rows, ids)


def _request_finance(connection, branch, ids):
    if not ids:
        return {}

    rows = _rows(
        connection,
        f"""SELECT TOP ({len(ids) * 2 + 1})
            d.ID,d.FactorPriceP,r.FactorPriceP,r.Paid,r.Remain
            FROM dbo.tblFactorD d
            JOIN dbo.vwFactorDRemain r ON r.ID=d.ID
            WHERE d.BranchRef=? AND d.ID IN ({_marks(ids)})
            ORDER BY d.ID OPTION(MAXDOP 1)""",
        branch,
        *ids,
    )

    if len(rows) > len(ids) * 2:
        return {}

    results = {}
    seen = set()
    invalid = set()

    for native_id, total, view_total, paid, remain in rows:
        if native_id not in ids:
            raise ValueError("request finance scope conflict")

        if native_id in seen:
            invalid.add(native_id)

        seen.add(native_id)

        if any(value is None for value in (
            total, view_total, paid, remain
        )):
            invalid.add(native_id)
            continue

        total, view_total, paid, remain = (
            Decimal(str(value))
            for value in (total, view_total, paid, remain)
        )

        if not all(value.is_finite() for value in (
            total, view_total, paid, remain
        )):
            invalid.add(native_id)
            continue

        if total != view_total or total - paid != remain:
            invalid.add(native_id)
            continue

        results[native_id] = {
            "document_total": str(total),
            "paid": str(paid),
            "remain": str(remain),
        }

    return {
        key: value
        for key, value in results.items()
        if key not in invalid
    }


def _approval_snapshots(connection, branch, ids):
    if not ids:
        return {}

    rules = _rows(
        connection,
        """SELECT TOP (101)
            ID,Code,Name,Priority,LimitPrice,Status,AllLine
            FROM dbo.tblFactorFlow
            WHERE BranchRef=?
            ORDER BY Priority,ID OPTION(MAXDOP 1)""",
        branch,
    )

    if len(rules) > 100:
        raise ValueError("Approval configuration exceeds page contract")

    flows = [
        {
            "id": row[0],
            "code": row[1],
            "name": str(row[2] or "").strip(),
            "priority": row[3],
            "limit_price": str(Decimal(str(row[4]))),
            "active": bool(row[5]),
            "all_line": bool(row[6]),
        }
        for row in rules
    ]

    rows = _rows(
        connection,
        f"""SELECT d.ID,d.FactorPrice,d.FactorDiscount,
            d.FactorVat,d.FactorPriceP,d.ConfirmedDateE,
            CASE WHEN EXISTS (
                SELECT 1 FROM dbo.vwFactorDConfirmed v
                WHERE v.FactorRef=d.ID
            ) THEN 1 ELSE 0 END
            FROM dbo.tblFactorD d
            WHERE d.BranchRef=? AND d.ID IN ({_marks(ids)})
            ORDER BY d.ID OPTION(MAXDOP 1)""",
        branch,
        *ids,
    )

    snapshots = {}

    for row in rows:
        if row[0] not in ids or row[0] in snapshots:
            raise ValueError("Approval snapshot scope conflict")

        snapshots[row[0]] = {
            "gross": str(Decimal(str(row[1]))),
            "discount": str(Decimal(str(row[2]))),
            "vat": str(Decimal(str(row[3]))),
            "total": str(Decimal(str(row[4]))),
            "last_confirmation_at": (
                row[5].isoformat() if row[5] else None
            ),
            "confirmed_in_view": bool(row[6]),
            "flows": flows,
        }

    if set(snapshots) != set(ids):
        raise ValueError("Incomplete approval snapshot")

    return snapshots


def _karamad(connection, kind, scope, start, end, after, reference, at, control=None, page_size=SIZE):
    branch = int(scope[2:])
    args = (branch, start, end, reference or after)
    where = "BranchRef=? AND DateE>=? AND DateE<DATEADD(day,1,CAST(? AS date)) AND ID" + ("=?" if reference else ">?")

    open_scan = (
        kind == "approval"
        and not control
        and not os.environ.get("P02_LIVE_KIND")
        and os.environ.get("P02_OPERATIONAL_SYNC_ENABLED") == "1"
        and os.environ.get("P02_APPROVAL_OPEN_SCAN") == "1"
    )

    if open_scan:
        args = (branch, reference or after)
        where = (
            "BranchRef=? AND FactorStatus=0 "
            "AND FiscalYear=(SELECT TOP (1) ID FROM dbo.tblFiscalYear "
            "WHERE CAST(GETDATE() AS date) BETWEEN DateStart AND DateEnd ORDER BY DateStart DESC) "
            "AND (NOT EXISTS ("
            "SELECT 1 FROM dbo.vwFactorDConfirmed v "
            "WHERE v.FactorRef=dbo.tblFactorD.ID"
            ") OR DateE>=DATEADD(day,-30,CAST(GETDATE() AS date))) AND ID" + ("=?" if reference else ">?")
        )
    size = control.root_limit if control else page_size
    cap = size if control else size + 1
    header_query = f"""SELECT TOP ({cap}) ID,Code,FiscalYear,DateE,FactorStatus,BranchRef,CreateDate,RowVer
        FROM dbo.tblFactorD WHERE {where} ORDER BY ID OPTION(MAXDOP 1)"""
    headers = _select(connection, control, "root_documents", header_query, *args)
    page = headers[:size]
    ids = [row[0] for row in page]
    if not ids:
        return [], None, "complete"
    coverage = "partial" if control and len(page) == size else "complete"
    keys = _marks(ids)
    if kind == "order":
        cap = max(1, control.related_left) if control else CHILD_CAP + 1
        invoices = _select(connection, control, "invoices", f"""SELECT TOP ({cap}) ID,FactorDRef,Code,FiscalYear,DateE,
            { "NULL" if control else "ExitRef" },BranchRef
            FROM dbo.tblFactorF WHERE BranchRef=? AND FactorDRef IN ({keys})
            ORDER BY FactorDRef,ID OPTION(MAXDOP 1)""", branch, *ids, related=True)
        target_ids = [row[0] for row in invoices[:CHILD_CAP]]
        include_lines = not control or "quantities" in control.fields
        demand = []
        billed = []
        if include_lines:
            cap = max(1, control.related_left) if control else CHILD_CAP + 1
            demand = _select(connection, control, "request_lines", f"""SELECT TOP ({cap}) FactorRef,[Row],GoodsRef,TotalT
                FROM dbo.tblFactorDLines WHERE FactorRef IN ({keys})
                ORDER BY FactorRef,[Row] OPTION(MAXDOP 1)""", *ids, related=True)
            if target_ids:
                cap = max(1, control.related_left) if control else CHILD_CAP + 1
                billed = _select(connection, control, "invoice_lines", f"""SELECT TOP ({cap}) FactorRef,[Row],GoodsRef,TotalT
                    FROM dbo.tblFactorFLines WHERE FactorRef IN ({_marks(target_ids)})
                    ORDER BY FactorRef,[Row] OPTION(MAXDOP 1)""", *target_ids, related=True)
        if (
            not control
            and os.environ.get("P02_OPERATIONAL_SYNC_ENABLED") == "1"
            and max(len(invoices), len(demand), len(billed)) > CHILD_CAP
        ):
            complete_prefix = _complete_order_prefix(
                page, invoices, demand, billed,
            )

            if complete_prefix and len(complete_prefix) < len(page):
                page = complete_prefix
                ids = [row[0] for row in page]
                allowed = set(ids)
                keys = _marks(ids)

                invoices = [
                    row for row in invoices
                    if row[1] in allowed
                ]

                demand = [
                    row for row in demand
                    if row[0] in allowed
                ]

                target_ids = {
                    row[0] for row in invoices
                }

                billed = [
                    row for row in billed
                    if row[0] in target_ids
                ]

        projection_cap = CHILD_CAP

        if (
            not control
            and os.environ.get("P02_OPERATIONAL_SYNC_ENABLED") == "1"
            and len(page) == 1
            and max(len(invoices), len(demand), len(billed)) > CHILD_CAP
        ):
            invoices, demand, billed = _read_large_order(
                connection, branch, page[0][0],
            )
            projection_cap = OP_CASE_LIMIT

        if (control and control.truncated) or max(len(invoices), len(demand), len(billed)) > projection_cap:
            coverage = "partial"

        items, coverage = _verified_invoice_projection(
            page,
            invoices[:projection_cap],
            include_lines,
            coverage,
            at,
            scope,
            demand[:projection_cap],
            billed[:projection_cap],
        )
        if not control and os.environ.get("P02_OPERATIONAL_SYNC_ENABLED") == "1":
            try:
                _attach_order_metadata_and_amounts(connection, branch, ids, items)
            except Exception:
                logging.getLogger(__name__).warning("Optional order metadata unavailable")
            if include_lines:
                try:
                    _attach_order_line_details(connection, branch, ids, items)
                except Exception:
                    logging.getLogger(__name__).warning("Optional order line details unavailable")
                try:
                    _attach_order_branch_stock(connection, branch, items)
                except Exception:
                    logging.getLogger(__name__).warning("Optional order branch stock unavailable")
    else:
        actor_column = "s.UserRef" if not control or "approval_actor" in control.fields else "NULL"
        cap = max(1, control.related_left) if control else CHILD_CAP + 1
        events = _select(connection, control, "recorded_confirmations", f"""SELECT TOP ({cap}) s.FactorRef,s.FlowRef,{actor_column},s.DateE,f.Priority,f.Status
             FROM dbo.tblFactorDConfirm s JOIN dbo.tblFactorFlow f ON f.ID=s.FlowRef
             WHERE f.BranchRef=? AND s.FactorRef IN ({keys}) ORDER BY s.FactorRef,s.FlowRef OPTION(MAXDOP 1)""",
                         branch, *ids, related=True)
        if (control and control.truncated) or len(events) > CHILD_CAP:
            coverage = "partial"
        by_request = defaultdict(list)
        for event in events[:CHILD_CAP]:
            by_request[event[0]].append({
                "kind": "confirmation", "ref": f"confirmation:{event[0]}:{event[1]}", "number": str(event[1]),
                "actor_ref": event[2], "timestamp": event[3].isoformat() if event[3] else None,
                "flow_priority": event[4], "flow_active": event[5],
            })
        items = [_case(kind, scope, row, at, coverage, "recorded", by_request[row[0]]) for row in page]

        if not control and os.environ.get("P02_OPERATIONAL_SYNC_ENABLED") == "1":
            snapshots = _approval_snapshots(connection, branch, ids)

            for item, native_id in zip(items, ids):
                item["approval_snapshot"] = snapshots[native_id]

            try:
                _attach_confirmation_actor_names(connection, items)
            except Exception:
                logging.getLogger(__name__).warning("Optional confirmation actor names unavailable")

            try:
                _attach_approval_header_meta(connection, branch, ids, items)
            except Exception:
                logging.getLogger(__name__).warning("Optional approval header metadata unavailable")

            try:
                _attach_approval_lines(connection, branch, ids, items)
            except Exception:
                logging.getLogger(__name__).warning("Optional approval lines unavailable")

            if coverage == "complete":
                _attach_routing_candidates(
                    connection, branch, ids, items,
                )
                _attach_candidate_users(connection, branch, items)
                _attach_display_names(connection, branch, items)
    if not control and os.environ.get("P02_OPERATIONAL_SYNC_ENABLED") == "1" and os.environ.get("P02_CUSTOMER_ENABLED") == "1":
        customer_rows = _rows(connection, f"""SELECT req.ID,c.ID,c.Code,c.Name
            FROM dbo.tblFactorD req JOIN dbo.tblCustomer c ON c.ID=req.CustomerRef AND c.BranchRef=req.BranchRef
            WHERE req.BranchRef=? AND req.ID IN ({keys}) OPTION(MAXDOP 1)""", branch, *ids)
        customers = {row[0]: {"ref": row[1], "code": str(row[2] or "").strip(), "name": str(row[3] or "").strip()}
                     for row in customer_rows}
        for item, native_id in zip(items, ids):
            item["customer"] = customers.get(native_id)

        if kind == "approval" and coverage == "complete":
            financial = _request_finance(connection, branch, ids)

            for item, native_id in zip(items, ids):
                value = financial.get(native_id)

                if (
                    value is not None
                    and Decimal(value["document_total"])
                    == Decimal(item["approval_snapshot"]["total"])
                ):
                    item["request_finance"] = value

            try:
                customer_finance = _customer_financial(
                    connection, branch, ids
                )
            except Exception:
                logging.getLogger(__name__).warning(
                    "Optional approval customer finance unavailable"
                )
                customer_finance = {}

            for item, native_id in zip(items, ids):
                if item.get("customer") is not None:
                    value = customer_finance.get(native_id)

                    if value is not None:
                        item["customer_finance"] = value

            try:
                _enrich_customer_ledger_and_exposure(connection, branch, ids, items)
            except Exception:
                logging.getLogger(__name__).warning(
                    "Optional approval customer ledger/exposure unavailable"
                )

            try:
                _attach_prior_orders(connection, branch, ids, items)
            except Exception:
                logging.getLogger(__name__).warning(
                    "Optional approval customer prior orders unavailable"
                )
    # Do not publish a page as complete when its header partition changed during the reads.
    recheck = header_query.replace("ORDER BY ID", f"AND ID IN ({keys}) ORDER BY ID") if control else header_query
    if headers != _select(connection, control, "root_recheck", recheck, *args, *(ids if control else [])):
        return [], None, "partial"
    return items, ids[-1] if not control and len(headers) > len(page) else None, coverage


def _supply(connection, scope, start, end, after, reference, at, control=None, page_size=SIZE):
    customer = int(scope[2:])
    args = (customer, start, end, reference or after)
    where = "CustomerRef=? AND [Date]>=? AND [Date]<DATEADD(day,1,CAST(? AS date)) AND OrderID" + ("=?" if reference else ">?")
    size = control.root_limit if control else page_size
    cap = size if control else size + 1
    header_query = f"""SELECT TOP ({cap}) OrderID,Number,FiscalYearRef,[Date],State,CustomerRef,CreationDate,[Version]
        FROM SLS3.[Order] WHERE {where} ORDER BY OrderID OPTION(MAXDOP 1)"""
    rows = _select(connection, control, "root_documents", header_query, *args)
    page = rows[:size]
    ids = [row[0] for row in page]
    if not ids:
        return [], None, "complete"
    cap = max(1, control.related_left) if control else CHILD_CAP + 1
    bridge = _select(connection, control, "typed_permit_voucher_links", f"""SELECT TOP ({cap}) d.OrderRef,p.IssuePermitID,p.Number,p.[Date],p.State,
        h.InventoryVoucherID,h.Number,h.[Date],h.State
        FROM SLS3.OrderItemProductDetail d
        JOIN LGS3.IssuePermitItem pi ON pi.ReferenceRef=d.OrderItemProductDetailID AND pi.ReferenceType=1 AND pi.PartRef=d.PartRef
        JOIN LGS3.IssuePermit p ON p.IssuePermitID=pi.IssuePermitRef
        LEFT JOIN (
            LGS3.InventoryVoucherItem vi JOIN LGS3.InventoryVoucher h ON h.InventoryVoucherID=vi.InventoryVoucherRef AND h.State=2
            JOIN LGS3.InventoryVoucherSpecification spec ON spec.InventoryVoucherSpecificationID=h.InventoryVoucherSpecificationRef
                AND spec.Direction=2 AND spec.TypeOfEffectOnStock=1 AND spec.IsReturn=0
        ) ON vi.ReferenceRef=pi.IssuePermitItemID AND vi.ReferenceType=4 AND vi.PartRef=pi.PartRef
        WHERE d.OrderRef IN ({_marks(ids)})
        ORDER BY d.OrderRef,pi.IssuePermitItemID,vi.InventoryVoucherItemID OPTION(MAXDOP 1)""", *ids, related=True)
    details = []
    if not control or "quantities" in control.fields:
        cap = max(1, control.related_left) if control else CHILD_CAP + 1
        details = _select(connection, control, "order_details", f"""SELECT TOP ({cap}) d.OrderRef,d.OrderItemProductDetailID,d.PartRef,
            d.MajorUnitQuantity,part.MajorUnitRef FROM SLS3.OrderItemProductDetail d
            JOIN LGS3.Part part ON part.PartID=d.PartRef WHERE d.OrderRef IN ({_marks(ids)})
            ORDER BY d.OrderRef,d.OrderItemProductDetailID OPTION(MAXDOP 1)""", *ids, related=True)
    by_detail = defaultdict(list)
    for row in details[:CHILD_CAP]:
        line = _line(row)
        line["unit"] = f"rk-major:{row[4]}" if row[4] else None
        by_detail[row[0]].append(line)
    by_order = defaultdict(dict)
    for row in bridge[:CHILD_CAP]:
        permit_ref = f"p:{row[1]}"
        by_order[row[0]][permit_ref] = {
            "kind": "permit", "ref": permit_ref, "number": str(row[2]), "date": row[3].isoformat()[:10], "raw_status": row[4],
        }
        if row[5] is not None:
            voucher_ref = f"v:{row[5]}"
            by_order[row[0]][voucher_ref] = {
                "kind": "outbound_voucher", "ref": voucher_ref, "number": str(row[6]),
                "date": row[7].isoformat()[:10], "raw_status": row[8],
            }
    recheck = header_query.replace("ORDER BY OrderID", f"AND OrderID IN ({_marks(ids)}) ORDER BY OrderID") if control else header_query
    if rows != _select(connection, control, "root_recheck", recheck, *args, *(ids if control else [])):
        return [], None, "partial"
    complete = max(len(bridge), len(details)) <= CHILD_CAP and all(len(evs) <= CHILD_CAP for evs in by_order.values())
    if control and (control.truncated or len(page) == size):
        complete = False
    coverage = "complete" if complete else "partial"
    items = [
        _case("supply", scope, row, at, coverage, "recorded", list(by_order[row[0]].values())[:CHILD_CAP], by_detail[row[0]])
        for row in page
    ]
    if not control and os.environ.get("P02_OPERATIONAL_SYNC_ENABLED") == "1":
        try:
            _attach_supply_details(connection, customer, ids, items)
        except Exception:
            logging.getLogger(__name__).warning("Optional supply details unavailable")
    return items, ids[-1] if not control and len(rows) > size else None, coverage


def _parse_karamad_scopes(request: Request, scopes: str, date_from: date, date_to: date) -> list[str]:
    scope_list = [s.strip() for s in scopes.split(",") if s.strip()]
    if not 1 <= len(scope_list) <= 30 or any(not re.fullmatch(r"^k:[1-9]\d{0,9}$", sc) for sc in scope_list):
        raise HTTPException(422, detail="P02_SCOPE_OR_WINDOW")
    for sc in scope_list:
        _authorize(request, "order", sc)
    if not 0 <= (date_to - date_from).days <= 31:
        raise HTTPException(422, detail="P02_SCOPE_OR_WINDOW")
    if request.scope.get("app") is app or bool(os.environ.get("P02_LIVE_KIND")):
        raise HTTPException(404, detail="P02_SOURCE_NOT_FOUND")
    return scope_list


@router.get("/field-visits")
def field_visits(
    request: Request,
    scopes: str = Query(min_length=3, max_length=300),
    date_from: date = Query(...),
    date_to: date = Query(...),
    day: date | None = None,
    visitor_id: int | None = Query(default=None, gt=0, le=2_147_483_647),
    include_customer: bool = False,
):
    scope_list = _parse_karamad_scopes(request, scopes, date_from, date_to)
    if day is not None and not (date_from <= day <= date_to):
        raise HTTPException(422, detail="P02_SCOPE_OR_WINDOW")
    try:
        connection = _connection("order")
        try:
            return p02_field.query_field_visits(
                connection,
                scope_list,
                date_from,
                date_to,
                day=day,
                visitor_id=visitor_id,
                include_customer=include_customer,
            )
        finally:
            connection.close()
    except Exception:
        raise HTTPException(503, detail="P02_SOURCE_UNAVAILABLE") from None


@router.get("/stock-watch")
def stock_watch(
    request: Request,
    scopes: str = Query(min_length=3, max_length=300),
    date_from: date = Query(...),
    date_to: date = Query(...),
    horizon_days: int = Query(default=180, ge=30, le=365),
    include_customer: bool = False,
    include_expiry: bool = False,
):
    scope_list = _parse_karamad_scopes(request, scopes, date_from, date_to)
    rconn = None
    expiry_status = "not_requested"
    if include_expiry:
        if os.environ.get("P02_RAHKARAN_ENABLED") == "1":
            try:
                rconn = _connection("supply")
            except Exception:
                rconn = None
                expiry_status = "unavailable"
        else:
            expiry_status = "disabled"
    try:
        kconn = _connection("order")
        try:
            return p02_watch.query_stock_watch(
                kconn,
                scope_list,
                date_from,
                date_to,
                horizon_days=horizon_days,
                include_customer=include_customer,
                rconn=rconn,
                expiry_status=expiry_status,
            )
        finally:
            kconn.close()
    except Exception:
        raise HTTPException(503, detail="P02_SOURCE_UNAVAILABLE") from None
    finally:
        if rconn is not None:
            rconn.close()


@router.get("/{kind}")
def feed(
    request: Request,
    kind: Literal["order", "approval", "supply"],
    start: date,
    end: date,
    scope: str = Query(pattern=SCOPE),
    after: int = Query(default=0, ge=0, le=9_223_372_036_854_775_807),
    reference: int | None = Query(default=None, gt=0, le=9_223_372_036_854_775_807),
    page_size: int = Query(default=SIZE, ge=1, le=SIZE),
):
    _authorize(request, kind, scope)
    if not 0 <= (end - start).days <= 31 or (kind == "supply") != scope.startswith("r:") or (after and reference):
        raise HTTPException(422, detail="P02_SCOPE_OR_WINDOW")
    if kind != "supply" and (int(scope[2:]) > 2_147_483_647 or (reference or after) > 2_147_483_647):
        raise HTTPException(422, detail="P02_SCOPE_OR_WINDOW")
    controlled = request.scope.get("app") is app or bool(os.environ.get("P02_LIVE_KIND"))
    if page_size != SIZE and (controlled or os.environ.get("P02_OPERATIONAL_SYNC_ENABLED") != "1"):
        raise HTTPException(422, detail="P02_SCOPE_OR_WINDOW")
    control = ControlledRead(kind, scope, start, end, after, reference) if controlled else None
    if control:
        control.claim(request.headers.get("x-exir-p02-manual-limit"))
    at = datetime.now(timezone.utc).isoformat()
    status = "source_unavailable"
    try:
        connection = _connection(kind, control) if control else _connection(kind)
        try:
            if kind == "supply":
                items, next_key, coverage = _supply(connection, scope, start, end, after, reference, at, control, page_size)
            else:
                items, next_key, coverage = _karamad(connection, kind, scope, start, end, after, reference, at, control, page_size)
        finally:
            connection.close()
        if control:
            control.metrics.update(projected_roots=len(items), coverage=coverage)
        status = "ok"
    except Exception as exc:
        if control:
            status = technical_error(exc)
        raise HTTPException(503, detail="P02_SOURCE_UNAVAILABLE") from None
    finally:
        if control:
            try:
                control.finish(status)
            except OSError:
                raise HTTPException(503, detail="P02_EVALUATION_METRICS_UNAVAILABLE") from None
    return {"items": items, "after": next_key, "coverage": coverage, "observed_at": at}


# A constrained composition for owner-controlled evaluation. No other Sales routes are exposed here.
app = FastAPI(title="EXIR P02 Source", docs_url=None, redoc_url=None, openapi_url=None)
app.include_router(router)


@app.get("/status")
def source_ready(request: Request):
    if not request.client or request.client.host != "127.0.0.1":
        raise HTTPException(404, detail="P02_SOURCE_NOT_FOUND")
    return {"ready": True}

