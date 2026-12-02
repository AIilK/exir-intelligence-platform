import { Link, Navigate, useNavigate, useParams } from 'react-router-dom'
import FinanceDashboard from '@finance/dashboard-client.tsx'
import { useAuth } from '@finance/auth/auth.tsx'
import { salesSlots } from '@finance/sales/sales-overview.tsx'
import RequestDaysAttention from './requestDays.jsx'

// بلوک «نیازمند توجه» (ویزیتورهای کم‌درخواست) داخل خلاصه مدیریتی فروش، بعد از «فروش ماه»
salesSlots.attention = RequestDaysAttention

// Views of the finance command center (dashboard-client.tsx `View` type).
const VIEWS = new Set([
  'overview', 'management', 'sales', 'users', 'customers', 'cheques', 'receivedCheques', 'issuedCheques', 'liquidity',
  'inventoryPricing', 'purchaseDocs', 'payables', 'expenses', 'pnl',
  'cashBank', 'companyPayments', 'collections', 'distribution',
  'representatives', 'alerts', 'history', 'performance', 'settings', 'whatsapp',
])

// customer-facing finance pages → the combined files that put the same customers next to their sales
const CUSTOMER_VIEWS = new Set(['customers', 'receivedCheques', 'collections', 'representatives', 'distribution'])

/** The original finance dashboard, unchanged, with its own sidebar hidden and its page picked by the URL. */
export default function FinanceView() {
  const { view } = useParams()
  const nav = useNavigate()
  const look = useAuth().profile.user.preferences || {}
  if (!VIEWS.has(view)) return <Navigate to="/finance/management" replace />
  return (
    <>
      {CUSTOMER_VIEWS.has(view) && (
        <div className="u-crosslink u-crosslink-top">
          <div>
            <b>طرف فروش همین مشتریان</b>
            <small>پرونده‌های یکپارچه: فروش هر نماینده راهکاران یا هیبرید کارآمد کنار مطالبات و چک‌هایش</small>
          </div>
          <div className="u-row-gap">
            <Link className="u-btn" to="/files/rahkaran">نمایندگان راهکاران ←</Link>
            <Link className="u-btn ghost" to="/files/hybrids">هیبریدها ←</Link>
          </div>
        </div>
      )}
      {/* data-view lets unified.css hide what moved to the manager page (agent reports on «management») */}
      {/* data-theme / data-wallpaper: تم هر کاربر (theme.css زیر .fin-scope است، نه روی html) */}
      <div className="fin-scope fin-embedded" data-view={view} data-theme={look.theme || 'teal'} data-wallpaper={look.wallpaper || 'none'}>
        <FinanceDashboard view={view} onViewChange={(v) => nav(`/finance/${v}`)} />
      </div>
    </>
  )
}
