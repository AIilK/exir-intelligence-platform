import { useState } from 'react'
import { Link, Navigate, useParams } from 'react-router-dom'
import { useAuth } from '@finance/auth/auth.tsx'
import { isRahkaranOnline, splitKaramadBalance } from '@finance/management/receivables-split.ts'
import { KARAMAD_RETURN_URL, RECEIVABLE_DETAILS, SUMMARY_URL, receivableDetailPath, receivableDetailView } from '../FileReceivablesKpis.jsx'
import { faDigits, moneyText, mtLabel, useJson } from '../data.js'
import { Card, Mt, PageHead, Pending } from '../ui.jsx'

export default function ReceivableDetail() {
  const { view, detail } = useParams()
  if (!Object.hasOwn(RECEIVABLE_DETAILS, detail) || receivableDetailView(detail) !== view) {
    return <Navigate to="/files/hybrids" replace />
  }
  return <Report key={detail} detail={detail} view={view} />
}

function Report({ detail, view }) {
  const { can, hasModule } = useAuth()
  const { system, label } = RECEIVABLE_DETAILS[detail]
  const isKaramad = system === 'karamad'
  const isKaramadReturn = detail === 'karamad-returned'
  const state = useJson(isKaramadReturn ? KARAMAD_RETURN_URL : `${SUMMARY_URL}?system=${system}`)
  const source = isKaramadReturn ? state.data : state.data?.[system]
  const back = isKaramad ? '/files/hybrids' : '/files/rahkaran'
  const branchDetails = can('customers') || hasModule('sales')
  let rows = []
  let total

  if (source && isKaramadReturn) {
    rows = source.rows.map((row) => ({
      key: `${row.branch_id}-${row.dl_ref}`, group: row.branch_name,
      name: row.customer_name, code: row.customer_code, amount: row.remaining_rial,
    }))
    total = source.remaining_rial
  } else if (source && isKaramad) {
    const { chainBranches, chainBalance } = splitKaramadBalance(source)
    const chain = detail === 'karamad-chain'
    rows = source.branches.filter((row) => chainBranches.includes(row) === chain).map((row) => ({
      key: row.branch_id, branchId: row.branch_id, name: row.branch_name, amount: row.balance_rial,
    }))
    total = chain ? chainBalance : source.balance_rial - chainBalance
  } else if (source) {
    const returned = detail === 'rahkaran-returned'
    const online = detail === 'rahkaran-online'
    const customers = source.customers.filter((row) => returned || isRahkaranOnline(row) === online)
    rows = customers.map((row) => ({
      key: row.code, code: row.code, name: row.name, amount: returned ? row.returned_rial : row.balance_rial,
      href: can('customers') && row.code ? `/finance/customers?c=${encodeURIComponent(row.code)}` : undefined,
    }))
    total = returned ? source.returned_rial : rows.reduce((sum, row) => sum + row.amount, 0)
  }

  return <div className="u-page">
    <PageHead crumb={view === 'receivedCheques' ? 'مالی / چک‌های دریافتی' : 'مالی / پرونده مشتری'} title={label}
      desc={isKaramadReturn ? 'مانده تسویه‌نشده چک‌های برگشتی نزد مشتری با سررسید ۱۴۰۵ و سه چک انتقالی مشخص از ۱۴۰۴' : undefined}>
      {can(view) && <Link className="u-btn ghost" to={`/finance/${view}`}>{view === 'receivedCheques' ? 'چک‌های دریافتی' : 'پرونده مشتری'}</Link>}
      <Link className="u-btn" to={back}>بازگشت به پرونده‌ها</Link>
    </PageHead>
    <nav className="u-row-gap" aria-label="جزئیات مطالبات">
      {Object.entries(RECEIVABLE_DETAILS).filter(([key, item]) =>
        item.system === system && (can('management') || can(key === 'karamad-returned' ? 'receivedCheques' : 'customers'))
      ).map(([key, item]) => (
        <Link key={key} className={key === detail ? 'u-btn' : 'u-btn ghost'}
          aria-current={key === detail ? 'page' : undefined} to={receivableDetailPath(key)}>{item.label}</Link>
      ))}
    </nav>
    <Card title={source ? `جمع مانده · ${moneyText(total)}` : 'ریز مانده'}>
      {source ? <ReportTable rows={rows} byBranch={isKaramad && !isKaramadReturn} showGroup={isKaramadReturn} branchDetails={branchDetails} />
        : <Pending state={state.loading ? state : { error: state.error || 'گزارش در دسترس نیست' }} label="ریز مانده" />}
    </Card>
  </div>
}

function ReportTable({ rows, byBranch = false, showGroup = false, branchDetails = false }) {
  const shown = rows.filter((row) => row.amount !== 0).sort((a, b) => b.amount - a.amount)
  if (!shown.length) return <p className="u-note">مانده‌ای در این بخش ثبت نشده است.</p>
  return <div className="u-table-wrap"><table className="u-table">
    <thead><tr>{showGroup && <th scope="col">شعبه</th>}<th scope="col">{byBranch ? 'شعبه' : 'مشتری'}</th><th scope="col">مانده ({mtLabel()})</th></tr></thead>
    <tbody>{shown.map((row) => <tr key={row.key}>
      {showGroup && <td>{row.group || 'شعبه نامشخص'}</td>}
      <td>{row.href ? <Link className="u-row-link" to={row.href}>{row.name}</Link>
        : branchDetails && row.branchId != null ? <BranchDetail id={row.branchId} name={row.name} />
        : row.name || 'نامشخص'}
        {row.code && <small className="u-sub">{faDigits(row.code)}</small>}</td>
      <td><Mt rial={row.amount} /></td>
    </tr>)}</tbody>
  </table></div>
}

function BranchDetail({ id, name }) {
  const [open, setOpen] = useState(false)
  return <details onToggle={(event) => setOpen(event.currentTarget.open)}>
    <summary>{name}</summary>
    {open && <BranchCustomers id={id} />}
  </details>
}

function BranchCustomers({ id }) {
  const state = useJson(`/api/v1/finance/sales-network/branches/${id}/debt-detail`)
  if (!state.data) return <Pending state={state} label="مشتریان شعبه" height={48} />
  return <ReportTable rows={state.data.customers.map((row) => ({
    key: row.dl_ref, code: row.customer_code, name: row.customer_name,
    amount: row.debt_rial - row.returned_cheque_rial,
  }))} />
}
