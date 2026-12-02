import { useAuth } from '@finance/auth/auth.tsx'
import { rahkaranOnlineBalance, splitKaramadBalance } from '@finance/management/receivables-split.ts'
import { isNum, useJson } from './data.js'
import { Kpi } from './ui.jsx'

export const SUMMARY_URL = '/api/v1/finance/receivables-summary'
export const KARAMAD_RETURN_URL = '/api/v1/finance/karamad-return-balance'
export const RECEIVABLE_DETAILS = {
  'karamad-balance': { system: 'karamad', label: 'مانده حساب کارآمد به‌جز زنجیره‌ای' },
  'karamad-chain': { system: 'karamad', label: 'مانده حساب زنجیره‌ای' },
  'karamad-returned': { system: 'karamad', label: 'چک‌های برگشتی کارآمد' },
  'rahkaran-balance': { system: 'rahkaran', label: 'مانده حساب راهکاران بدون اینترنتی' },
  'rahkaran-online': { system: 'rahkaran', label: 'مانده حساب راهکاران اینترنتی' },
  'rahkaran-returned': { system: 'rahkaran', label: 'چک‌های برگشتی راهکاران' },
}

export const receivableDetailView = (key) => key.endsWith('-returned') ? 'receivedCheques' : 'customers'
export const receivableDetailPath = (key) => `/finance/${receivableDetailView(key)}/receivables/${key}`

export default function FileReceivablesKpis({ system, scopeNote }) {
  const { can } = useAuth()
  const isKaramad = system === 'karamad'
  const showReturnReport = isKaramad && (can('receivedCheques') || can('management'))
  const returnReport = useJson(showReturnReport ? KARAMAD_RETURN_URL : null)
  const { data, loading } = useJson(`${SUMMARY_URL}?system=${system}`)
  const source = data?.[system]
  const splitBalance = isKaramad ? splitKaramadBalance(source).chainBalance : rahkaranOnlineBalance(source)
  const balanceCards = isKaramad
    ? ['karamad-balance', 'karamad-chain']
    : ['rahkaran-balance', 'rahkaran-online']
  const returnedKey = `${system}-returned`
  const returned = isKaramad ? returnReport.data?.remaining_rial : source?.returned_rial
  const returnedLoading = isKaramad ? returnReport.loading : loading

  return <>
    {balanceCards.map((key, index) => (
      <Kpi key={key} label={RECEIVABLE_DETAILS[key].label} domain="مالی"
        rial={source ? (index === 0 ? source.balance_rial - splitBalance : splitBalance) : undefined}
        to={can('customers') || can('management') ? receivableDetailPath(key) : undefined}
        note={source ? scopeNote : (loading ? 'در حال دریافت…' : 'مانده حساب در دسترس نیست')} />
    ))}
    <Kpi label={RECEIVABLE_DETAILS[returnedKey].label} domain="مالی" rial={returned}
      to={can(isKaramad ? 'receivedCheques' : 'customers') || can('management') ? receivableDetailPath(returnedKey) : undefined}
      note={isNum(returned) ? scopeNote : (returnedLoading ? 'در حال دریافت…' : 'مانده چک‌های برگشتی در دسترس نیست')} />
  </>
}
