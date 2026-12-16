import React, { lazy, Suspense } from 'react'
import ReactDOM from 'react-dom/client'
import { BrowserRouter, Routes, Route, Navigate } from 'react-router-dom'
import 'vazirmatn/Vazirmatn-font-face.css'
// source apps' global styles — scoped to .sales-scope / .fin-scope at build time
import '@sales/styles.css'
import '@finance/globals.css'
import '@finance/agent.css'
import './unified.css'
import '@finance/auth/auth.css'
import AuthGate, { installAuthFetch } from '@finance/auth/auth.tsx'
import { AppProvider } from '@sales/lib.jsx'
import Shell from './Shell.jsx'
import SalesFrame from './SalesFrame.jsx'

// هر صفحه یک فایل جدا (chunk) است و فقط وقتی کاربر به آن صفحه می‌رود دانلود می‌شود؛
// پس صفحه اول به‌جای کل اپ فقط بخش مشترک (پوسته، ورود، هشدارها) را می‌گیرد.
const lazyCache = new Map()
const page = (load, name = 'default') => {
  const key = `${load}|${name}`
  if (!lazyCache.has(key)) lazyCache.set(key, lazy(() => load().then((m) => ({ default: m[name] }))))
  const C = lazyCache.get(key)
  return <Suspense fallback={<div className="u-page-loading">در حال بارگذاری…</div>}><C /></Suspense>
}
const ManagerOverview = () => import('./pages/ManagerOverview.jsx')
const HybridList = () => import('./pages/HybridList.jsx')
const HybridTargets = () => import('./pages/HybridTargets.jsx')
const HybridFile = () => import('./pages/HybridFile.jsx')
const VisitorFile = () => import('./pages/VisitorFile.jsx')
const RahkaranList = () => import('./pages/RahkaranList.jsx')
const RahkaranFile = () => import('./pages/RahkaranFile.jsx')
const FinanceView = () => import('./FinanceView.jsx')
const ReceivableDetail = () => import('./pages/ReceivableDetail.jsx')
const Reconciliation = () => import('./pages/Reconciliation.jsx')
const Contracts = () => import('./pages/Contracts.jsx')
const ExcelReports = () => import('./pages/ExcelReports.jsx')
const ProductionForecast = () => import('./pages/ProductionForecast.jsx')
const ForecastMrp = () => import('./pages/ForecastMrp.jsx')
const SalesOverview = () => import('@sales/pages/Overview.jsx')
const SalesProgress = () => import('@sales/pages/SalesProgress.jsx')
const Hybrid = () => import('@sales/pages/Hybrid.jsx')
const HybridOperations = () => import('./pages/p02/HybridOperations.jsx')
const Team = () => Promise.all([import('@sales/pages/Team.jsx'), import('./requestDays.jsx')])
  .then(([{ default: TeamPage }, { default: RequestDaysAttention }]) => ({
    default: () => <TeamPage attention={<RequestDaysAttention />} />,
  }))
const Products = () => import('@sales/pages/Products.jsx')
const Customers = () => import('@sales/pages/Customers.jsx')
const Analysis = () => import('@sales/pages/Analysis.jsx')
const Inventory = () => import('@sales/pages/Inventory.jsx')
const Detail = () => import('@sales/pages/Detail.jsx')
const DataSource = () => import('@sales/pages/DataSource.jsx')
const Rahkaran = () => import('@sales/pages/Rahkaran.jsx')
const B2BWorkspace = () => import('@sales/pages/B2BWorkspace.jsx')
const RahkaranReports = () => import('@sales/pages/RahkaranReports.jsx')
const RahkaranCompare = () => import('@sales/pages/RahkaranCompare.jsx')
const Reorder = () => import('@sales/pages/Reorder.jsx')
const Export = () => import('@sales/pages/Export.jsx')
const ExportPreview = () => import('@sales/pages/ExportPreview.jsx')
const FinanceDiscounts = () => import('@sales/pages/FinanceDiscounts.jsx')
const HybridInvoiceReconciliation = () => import('./pages/HybridInvoiceReconciliation.jsx')
const ChannelPrices = () => import('./pages/ChannelPrices.jsx')
const ProductProfit = () => import('./pages/ProductProfit.jsx')
const RahkaranCommission = () => import('@sales/pages/RahkaranCommission.jsx')
const Commission = () => import('@sales/pages/Commission.jsx')
const Contest = () => import('@sales/pages/Contest.jsx')

// ورود و سطح دسترسی (بک‌اند مالی /api/v1/auth): بدون ورود هیچ صفحه‌ای باز نمی‌شود.
installAuthFetch()

ReactDOM.createRoot(document.getElementById('root')).render(
  <React.StrictMode>
    <AuthGate screenClass="fin-scope">
    <AppProvider>
      <BrowserRouter>
        <Routes>
          <Route element={<Shell />}>
            <Route index element={page(ManagerOverview)} />
            <Route path="files/hybrids" element={page(HybridList)} />
            <Route path="operations/hybrid" element={page(HybridOperations)} />
            <Route path="files/hybrids/:name" element={page(HybridFile)} />
            <Route path="files/visitors/:id" element={page(VisitorFile)} />
            <Route path="files/rahkaran" element={page(RahkaranList)} />
            <Route path="files/rahkaran/:code" element={page(RahkaranFile)} />
            <Route path="finance/discounts" element={page(FinanceDiscounts)} />
            <Route path="finance/hybridInvoiceReconciliation" element={page(HybridInvoiceReconciliation)} />
            <Route path="finance/channelPrices" element={page(ChannelPrices)} />
            <Route path="finance/productProfit" element={page(ProductProfit)} />
            <Route path="finance/:view/receivables/:detail" element={page(ReceivableDetail)} />
            <Route path="finance/:view" element={page(FinanceView)} />
            <Route path="reconciliation" element={page(Reconciliation)} />
            <Route path="contracts" element={page(Contracts)} />
            <Route path="reports" element={page(ExcelReports)} />
            <Route path="forecast" element={<Navigate to="/forecast/production" replace />} />
            <Route path="forecast/production" element={page(ProductionForecast)} />
            <Route path="forecast/v2" element={<Navigate to="/forecast/production" replace />} />
            <Route path="forecast/models" element={<Navigate to="/forecast/production" replace />} />
            <Route path="forecast/mrp" element={page(ForecastMrp)} />
            <Route element={<SalesFrame />}>
              <Route path="sales" element={page(SalesOverview)} />
              <Route path="sales/progress" element={page(SalesProgress)} />
              <Route path="hybrid" element={page(Hybrid)} />
              <Route path="hybrid/targets" element={page(HybridTargets)} />
              <Route path="team" element={page(Team)} />
              <Route path="products" element={page(Products)} />
              <Route path="customers" element={page(Customers)} />
              <Route path="analysis" element={page(Analysis)} />
              <Route path="inventory" element={page(Inventory)} />
              <Route path="commission" element={page(Commission)} />
              <Route path="contest" element={page(Contest)} />
              <Route path="rahkaran" element={page(Rahkaran)} />
              <Route path="rahkaran/overview" element={page(B2BWorkspace, 'Overview')} />
              <Route path="rahkaran/performance" element={page(B2BWorkspace, 'Performance')} />
              <Route path="rahkaran/products" element={page(B2BWorkspace, 'Products')} />
              <Route path="rahkaran/analysis" element={page(B2BWorkspace, 'Analysis')} />
              <Route path="rahkaran/orders" element={page(B2BWorkspace, 'Orders')} />
              <Route path="rahkaran/customer-brand" element={page(RahkaranReports, 'CustomerBrand')} />
              <Route path="rahkaran/total-report" element={page(RahkaranReports, 'TotalReport')} />
              <Route path="rahkaran/compare" element={page(RahkaranCompare)} />
              <Route path="rahkaran/reorder" element={page(Reorder)} />
              <Route path="rahkaran/export" element={page(ExportPreview)} />
              <Route path="rahkaran/export/preview" element={page(ExportPreview)} />
              <Route path="rahkaran/commission" element={page(RahkaranCommission)} />
              <Route path="detail/:dim/:key" element={page(Detail)} />
              <Route path="data" element={page(DataSource)} />
            </Route>
            <Route path="*" element={<Navigate to="/" replace />} />
          </Route>
        </Routes>
      </BrowserRouter>
    </AppProvider>
    </AuthGate>
  </React.StrictMode>,
)
