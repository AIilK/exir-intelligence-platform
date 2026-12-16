"""Optional Stage 20B read-only aggregates for the approved Karamad cohort."""

from datetime import date
import json
import os

from p02_controlled import ControlledRead, EvaluationStop, technical_error
from p02_source import _connection, _select


def main():
    scope = os.environ["P02_LIVE_SCOPE"]
    start = date.fromisoformat(os.environ["P02_LIVE_START"])
    end = date.fromisoformat(os.environ["P02_LIVE_END"])
    control = ControlledRead("order", scope, start, end, 0, None)
    control.claim()
    connection = None
    status = "source_unavailable"
    try:
        connection = _connection("order", control)
        names = ("dbo.tblFactorDAssign", "dbo.vwFactorDConfirmed", "dbo.tblFactorB", "dbo.tblExit")
        values = ",".join("(CAST(? AS nvarchar(128)))" for _ in names)
        grants = _select(connection, control, "object_grants", f"""
            SELECT HAS_PERMS_BY_NAME(n,'OBJECT','SELECT'), HAS_PERMS_BY_NAME(n,'OBJECT','INSERT'),
              HAS_PERMS_BY_NAME(n,'OBJECT','UPDATE'), HAS_PERMS_BY_NAME(n,'OBJECT','DELETE'),
              HAS_PERMS_BY_NAME(n,'OBJECT','ALTER'), HAS_PERMS_BY_NAME(n,'OBJECT','CONTROL')
            FROM (VALUES {values}) a(n)""", *names)
        if len(grants) != len(names) or any(row[0] != 1 or any(bit != 0 for bit in row[1:]) for row in grants):
            raise EvaluationStop("object_permissions_denied")
        counts = _select(connection, control, "supplemental_aggregates", f"""
            WITH roots AS (
                SELECT TOP ({control.root_limit}) ID,BranchRef FROM dbo.tblFactorD
                WHERE BranchRef=? AND DateE>=? AND DateE<DATEADD(day,1,CAST(? AS date))
                ORDER BY ID)
            SELECT COUNT(*), SUM(has_assignment), SUM(in_confirmed_view), SUM(has_return), SUM(has_exit)
            FROM (
                SELECT CASE WHEN EXISTS (SELECT 1 FROM dbo.tblFactorDAssign a WHERE a.FactorRef=d.ID)
                            THEN 1 ELSE 0 END AS has_assignment,
                       CASE WHEN EXISTS (SELECT 1 FROM dbo.vwFactorDConfirmed c WHERE c.FactorRef=d.ID)
                            THEN 1 ELSE 0 END AS in_confirmed_view,
                       CASE WHEN EXISTS (SELECT 1 FROM dbo.tblFactorF f JOIN dbo.tblFactorB r
                            ON r.FactorFRef=f.ID AND r.BranchRef=f.BranchRef
                            WHERE f.FactorDRef=d.ID AND f.BranchRef=d.BranchRef)
                            THEN 1 ELSE 0 END AS has_return,
                       CASE WHEN EXISTS (SELECT 1 FROM dbo.tblFactorF f JOIN dbo.tblExit e ON e.ID=f.ExitRef
                            WHERE f.FactorDRef=d.ID AND f.BranchRef=d.BranchRef)
                            THEN 1 ELSE 0 END AS has_exit
                FROM roots d
            ) evidence OPTION(MAXDOP 1)
        """, int(scope[2:]), start, end)[0]
        label = ("roots", "with_assignment", "in_confirmed_view", "with_related_return", "with_exit_reference")
        result = dict(zip(label, (int(value or 0) for value in counts)))
        result["coverage"] = "partial" if result["roots"] == control.root_limit else "complete"
        status = "ok"
    except Exception as error:
        status = technical_error(error)
        result = {}
    finally:
        if connection is not None:
            connection.close()
        control.finish(status)
    print(json.dumps(result))


if __name__ == "__main__":
    main()
